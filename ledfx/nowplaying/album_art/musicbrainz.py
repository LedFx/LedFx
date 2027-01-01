"""MusicBrainz + Cover Art Archive album-art provider.

Uses publicly available, no-auth APIs:
- MusicBrainz recording search:  https://musicbrainz.org/ws/2/
- Cover Art Archive front cover: https://coverartarchive.org/release/{mbid}/front

No API keys or user accounts required.
"""

import asyncio
import logging
import re
from asyncio import sleep
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import partial
from time import monotonic

import aiohttp

from ledfx.errors import LedFxError
from ledfx.log_records import Named
from ledfx.loop_thread import on_a_daemon_thread
from ledfx.nowplaying.album_art.base import AlbumArtProvider, SearchFailed
from ledfx.nowplaying.models import TrackMetadata
from ledfx.nowplaying.normalise import (
    _clean_spaces,
    _normalise_compare,
    normalise_album,
    normalise_artist,
    normalise_title,
    without_channel_words,
)
from ledfx.utilities.security_utils import error_for_log
from ledfx.utils import download_picture

_LOGGER = logging.getLogger(__name__)

_MB_SEARCH_URL = "https://musicbrainz.org/ws/2/recording/"
# Use the 500 px thumbnail — full-size images can exceed 10 MB while a 500 px
# JPEG is typically 50–200 KB, which is ample for gradient extraction and any
# LED matrix resolution.  CAA guarantees thumbnails exist whenever the image
# does: https://musicbrainz.org/doc/Cover_Art_Archive/API
_CAA_FRONT_URL = "https://coverartarchive.org/release/{mbid}/front-500"

# MusicBrainz requires a descriptive User-Agent per API policy:
# https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting
_USER_AGENT = "LedFx/1.0 (https://github.com/LedFx/LedFx)"

# The most that MusicBrainz gives for one query. Many versions of a song have the same
# score there, so among the first ten there may be only live ones and compilations.
_MAX_RECORDINGS = 100

# MusicBrainz allows one request a second. A little more, as some take longer to get there.
_SECONDS_BETWEEN_SEARCHES = 1.1
# It says "currently busy" to more than every second request at times, and to wait one
# second. LedFx asks five times, and waits at least this long after each refusal. The
# last wait is for the next song.
_WAITS_WHEN_BUSY_S = (2, 5, 10, 15, 5)
# With a longer wait than this, there is no cover for now.
_LONGEST_WAIT_S = 30

# Maximum number of scored release candidates to try against Cover Art Archive
_MAX_RELEASE_CANDIDATES = 20

# Per-request timeouts (seconds)
_SEARCH_TIMEOUT = 8
_ART_TIMEOUT = 10

# Terms that usually mean the recording/release is not the canonical track art.
_BAD_VARIANT_TERMS = {
    "acoustic",
    "commentary",
    "cover version",
    "demo",
    "dj beats",
    "dj mix",
    "dj-mix",
    "instrumental",
    "karaoke",
    "live",
    "mastermix",
    "original voicenote",
    "performance",
    "radio edit",
    "remix",
    "tribute",
    "voicenote",
}

# These are useful disambiguations, but they do not imply different cover art.
_NEUTRAL_VARIANT_TERMS = {
    "clean",
    "explicit",
}

# Release/secondary type values that tend to be poor cover-art sources.
_BAD_RELEASE_TYPES = {
    "compilation",
    "dj-mix",
    "interview",
    "live",
    "mixtape/street",
    "remix",
    "soundtrack",
    "spokenword",
}

_VARIOUS_ARTISTS_TERMS = {
    "various artists",
    "various",
}


@dataclass(slots=True)
class _ReleaseCandidate:
    """A release MBID with a score explaining how promising it is."""

    score: float
    mbid: str
    recording_title: str
    release_title: str
    recording_id: str
    reason: str
    # The search can end with it.
    is_good: bool


