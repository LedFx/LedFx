"""SMTC (System Media Transport Controls) Now Playing provider.

Windows-only. Uses WinRT events to react to media session changes.
Track metadata (title, artist, album) and playback timing are forwarded to
NowPlayingService, and so is the cover, if the player has one. Otherwise the
album-art resolver looks for it.
"""

import asyncio
import functools
import logging
import re
import sys
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, TypeVar

from ledfx.log_records import Named
from ledfx.loop_thread import (
    Generation,
    GenerationTicket,
    call_on_loop,
    log_failure_of,
    on_a_daemon_thread,
    start_on_loop,
)
from ledfx.nowplaying.album_art.resolver import prepare_off_the_loop
from ledfx.nowplaying.models import ArtworkReference, TrackMetadata
from ledfx.nowplaying.sources import Source, add_source

if TYPE_CHECKING:
    # Windows-only projection; unresolvable elsewhere, which Pyrefly tolerates.
    from winrt.windows.media.control import (
        CurrentSessionChangedEventArgs,
        GlobalSystemMediaTransportControlsSessionManager,
    )
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSession as Session,
    )

_LOGGER = logging.getLogger(__name__)

SOURCE_ID = "smtc"
add_source(
    Source(
        SOURCE_ID,
        rank=1,
        brings_covers=True,  # and asks for a lookup when a player has none
        is_switched=True,
    )
)

_T = TypeVar("_T")

# Bounds for WinRT calls that can stall in ways asyncio alone cannot interrupt.
# Generous rather than tight: blowing one of these costs a bonus (artwork,
# timing) or one selection attempt, never the track metadata itself, so the
# cost of being too patient is far lower than the cost of giving up early on a
# slower machine than the one this was written on.
_PROPS_READ_TIMEOUT = 2.0
_TIMING_READ_TIMEOUT = 3.0
_ARTWORK_READ_TIMEOUT = 6.0

# Retry schedule, in seconds, for finding a music session after startup.
# Media apps register their session asynchronously and Windows only notifies us
# when the *current* app changes - a player already running before LedFx
# started therefore never wakes us. Backing off is recovery, not polling: it
# gives up after the last entry rather than looping forever.
_RESELECT_DELAYS = (2, 3, 5, 10, 15)


# In the id of the Apple Music app: "AppleInc.AppleMusicWin_nzyj5cx40ttqa!App", or
# "AppleMusic.exe" on some computers. A browser that plays it has another id.
_APPLE_MUSIC = "applemusic"
# What the app puts between artist and album: a long dash, or a shorter one in some
# languages, with a mark beside it where people write from right to left.
_LONG_DASH, _SHORTER_DASH = (
    re.compile(rf"\s[\u200e\u200f]*{dash}[\u200e\u200f]*\s")
    for dash in ("\u2014", "\u2013")
)

# A WinRT DateTime of zero, which SMTC reports for a time it never set.
_UNSET_TIME_YEAR = 1601


def _position_now(
    position: float, sampled_at: datetime, duration: float | None
) -> float:
    """A playing session's position advanced to now.

    SMTC reports the position as of LastUpdatedTime, which can be long ago:
    LedFx attached mid-song, or the player updates its timeline only on a
    seek or a pause. An unset time (it reads as the year 1601) or a time in
    the future is not trusted, and the position is kept as reported. Past the
    end it is the end: most often the player is a moment late with the next track.
    """
    if sampled_at.year <= _UNSET_TIME_YEAR:
        return position
    if sampled_at.tzinfo is None:
        sampled_at = sampled_at.replace(tzinfo=UTC)
    elapsed = (datetime.now(UTC) - sampled_at).total_seconds()
    advanced = position + elapsed
    if elapsed < 0:
        return position
    return advanced if duration is None else min(advanced, duration)


def _looks_like_a_cover(artwork: ArtworkReference) -> bool:
    """Whether the picture is about square. A browser sends the wide thumbnail
    of a video, which is no album cover."""
    if not artwork.width or not artwork.height:
        return True
    return 0.8 <= artwork.width / artwork.height <= 1.25


def _app_of(session: "Session") -> str:
    """The app that a session belongs to, as Windows names it."""
    try:
        return session.source_app_user_model_id or "<unknown>"
    except Exception:  # noqa: BLE001
        return "<unknown>"


