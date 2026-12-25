"""Unit tests for MusicBrainz release scoring heuristics."""

import asyncio
import logging
import threading
import urllib.error
import urllib.request
from email.message import Message
from unittest.mock import AsyncMock, MagicMock

import pytest

from ledfx.nowplaying.album_art import musicbrainz
from ledfx.nowplaying.album_art.musicbrainz import (
    _CAA_FRONT_URL,
    MusicBrainzArtProvider,
    _contains_bad_variant,
    _release_score,
)
from ledfx.nowplaying.models import TrackMetadata
from ledfx.utilities.security_utils import MAX_IMAGE_SIZE_BYTES
from tests.test_utilities.fake_web import FakeWeb, fake_web, png_bytes

SONG = TrackMetadata("mpris", title="Song", artist="Artist")


def _release(title: str, artist: str, primary_type: str = "single") -> dict:
    return {
        "title": title,
        "artist-credit": [{"name": artist}],
        "release-group": {
            "primary-type": primary_type,
            "secondary-types": [],
        },
        "status": "Official",
        "date": "2003-01-01",
    }


def test_release_artist_exact_match_scores_much_higher_than_mismatch():
    base_score = 100.0
    base_reasons = ["seed"]

    good_release = _release("Seven Nation Army", "The White Stripes")
    bad_release = _release("Seven Nation Army", "London Philharmonic Orchestra")

    good_score, _ = _release_score(
        good_release,
        base_score,
        base_reasons,
        artist="The White Stripes",
        title="Seven Nation Army",
        album=None,
    )
    bad_score, _ = _release_score(
        bad_release,
        base_score,
        base_reasons,
        artist="The White Stripes",
        title="Seven Nation Army",
        album=None,
    )

    assert good_score > bad_score + 80


def test_various_artists_release_gets_strong_penalty():
    base_score = 100.0
    base_reasons = ["seed"]

    canonical = _release("Seven Nation Army", "The White Stripes")
    various = _release("Seven Nation Army", "Various Artists")

    canonical_score, _ = _release_score(
        canonical,
        base_score,
        base_reasons,
        artist="The White Stripes",
        title="Seven Nation Army",
        album=None,
    )
    various_score, _ = _release_score(
        various,
        base_score,
        base_reasons,
        artist="The White Stripes",
        title="Seven Nation Army",
        album=None,
    )

    assert canonical_score > various_score + 60


def test_release_score_reason_includes_artist_mismatch_marker():
    release = _release("Seven Nation Army", "Totally Different Orchestra")
    _score, reason = _release_score(
        release,
        base_score=100.0,
        base_reasons=["seed"],
        artist="The White Stripes",
        title="Seven Nation Army",
        album=None,
    )

    assert "release_artist_mismatch" in reason


def test_release_score_skips_artist_penalties_when_track_artist_empty():
    release = _release("Seven Nation Army", "Various Artists")
    _score, reason = _release_score(
        release,
        base_score=100.0,
        base_reasons=["seed"],
        artist="",
        title="Seven Nation Army",
        album=None,
    )

    assert "release_artist_sim=" not in reason
    assert "release_artist_exact" not in reason
    assert "release_artist_mismatch" not in reason
    assert "various_artists" not in reason


def test_bad_variant_matching_uses_word_boundaries():
    assert _contains_bad_variant("Live at Wembley") is True
    assert _contains_bad_variant("Olive Branch") is False


def test_build_queries_escapes_embedded_quotes():
    provider = MusicBrainzArtProvider()
    queries = provider._build_queries(
        artist='AC/DC "Live"',
        title='He said "Hi"',
        album='Best of "Era"',
    )

    assert (
        'recording:"He said \\"Hi\\""'
        ' AND artistname:"AC/DC \\"Live\\""'
        ' AND release:"Best of \\"Era\\""'
    ) in queries