@dataclass(frozen=True, slots=True)
class _ScoringRules:
    """Centralized tunables for MusicBrainz scoring heuristics."""

    bad_variant_terms: frozenset[str]
    neutral_variant_terms: frozenset[str]
    bad_release_types: frozenset[str]
    various_artists_terms: frozenset[str]

    # Recording-level scoring
    title_similarity_weight: float = 45
    exact_title_bonus: float = 40
    artist_similarity_weight: float = 35
    exact_artist_bonus: float = 30
    video_penalty: float = 70
    bad_recording_variant_penalty: float = 90
    neutral_disambiguation_bonus: float = 2

    # Release-level scoring
    release_title_similarity_weight: float = 20
    release_title_exact_bonus: float = 30
    album_similarity_weight: float = 25
    album_exact_bonus: float = 25
    bad_release_title_penalty: float = 80
    release_artist_similarity_weight: float = 55
    release_artist_exact_bonus: float = 45
    release_artist_mismatch_threshold: float = 0.45
    release_artist_mismatch_penalty: float = 70
    various_artists_penalty: float = 70
    single_bonus: float = 22
    album_bonus: float = 12
    ep_bonus: float = 8
    bad_release_type_penalty: float = 80
    official_status_bonus: float = 8
    non_official_status_penalty: float = 4
    has_date_bonus: float = 1


_SCORING_RULES = _ScoringRules(
    bad_variant_terms=frozenset(_BAD_VARIANT_TERMS),
    neutral_variant_terms=frozenset(_NEUTRAL_VARIANT_TERMS),
    bad_release_types=frozenset(_BAD_RELEASE_TYPES),
    various_artists_terms=frozenset(_VARIOUS_ARTISTS_TERMS),
)


def _contains_bad_variant(value: str | None) -> bool:
    """Return True if *value* contains a strong non-canonical variant term."""
    text = _normalise_compare(value)
    if not text:
        return False

    for term in _SCORING_RULES.bad_variant_terms:
        term_text = _normalise_compare(term)
        if not term_text:
            continue
        if re.search(rf"\b{re.escape(term_text)}\b", text):
            return True
    return False


def _contains_neutral_variant(value: str | None) -> bool:
    """Return True if *value* contains clean/explicit style disambiguation."""
    text = _normalise_compare(value)
    if not text:
        return False

    return any(
        _normalise_compare(term) in text
        for term in _SCORING_RULES.neutral_variant_terms
    )


def _similarity(left: str | None, right: str | None) -> float:
    """Return a simple 0..1 fuzzy similarity score."""
    left_cmp = _normalise_compare(left)
    right_cmp = _normalise_compare(right)
    if not left_cmp or not right_cmp:
        return 0.0
    if left_cmp == right_cmp:
        return 1.0
    return SequenceMatcher(None, left_cmp, right_cmp).ratio()


def _artist_credit_text(recording: dict) -> str:
    """Flatten a MusicBrainz artist-credit list to display text."""
    credits = recording.get("artist-credit") or []
    parts: list[str] = []

    for credit in credits:
        if isinstance(credit, dict):
            if name := credit.get("name"):
                parts.append(name)
            if joinphrase := credit.get("joinphrase"):
                parts.append(joinphrase)
        elif isinstance(credit, str):
            parts.append(credit)

    return _clean_spaces("".join(parts))


def _release_group_types(release: dict) -> set[str]:
    """Return lower-case primary/secondary release-group type names."""
    group = release.get("release-group") or {}
    values: set[str] = set()

    primary = group.get("primary-type")
    if primary:
        values.add(str(primary).lower())

    for secondary in group.get("secondary-types") or []:
        values.add(str(secondary).lower())

    return values


def _looks_like_various_artists(value: str | None) -> bool:
    """Return True for typical various-artists credit labels."""
    text = _normalise_compare(value)
    if not text:
        return False
    return any(term in text for term in _SCORING_RULES.various_artists_terms)


def _recording_score(
    recording: dict, artist: str, title: str
) -> tuple[float, list[str]]:
    """Score a MusicBrainz recording result before release-level scoring."""
    score = float(recording.get("score") or 0)
    reasons = [f"mb_score={score:g}"]

    recording_title = recording.get("title") or ""
    title_similarity = _similarity(recording_title, title)
    score += title_similarity * _SCORING_RULES.title_similarity_weight
    reasons.append(f"title_sim={title_similarity:.2f}")

    if _normalise_compare(recording_title) == _normalise_compare(title):
        score += _SCORING_RULES.exact_title_bonus
        reasons.append("exact_title")

    artist_text = _artist_credit_text(recording)
    artist_similarity = _similarity(artist_text, artist)
    score += artist_similarity * _SCORING_RULES.artist_similarity_weight
    reasons.append(f"artist_sim={artist_similarity:.2f}")

    if _normalise_compare(artist_text) == _normalise_compare(artist):
        score += _SCORING_RULES.exact_artist_bonus
        reasons.append("exact_artist")

    if recording.get("video") is True:
        score -= _SCORING_RULES.video_penalty
        reasons.append("video_penalty")

    disambiguation = recording.get("disambiguation") or ""
    combined = f"{recording_title} {disambiguation}"

    if _contains_bad_variant(combined):
        score -= _SCORING_RULES.bad_recording_variant_penalty
        reasons.append("bad_recording_variant")

    if _contains_neutral_variant(disambiguation):
        score += _SCORING_RULES.neutral_disambiguation_bonus
        reasons.append("neutral_disambiguation")

    return score, reasons