def _artist_and_album_of_apple_music(artist: str, album: str) -> tuple[str, str]:
    """The Apple Music app sends "Artist — Album" as the artist and mostly no album.

    A name can have such a dash too. Where more than one place could part the two,
    and the app doesn't tell the album, the text stays as it is.
    """
    for dash in (_LONG_DASH, _SHORTER_DASH):
        ways_to_part = [
            (artist[: found.start()].strip(), artist[found.end() :].strip())
            for found in dash.finditer(artist)
        ]
        if album:
            ways_to_part = [way for way in ways_to_part if way[1] == album.strip()]
        if ways_to_part:
            no_doubt = len(ways_to_part) == 1 and all(ways_to_part[0])
            return ways_to_part[0] if no_doubt else (artist, album)
    return artist, album


class SMTCNowPlayingProvider:
    def __init__(self, ledfx):
        self._ledfx = ledfx
        # By app: whether its read that took too long has ended since.
        self._slow_reads: dict[str, threading.Event] = {}
        self._loop = None
        # stop() starts a new one: a session change from before it is dropped.
        self._listening = Generation()
        # Choosing a session and reading its track wait for WinRT, and events
        # start new ones meanwhile. Only the newest may take effect.
        self._selection = Generation()
        self._track_read = Generation()
        self._manager = None
        self._manager_token = None
        self._session = None
        self._session_tokens = []
        self._init_task = None
        self._reselect_task = None
        self._artwork_task: asyncio.Task[None] | None = None
        self._timing_task: asyncio.Task[None] | None = None
        self._timing_pending = False
        self._last_title = None
        self._last_artist = None
        self._last_album = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self):
        if sys.platform != "win32":
            return
        if self._init_task is not None:
            _LOGGER.debug("SMTC: start() called again, already initialising")
            return
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            _LOGGER.error("SMTC: start() called without a running loop")
            return
        _LOGGER.debug("SMTC: starting Now Playing provider")
        self._init_task = asyncio.ensure_future(self._initialize())
        log_failure_of(self._init_task)

    def stop(self):
        self._listening.next()
        self._selection.next()
        if self._reselect_task is not None:
            self._reselect_task.cancel()
            self._reselect_task = None
        for task in (self._artwork_task, self._timing_task):
            if task is not None:
                task.cancel()
        self._artwork_task = None
        self._timing_task = None
        if self._init_task is not None:
            self._init_task.cancel()
            self._init_task = None
        if self._manager is not None and self._manager_token is not None:
            try:
                self._manager.remove_current_session_changed(self._manager_token)
            except Exception:  # noqa: BLE001, S110
                pass
        self._manager_token = None
        self._manager = None
        self._detach_session_events()
        self._last_title = None
        self._last_artist = None
        self._last_album = None

    def clear(self):
        """Explicitly reset this provider's state and notify the service."""
        self._last_title = None
        self._last_artist = None
        self._last_album = None
        now_playing = getattr(self._ledfx, "now_playing", None)
        if now_playing is not None:
            now_playing.clear(SOURCE_ID)

    # ------------------------------------------------------------------
    # Initialisation
    # ------------------------------------------------------------------

    async def _initialize(self):
        try:
            from winrt.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as MediaManager,
            )
        except ImportError:
            _LOGGER.warning(
                "SMTC: winrt media control projection missing, "
                "Now Playing disabled on this install"
            )
            return

        try:
            manager = await MediaManager.request_async()
        except Exception as error:  # noqa: BLE001 - some Windows have none
            _LOGGER.warning("SMTC: failed to acquire MediaManager: %s", error)
            return

        _LOGGER.debug("SMTC: MediaManager acquired")

        self._manager = manager
        self._manager_token = manager.add_current_session_changed(
            functools.partial(self._on_session_changed, self._listening.current())
        )
        await self._select_and_attach()

    # ------------------------------------------------------------------
    # Session selection
    # ------------------------------------------------------------------

    async def _select_and_attach(self):
        """Choose the most music-like session and attach to it."""
        selection = self._selection.next()
        session = await self._select_best_session()

        # Windows hands "current" to whatever last touched the media controls,
        # so merely opening a launcher can take it away from a player that is
        # still going. Dropping the track we already have would blank
        # now-playing while the music keeps playing, so keep the existing
        # session as long as it still qualifies. If it has gone away - the app
        # closed - it fails the same test and we fall through and clear.
        stay_attached = (
            session is None
            and self._session is not None
            and await self._looks_like_music(self._session, "<attached>")
        )
        if not selection.is_current():
            return
        if stay_attached:
            _LOGGER.debug("SMTC: current session is not music, staying attached")
            return

        await self._attach_to_session(session)
        if session is None:
            self._schedule_reselect()

    def _schedule_reselect(self):
        """Retry briefly when nothing musical was available yet.

        Media apps register their session asynchronously, so at startup the
        only one present can be a launcher. Windows fires
        current_session_changed only when the *current* app changes - a player
        that was already current before LedFx started therefore never wakes us
        up, and we would sit attached to nothing indefinitely.

        Bounded retries, only while idle: this is recovery, not polling.
        """
        if self._reselect_task is not None and not self._reselect_task.done():
            return
        self._reselect_task = asyncio.ensure_future(self._reselect_loop())
        log_failure_of(self._reselect_task)

    async def _reselect_loop(self):
        for delay in _RESELECT_DELAYS:
            await asyncio.sleep(delay)
            try:
                session = await self._select_best_session()
            except Exception:
                _LOGGER.debug("SMTC: reselect failed", exc_info=True)
                continue
            if self._session is not None:
                return  # an event brought one meanwhile
            if session is not None:
                _LOGGER.debug("SMTC: music session appeared, attaching")
                await self._attach_to_session(session)
                return

    async def _select_best_session(self):
        """Take the session Windows reports as current, unless it is not music.

        Windows gives "current" to whichever app most recently touched the
        media controls, so a game launcher or an idle browser tab can win it -
        and then now-playing reports that launcher's title while the album-art
        lookup invents a cover for it.

        Judged on what the session reports rather than on which app it is: a
        name-based denylist only ever covers the offenders one developer
        happened to have installed. Returning None is fine - reporting nothing
        beats reporting a launcher, and the retry ladder tries again.
        """
        manager = self._manager
        if manager is None:
            return None

        # Deliberately NOT enumerating with get_sessions(): it stalls silently
        # on LedFx's running loop - not even an asyncio timeout fires - leaving
        # now-playing empty forever. The current session is safe to ask for.
        try:
            current = manager.get_current_session()
        except Exception:
            _LOGGER.debug("SMTC: no current session", exc_info=True)
            return None

        if current is None:
            return None

        app_id = _app_of(current)
        if not await self._looks_like_music(current, app_id):
            return None

        _LOGGER.info("SMTC: using media session %s", app_id)
        return current

    async def _looks_like_music(self, session: "Session", app_id: str) -> bool:
        """Whether a session carries enough to be a track worth reporting.

        Deliberately generous: a session qualifies on an artist *or* a real
        duration. Requiring both would drop live streams (no duration) and
        untagged local media (no artist), and requiring "currently playing"
        would drop a paused track we still want on screen. What this rejects is
        the session carrying neither - launchers and notification-only apps,
        which is the whole class of false positives.
        """
        try:
            props = await asyncio.wait_for(
                session.try_get_media_properties_async(),
                timeout=_PROPS_READ_TIMEOUT,
            )
        except TimeoutError:
            _LOGGER.warning("SMTC: timed out reading properties of %s", app_id)
            return False
        except Exception:
            _LOGGER.debug(
                "SMTC: could not read properties of %s", app_id, exc_info=True
            )
            return False

        if props is None:
            return False

        has_artist = bool((getattr(props, "artist", None) or "").strip())

        # Threaded: these are synchronous WinRT calls on a session we have not
        # attached to yet, and selection must not be what stalls the loop.
        _, duration, _ = await self._read_timing(session)

        if has_artist or duration:
            return True

        _LOGGER.debug(
            "SMTC: session %s reports neither artist nor duration, "
            "not treating it as music",
            app_id,
        )
        return False

    # ------------------------------------------------------------------
    # WinRT event callbacks (called from WinRT thread pool)
    # ------------------------------------------------------------------

    def _on_session_changed(
        self,
        listening: GenerationTicket,
        manager: "GlobalSystemMediaTransportControlsSessionManager",
        args: "CurrentSessionChangedEventArgs",
    ) -> None:
        """Fires when the active media session changes."""
        if self._loop is None:
            return
        # Re-run selection rather than taking the new "current" session:
        # whatever just grabbed the controls is not necessarily the music.
        start_on_loop(self._loop, self._change_session(listening))

    def _on_timeline_changed(self, session: object, args: object) -> None:
        """Fires as position advances and on seek."""
        self._schedule_timing_push()

    def _on_playback_info_changed(self, session: object, args: object) -> None:
        """Fires on play / pause / stop."""
        self._schedule_timing_push()

    def _schedule_timing_push(self):
        if self._loop is None:
            return
        call_on_loop(self._loop, self._request_timing_push)

    def _request_timing_push(self):
        # Coalesce. Timeline events fire as position advances, and every read
        # takes a thread, so keep one read in flight and remember that another event came in. The
        # trailing read means the last event (often a pause) is never lost.
        # Runs on the loop, so the flag needs no lock.
        if self._timing_task is not None and not self._timing_task.done():
            self._timing_pending = True
            return
        self._timing_task = asyncio.ensure_future(self._drain_timing_pushes())
        log_failure_of(self._timing_task)

    async def _drain_timing_pushes(self):
        self._timing_pending = True
        while self._timing_pending:
            self._timing_pending = False
            await self._push_timing()

    def _on_media_properties_changed(self, session, args):
        """Fires when track title/artist/album changes."""
        if self._loop is None:
            return
        start_on_loop(self._loop, self._fetch_and_push_metadata())

    # ------------------------------------------------------------------
    # Session management
    # ------------------------------------------------------------------

    async def _change_session(self, listening: GenerationTicket) -> None:
        """Choose again, unless the provider stopped after WinRT reported it."""
        if listening.is_current():
            await self._select_and_attach()

    async def _attach_to_session(self, session):
        self._detach_session_events()
        if session is None:
            self._maybe_clear()
            return
        self._session = session

        tokens = []
        tok = session.add_media_properties_changed(self._on_media_properties_changed)
        tokens.append((session.remove_media_properties_changed, tok))

        # Timeline and playback-state events are what keep position honest
        # across seeks and pauses - the two moments a client extrapolating
        # from an old anchor is guaranteed to be wrong. Event-driven, so no
        # polling. Optional: an older projection may not expose them.
        for add_name, remove_name, handler in (
            (
                "add_timeline_properties_changed",
                "remove_timeline_properties_changed",
                self._on_timeline_changed,
            ),
            (
                "add_playback_info_changed",
                "remove_playback_info_changed",
                self._on_playback_info_changed,
            ),
        ):
            try:
                add = getattr(session, add_name)
                remove = getattr(session, remove_name)
                tokens.append((remove, add(handler)))
            except Exception:
                _LOGGER.debug("SMTC: %s unavailable", add_name, exc_info=True)

        self._session_tokens = tokens
        await self._fetch_and_push_metadata()

    def _detach_session_events(self):
        self._track_read.next()
        for remove_fn, token in self._session_tokens:
            try:
                remove_fn(token)
            except Exception:  # noqa: BLE001, S110
                pass
        self._session_tokens = []
        self._session = None

    # ------------------------------------------------------------------
    # Metadata
    # ------------------------------------------------------------------

    async def _fetch_and_push_metadata(self):
        session = self._session
        if session is None:
            return
        track_read = self._track_read.next()
        try:
            props = await session.try_get_media_properties_async()
        except Exception:  # noqa: BLE001
            _LOGGER.warning("SMTC: failed to fetch media properties")
            return

        position, duration, playing = await self._read_timing(session)

        # Stopped, or another session or track took over, meanwhile
        if not track_read.is_current():
            return

        if props is None:
            self._maybe_clear()
            return

        artist, album = props.artist or "", props.album_title or ""
        if _APPLE_MUSIC in _app_of(session).lower():
            artist, album = _artist_and_album_of_apple_music(artist, album)
        title = props.title or None
        artist = artist or None
        album = album or None

        self._last_title = title
        self._last_artist = artist
        self._last_album = album

        now_playing = getattr(self._ledfx, "now_playing", None)
        if now_playing is None:
            return

        # Metadata goes out FIRST and unconditionally. Reading the embedded
        # artwork stream can stall in a way asyncio cannot interrupt, and
        # awaiting it here previously took the whole track push down with it.
        now_playing.set_metadata(
            SOURCE_ID,
            TrackMetadata(
                source_id=SOURCE_ID,
                title=title,
                artist=artist,
                album=album,
                position=position,
                duration=duration,
                playing=playing,
            ),
        )
        _LOGGER.debug("SMTC: metadata pushed for %s", Named(title))

        # Artwork arrives when it arrives. Keep the task so stop() can cancel
        # it, and drop the previous track's read so its art cannot land late
        # on this one.
        if self._artwork_task is not None:
            self._artwork_task.cancel()
        self._artwork_task = asyncio.ensure_future(self._push_artwork(props))
        log_failure_of(self._artwork_task)

    async def _push_artwork(self, props: object) -> None:
        """Read and publish embedded artwork without blocking the track push."""
        art_bytes, art_content_type = await self._read_thumbnail(props)
        now_playing = getattr(self._ledfx, "now_playing", None)
        if now_playing is None:
            return
        cover = None
        if art_bytes and art_content_type:
            cover = await prepare_off_the_loop(
                now_playing,
                self._ledfx.asset_work,
                SOURCE_ID,
                art_bytes,
                art_content_type,
            )
        if cover is not None and not _looks_like_a_cover(cover.reference):
            _LOGGER.debug("SMTC: the player sent a video thumbnail, not a cover")
            cover.discard()
            cover = None
        if cover is None:
            now_playing.request_album_art_lookup(SOURCE_ID)
            return
        if now_playing.get_current().active_source_id == SOURCE_ID:
            now_playing.cancel_album_art_lookup()
        now_playing.publish_artwork(cover)
        _LOGGER.debug("SMTC: embedded artwork applied")

    async def _read_thumbnail(self, props: object):
        """Read embedded album art, bounded so it can never strand metadata.

        The WinRT stream calls are awaited on LedFx's loop from a WinRT
        callback thread, and a stall there would block the whole metadata push
        - which is exactly how this provider went silent once already. Cap it:
        artwork is a bonus, track info is not.
        """
        try:
            # Run in a worker thread with its own event loop. Awaiting the
            # WinRT stream calls directly on LedFx's running loop stalls
            # indefinitely - not even asyncio.wait_for can interrupt it - while
            # the identical code completes instantly under a fresh asyncio.run.
            return await self._read_in_time(
                self._session,
                functools.partial(self._read_thumbnail_blocking, props),
                _ARTWORK_READ_TIMEOUT,
            )
        except TimeoutError:
            _LOGGER.warning(
                "SMTC: timed out reading embedded artwork; "
                "falling back to album-art lookup"
            )
            return None, None
        except Exception:
            _LOGGER.warning(
                "SMTC: embedded artwork unavailable; falling back to album-art lookup",
                exc_info=True,
            )
            return None, None

    def _read_thumbnail_blocking(self, props):
        """Bridge into a private event loop on a worker thread."""
        return asyncio.run(self._read_thumbnail_inner(props))

    async def _read_thumbnail_inner(self, props: object):
        """Actual embedded-artwork read. See :meth:`_read_thumbnail`."""
        stream = None
        reader = None
        try:
            # Import first, and keep the .thumbnail access inside this try:
            # reading that property makes winrt lazily import the projection
            # package for its stream-reference type, and if
            # winrt-Windows.Storage.Streams is not installed that raises
            # ModuleNotFoundError - which getattr's default does NOT swallow.
            # Outside the try it takes the whole metadata push down with it.
            from winrt.windows.storage.streams import DataReader

            ref = getattr(props, "thumbnail", None)
            if ref is None:
                return None, None

            stream = await ref.open_read_async()
            size = getattr(stream, "size", 0) if stream is not None else 0
            if not size:
                return None, None

            content_type = getattr(stream, "content_type", None) or "image/jpeg"
            reader = DataReader(stream)
            await reader.load_async(size)
            data = bytes(bytearray(reader.read_buffer(size)))
            return (data, content_type) if data else (None, None)
        finally:
            for closeable in (reader, stream):
                try:
                    if closeable is not None:
                        closeable.close()
                except Exception:  # noqa: BLE001, S110
                    pass

    async def _push_timing(self):
        """Re-publish the current track with a fresh timing anchor.

        Same track identity, so the service treats it as a timing refresh: no
        artwork re-read, no album-art lookup. It decides whether this is worth
        forwarding by checking whether a client extrapolating from the last
        anchor would now be wrong.
        """
        if self._session is None or self._last_title is None:
            return

        now_playing = getattr(self._ledfx, "now_playing", None)
        if now_playing is None:
            return

        session = self._session
        position, duration, playing = await self._read_timing(session)
        if self._session is not session or (position is None and playing is None):
            return

        now_playing.set_metadata(
            SOURCE_ID,
            TrackMetadata(
                source_id=SOURCE_ID,
                title=self._last_title,
                artist=self._last_artist,
                album=self._last_album,
                position=position,
                duration=duration,
                playing=playing,
            ),
        )

    async def _read_timing(self, session: "Session | None" = None):
        """Playback timing, read off the loop.

        The WinRT calls are synchronous; running them on LedFx's event loop
        would risk stalling the loop itself, which is strictly worse than the
        artwork stall we already hit. Bounded and threaded for that reason.

        ``session`` defaults to the attached one; selection passes a candidate
        it has not attached to yet.
        """
        session = session if session is not None else self._session
        if session is None:
            return None, None, None
        try:
            return await self._read_in_time(
                session,
                functools.partial(self._read_timing_blocking, session),
                _TIMING_READ_TIMEOUT,
            )
        except TimeoutError:
            _LOGGER.warning("SMTC: timed out reading playback timing")
            return None, None, None
        except Exception:
            _LOGGER.debug("SMTC: timing unavailable", exc_info=True)
            return None, None, None

    async def _read_in_time(
        self, session: "Session", read: Callable[[], _T], timeout: float
    ) -> _T:
        """read() on a thread of its own, as a stalled WinRT call may never
        hand it back. Raises TimeoutError after timeout seconds, and at once
        while an earlier read of the same app still hangs: events keep coming,
        and each would leave one more thread behind."""
        app_id = _app_of(session)
        slow_read = self._slow_reads.get(app_id)
        if slow_read is not None and not slow_read.is_set():
            raise TimeoutError
        ended = threading.Event()

        def read_and_tell() -> _T:
            try:
                return read()
            finally:
                ended.set()

        try:
            return await asyncio.wait_for(
                on_a_daemon_thread(read_and_tell, f"Now playing: {app_id}"), timeout
            )
        except TimeoutError:
            self._slow_reads[app_id] = ended
            raise

    def _read_timing_blocking(self, session: "Session | None" = None):
        """Best-effort playback timing from the session we already hold.

        Deliberately opportunistic: read once, here, off the session object this
        handler already has. Nothing polls, so these are a snapshot taken when
        the metadata event fired - good enough for a client that extrapolates
        from a timestamp, and stale after a seek or pause until the next event.

        Any failure yields None rather than raising: timing is a bonus, and it
        must never cost us the track metadata itself.
        """
        position = duration = playing = None
        sampled_at: datetime | None = None
        session = session if session is not None else self._session
        if session is None:
            return position, duration, playing

        try:
            timeline = session.get_timeline_properties()
            if timeline is not None:
                if timeline.position is not None:
                    position = timeline.position.total_seconds()
                    sampled_at = timeline.last_updated_time
                if timeline.end_time is not None:
                    end = timeline.end_time.total_seconds()
                    # Sessions with no real media report a zero-length timeline.
                    if end > 0:
                        duration = end
        except Exception:
            _LOGGER.debug("SMTC: timeline properties unavailable", exc_info=True)

        try:
            info = session.get_playback_info()
            if info is not None and info.playback_status is not None:
                # Compare by name so this does not depend on the enum's
                # numeric layout in whichever winsdk build is installed.
                status = getattr(
                    info.playback_status, "name", str(info.playback_status)
                )
                playing = str(status).upper().endswith("PLAYING")
        except Exception:
            _LOGGER.debug("SMTC: playback info unavailable", exc_info=True)

        if playing and position is not None and sampled_at is not None:
            position = _position_now(position, sampled_at, duration)
        return position, duration, playing

    def _maybe_clear(self):
        if (
            self._last_title is None
            and self._last_artist is None
            and self._last_album is None
        ):
            return
        now_playing = getattr(self._ledfx, "now_playing", None)
        if now_playing is not None:
            now_playing.clear(SOURCE_ID)
        self._last_title = None
        self._last_artist = None
        self._last_album = None