@pytest.mark.asyncio
async def test_release_dedup_keeps_best_scoring_candidate(
    monkeypatch: pytest.MonkeyPatch,
):
    provider = MusicBrainzArtProvider()

    async def fake_search(_query):
        return [
            {
                "id": "r1",
                "score": 1,
                "title": "Song",
                "artist-credit": [{"name": "Artist"}],
                "releases": [
                    {
                        "id": "rel1",
                        "title": "Song",
                        "artist-credit": [{"name": "Wrong"}],
                        "release-group": {
                            "primary-type": "single",
                            "secondary-types": [],
                        },
                        "status": "Official",
                    }
                ],
            },
            {
                "id": "r2",
                "score": 100,
                "title": "Song",
                "artist-credit": [{"name": "Artist"}],
                "releases": [
                    {
                        "id": "rel1",
                        "title": "Song",
                        "artist-credit": [{"name": "Artist"}],
                        "release-group": {
                            "primary-type": "single",
                            "secondary-types": [],
                        },
                        "status": "Official",
                    }
                ],
            },
        ]

    monkeypatch.setattr(provider, "_build_queries", MagicMock(return_value=["q"]))
    monkeypatch.setattr(provider, "_search_recordings", fake_search)

    candidates = await provider._search_release_candidates(
        artist="Artist",
        title="Song",
        album=None,
    )

    assert len(candidates) == 1
    assert candidates[0].recording_id == "r2"
    assert "release_artist_exact" in candidates[0].reason


def _finds(monkeypatch: pytest.MonkeyPatch, *releases: str) -> MusicBrainzArtProvider:
    """A provider whose search finds these releases, the best one first."""
    provider = MusicBrainzArtProvider()
    recordings = [
        {
            "id": f"recording of {mbid}",
            "score": 100 - place,
            "title": "Song",
            "artist-credit": [{"name": "Artist"}],
            "releases": [_release("Song", "Artist") | {"id": mbid}],
        }
        for place, mbid in enumerate(releases)
    ]
    search = AsyncMock(return_value=recordings)
    monkeypatch.setattr(provider, "_search_recordings", search)
    return provider


async def test_a_cover_that_is_too_large_is_left_for_the_next(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    huge, small = (_CAA_FRONT_URL.format(mbid=mbid) for mbid in ("huge", "small"))
    cover = png_bytes(8, 8)
    web = fake_web(
        monkeypatch, {huge: cover + bytes(MAX_IMAGE_SIZE_BYTES), small: cover}
    )
    web.stated_lengths[huge] = None

    assert await _finds(monkeypatch, "huge", "small").resolve(SONG) == cover
    assert web.fetched == [huge, small]


async def test_a_release_without_a_cover_is_no_news(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def not_found(
        _web: FakeWeb, seconds: float, request: urllib.request.Request, **_options: bool
    ) -> None:
        raise urllib.error.HTTPError(
            request.full_url, 404, "Not Found", Message(), None
        )

    monkeypatch.setattr(FakeWeb, "urlopen", not_found)
    fake_web(monkeypatch, {})

    with caplog.at_level(logging.INFO):
        assert await _finds(monkeypatch, "bare", "bare too").resolve(SONG) is None
    assert caplog.records == []


async def test_a_look_up_that_hangs_does_not_hold_the_next_release(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hanging, good = (_CAA_FRONT_URL.format(mbid=mbid) for mbid in ("hangs", "good"))
    cover = png_bytes(8, 8)
    fake_web(monkeypatch, {hanging: cover, good: cover})
    may_go_on = threading.Event()

    def look_up(url: str, *_options: object) -> tuple[bool, str]:
        if url == hanging:
            may_go_on.wait(10)
        return True, ""

    monkeypatch.setattr("ledfx.utils.validate_url_safety", look_up)
    monkeypatch.setattr(musicbrainz, "_ART_TIMEOUT", 0.2)
    try:
        async with asyncio.timeout(5):
            found = await _finds(monkeypatch, "hangs", "good").resolve(SONG)
    finally:
        may_go_on.set()
        for thread in threading.enumerate():
            if thread.name == "CoverDownload":  # it needs the fake web to the end
                await asyncio.to_thread(thread.join, 5)
    assert found == cover


async def test_the_artist_in_another_script_decides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two songs have the same title: 花, a flower."""
    provider = MusicBrainzArtProvider()
    recordings = [
        {
            "id": artist,
            "score": score,
            "title": "花",
            "artist-credit": [{"name": artist}],
            "releases": [_release("花", artist) | {"id": f"花 by {artist}"}],
        }
        for artist, score in (("喜納昌吉", 100), ("藤井風", 98))
    ]
    search = AsyncMock(return_value=recordings)
    monkeypatch.setattr(provider, "_search_recordings", search)

    first, _ = await provider._search_release_candidates("藤井風", "花", None)

    assert first.mbid == "花 by 藤井風"