def _release_score(
    release: dict,
    base_score: float,
    base_reasons: list[str],
    artist: str,
    title: str,
    album: str | None,
) -> tuple[float, str]:
    """Add release-specific scoring to a recording score."""
    score = base_score
    reasons = list(base_reasons)

    release_title = release.get("title") or ""

    release_title_similarity = _similarity(release_title, title)
    score += release_title_similarity * _SCORING_RULES.release_title_similarity_weight
    reasons.append(f"release_title_sim={release_title_similarity:.2f}")

    # A single commonly has the same title as the track.
    if _normalise_compare(release_title) == _normalise_compare(title):
        score += _SCORING_RULES.release_title_exact_bonus
        reasons.append("release_title_exact")

    if album:
        album_similarity = _similarity(release_title, album)
        score += album_similarity * _SCORING_RULES.album_similarity_weight
        reasons.append(f"album_sim={album_similarity:.2f}")
        if _normalise_compare(release_title) == _normalise_compare(album):
            score += _SCORING_RULES.album_exact_bonus
            reasons.append("album_exact")

    if _contains_bad_variant(release_title):
        score -= _SCORING_RULES.bad_release_title_penalty
        reasons.append("bad_release_title_variant")

    # Strongly prefer releases whose credited artist matches the track artist.
    # For title-only lookups (empty track artist), skip artist-based scoring.
    release_artist = _artist_credit_text(release)
    candidate_artist = release_artist

    if candidate_artist and artist:
        artist_similarity = _similarity(candidate_artist, artist)
        score += artist_similarity * _SCORING_RULES.release_artist_similarity_weight
        reasons.append(f"release_artist_sim={artist_similarity:.2f}")

        if _normalise_compare(candidate_artist) == _normalise_compare(artist):
            score += _SCORING_RULES.release_artist_exact_bonus
            reasons.append("release_artist_exact")
        elif artist_similarity < _SCORING_RULES.release_artist_mismatch_threshold:
            score -= _SCORING_RULES.release_artist_mismatch_penalty
            reasons.append("release_artist_mismatch")

        if _looks_like_various_artists(candidate_artist):
            score -= _SCORING_RULES.various_artists_penalty
            reasons.append("various_artists")

    group_types = _release_group_types(release)

    if "single" in group_types:
        score += _SCORING_RULES.single_bonus
        reasons.append("single")
    if "album" in group_types:
        score += _SCORING_RULES.album_bonus
        reasons.append("album")
    if "ep" in group_types:
        score += _SCORING_RULES.ep_bonus
        reasons.append("ep")

    bad_types = group_types.intersection(_SCORING_RULES.bad_release_types)
    if bad_types:
        score -= _SCORING_RULES.bad_release_type_penalty
        reasons.append(f"bad_release_type={','.join(sorted(bad_types))}")

    # Official releases are preferred over bootlegs/promos when available.
    status = str(release.get("status") or "").lower()
    if status == "official":
        score += _SCORING_RULES.official_status_bonus
        reasons.append("official")
    elif status:
        score -= _SCORING_RULES.non_official_status_penalty
        reasons.append(f"status={status}")

    # Country/date are not hard requirements, but complete metadata tends to
    # indicate a better release candidate.
    if release.get("date"):
        score += _SCORING_RULES.has_date_bonus

    return score, ",".join(reasons)


def _is_good_match(recording: dict, release: dict, artist: str, title: str) -> bool:
    """Whether this is the song itself, on a release of the artist's own."""
    recording_title = recording.get("title") or ""
    names = (
        recording_title,
        recording.get("disambiguation"),
        release.get("title"),
    )
    return (
        bool(artist and title)
        and _normalise_compare(recording_title) == _normalise_compare(title)
        and _normalise_compare(_artist_credit_text(release))
        == _normalise_compare(artist)
        and recording.get("video") is not True
        and not any(_contains_bad_variant(name) for name in names)
        and not _release_group_types(release) & _SCORING_RULES.bad_release_types
    )


def _rank_releases(
    recordings: list[dict], artist: str, title: str, album: str | None
) -> list[_ReleaseCandidate]:
    """The releases that these recordings are on, the most promising first.

    MusicBrainz' own order is not good enough for cover art. For example, a DJ
    compilation or remix can appear before the canonical single."""
    credited = {_normalise_compare(_artist_credit_text(found)) for found in recordings}
    if _normalise_compare(artist) not in credited:
        artist = without_channel_words(artist)

    candidates_by_release: dict[str, _ReleaseCandidate] = {}

    for recording in recordings:
        base_score, base_reasons = _recording_score(recording, artist, title)

        for release in recording.get("releases") or []:
            mbid = release.get("id")
            if not mbid:
                continue

            score, reason = _release_score(
                release, base_score, base_reasons, artist, title, album
            )
            current = candidates_by_release.get(mbid)
            if current is None or score > current.score:
                candidates_by_release[mbid] = _ReleaseCandidate(
                    score=score,
                    mbid=mbid,
                    recording_title=recording.get("title") or "",
                    release_title=release.get("title") or "",
                    recording_id=recording.get("id") or "",
                    reason=reason,
                    is_good=_is_good_match(recording, release, artist, title),
                )

    return sorted(
        candidates_by_release.values(),
        key=lambda candidate: candidate.score,
        reverse=True,
    )


def _dedupe_preserve_order(values: list[str]) -> list[str]:
    """Remove duplicate strings while preserving order."""
    seen: set[str] = set()
    result: list[str] = []

    for value in values:
        if value in seen:
            continue
        seen.add(value)
        result.append(value)

    return result


def _mb_quote(value: str) -> str:
    """Escape a string for a quoted MusicBrainz query value."""
    return value.replace("\\", "\\\\").replace('"', r"\"")


# ---- Provider -----------------------------------------------------------


class MusicBrainzArtProvider(AlbumArtProvider):
    """Resolve album art via MusicBrainz recording search + Cover Art Archive.
    Loop only, and one search at a time: AlbumArtResolver sees to that."""

    def __init__(self) -> None:
        self._may_ask_at = 0.0  # MusicBrainz, for whatever song

    async def resolve(self, metadata: TrackMetadata) -> bytes | None:
        artist = normalise_artist(metadata.artist, metadata.title)
        title = normalise_title(metadata.title, artist)
        album = normalise_album(metadata.album)

        if not artist and not title:
            return None

        _LOGGER.debug(
            "MusicBrainz: normalised metadata — artist=%r title=%r album=%r",
            Named(artist),
            Named(title),
            Named(album),
        )

        recordings: dict[str, dict] = {}
        tried: set[str] = set()
        candidates: list[_ReleaseCandidate] = []
        failure: SearchFailed | None = None

        for query in self._build_queries(artist, title, album):
            try:
                found = await self._search_recordings(query)
            except SearchFailed as error:
                failure = error
                break
            for recording in found:
                if recording_id := recording.get("id"):
                    recordings.setdefault(recording_id, recording)
            # Hundreds of releases: that would hold the loop for too long.
            candidates = await asyncio.to_thread(
                _rank_releases, list(recordings.values()), artist, title, album
            )
            good = [candidate for candidate in candidates if candidate.is_good]
            if cover := await self._first_cover(good, tried):
                return cover

        cover = await self._first_cover(candidates, tried)
        if cover is None and failure is not None:
            raise failure
        return cover

    async def _first_cover(
        self, candidates: list[_ReleaseCandidate], tried: set[str]
    ) -> bytes | None:
        """The cover of the first of these releases that has one. Those tried before
        are left out."""
        for candidate in candidates:
            if candidate.mbid in tried:
                continue
            if len(tried) >= _MAX_RELEASE_CANDIDATES:
                return None
            tried.add(candidate.mbid)
            _LOGGER.debug(
                "MusicBrainz: trying cover candidate score=%.1f release=%s "
                "recording=%r release_title=%r reason=%s",
                candidate.score,
                candidate.mbid,
                Named(candidate.recording_title),
                Named(candidate.release_title),
                candidate.reason,
            )
            if data := await self._fetch_cover_art(candidate.mbid):
                _LOGGER.info(
                    "MusicBrainz: found the cover of %r (release %s, score %.1f)",
                    Named(candidate.recording_title),
                    candidate.mbid,
                    candidate.score,
                )
                return data
        return None

    def _build_queries(self, artist: str, title: str, album: str | None) -> list[str]:
        """Build MusicBrainz recording search queries from strict to loose."""
        queries: list[str] = []
        by_artist = f'artistname:"{_mb_quote(artist)}"'
        if (name := without_channel_words(artist)) != artist:
            by_artist = f'({by_artist} OR artistname:"{_mb_quote(name)}")'

        parts: list[str] = []
        if title:
            parts.append(f'recording:"{_mb_quote(title)}"')
        if artist:
            parts.append(by_artist)
        if album:
            parts.append(f'release:"{_mb_quote(album)}"')
        if parts:
            queries.append(" AND ".join(parts))

        # Same without album. Album text from SMTC is often absent or noisy.
        parts = []
        if title:
            parts.append(f'recording:"{_mb_quote(title)}"')
        if artist:
            parts.append(by_artist)
        if parts:
            queries.append(" AND ".join(parts))

        # Looser query: fielded artist + unquoted title.
        parts = []
        if title:
            parts.append(title)
        if artist:
            parts.append(by_artist)
        if parts:
            queries.append(" AND ".join(parts))

        # Loosest fallback. This helps when MusicBrainz stores version/remaster
        # data differently from the SMTC title.
        if artist and title:
            queries.append(f"{artist} {title}")
        elif title:
            queries.append(title)

        return _dedupe_preserve_order(queries)

    async def _search_recordings(self, query: str) -> list[dict]:
        """Run a single MusicBrainz recording search query, again when MusicBrainz is
        too busy. Raises SearchFailed when it gives no answer."""
        for wait_s in _WAITS_WHEN_BUSY_S:
            await self._wait_for_turn()
            _LOGGER.debug("MusicBrainz: search query=%r", Named(query))
            try:
                async with (
                    aiohttp.ClientSession() as session,
                    session.get(
                        _MB_SEARCH_URL,
                        params={
                            "query": query,
                            "fmt": "json",
                            "limit": str(_MAX_RECORDINGS),
                        },
                        headers={
                            "User-Agent": _USER_AGENT,
                            "Accept": "application/json",
                        },
                        timeout=aiohttp.ClientTimeout(total=_SEARCH_TIMEOUT),
                    ) as resp,
                ):
                    if resp.status == 200:
                        data = await resp.json(content_type=None)
                        return data.get("recordings") or []
                    status = resp.status
                    retry_after = resp.headers.get("Retry-After", "")
            except Exception as exc:
                reason = error_for_log(exc) or type(exc).__name__
                raise SearchFailed(f"No answer from MusicBrainz: {reason}") from exc

            _LOGGER.debug("MusicBrainz: HTTP %d for query=%r", status, query)
            if status != 429 and status < 500:
                return []  # it doesn't take this query
            asked_to_wait_s = int(retry_after) if retry_after.isdecimal() else 0
            self._may_ask_at = monotonic() + max(wait_s, asked_to_wait_s)
        raise SearchFailed("MusicBrainz is too busy")

    async def _wait_for_turn(self) -> None:
        wait_s = self._may_ask_at - monotonic()
        if wait_s > _LONGEST_WAIT_S:
            raise SearchFailed(f"MusicBrainz wants no request for {wait_s:.0f} s")
        if wait_s > 0:
            await sleep(wait_s)
        self._may_ask_at = monotonic() + _SECONDS_BETWEEN_SEARCHES

    async def _fetch_cover_art(self, mbid: str) -> bytes | None:
        """Fetch the front cover for a release from Cover Art Archive."""
        download = partial(
            download_picture,
            _CAA_FRONT_URL.format(mbid=mbid),
            timeout=_ART_TIMEOUT,
            may_be_missing=True,  # many releases have no cover
        )
        try:
            # The download's own limit doesn't hold for the look-up of the address.
            async with asyncio.timeout(_ART_TIMEOUT):
                return (await on_a_daemon_thread(download, "Cover download")).data
        except LedFxError as error:
            _LOGGER.debug("No cover of release %s: %s", mbid, error.detail)
        except TimeoutError:
            _LOGGER.debug("No cover of release %s in time", mbid)
        return None
