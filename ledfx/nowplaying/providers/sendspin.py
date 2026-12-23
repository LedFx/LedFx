"""Sendspin Now Playing provider.

Receives track metadata from a Sendspin server via the aiosendspin client's
metadata listener and forwards it to the NowPlayingService.

Sendspin sends incremental state updates — fields set to UndefinedField mean
"not included in this message" (retain previous value), while explicit None
means "cleared". The provider accumulates state across messages.
"""

import asyncio
import io
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING, Protocol, TypedDict

from PIL import Image

from ledfx.loop_thread import call_on_loop, on_a_daemon_thread
from ledfx.nowplaying.models import TrackMetadata
from ledfx.utilities.security_utils import (
    MAX_IMAGE_SIZE_BYTES,
    refuse_too_many_scans,
)

if TYPE_CHECKING:
    from ledfx.nowplaying.service import NowPlayingService, PreparedArtwork

_LOGGER = logging.getLogger(__name__)

SOURCE_ID = "sendspin"
# How long the server may take to stream a cover before LedFx gets it from the
# URL in the metadata.
STREAMED_COVER_HEAD_START_SECONDS = 0.5
# Stands for a frame that is too large to keep, and is refused as any other that is
# no picture.
_TOO_LARGE_FRAME = b"too large"


@dataclass
class _ArtworkBatch:
    """Consecutive input frames. None drops superseded bytes, b"" clears."""

    payload: bytes | None
    clear: bool = False
    sealed: bool = False


class _EarlyHint(Enum):
    """Keep a channel clear or pre-track frame relevant for at most one track."""

    NONE = auto()
    CHANNEL_CLEAR = auto()
    COVERLESS_TRACK = auto()
    PRE_TRACK_FRAME = auto()
    REPLACEMENT = auto()

    def next_track(self) -> "_EarlyHint":
        if self is _EarlyHint.CHANNEL_CLEAR:
            return _EarlyHint.COVERLESS_TRACK
        if self is _EarlyHint.PRE_TRACK_FRAME:
            return _EarlyHint.REPLACEMENT
        return _EarlyHint.NONE


class _StreamArt(Enum):
    NONE = auto()
    CURRENT = auto()
    AWAITING_METADATA = auto()
    AWAITING_URL = auto()

    def advance(
        self,
        previous: TrackMetadata,
        current: TrackMetadata,
        url_sent: bool,
        title_sent: bool,
    ) -> "_StreamArt":
        if self is _StreamArt.NONE:
            return self
        track_changed = previous.track_identity() != current.track_identity()
        url_changed = previous.artwork_url != current.artwork_url
        # A replacement frame may precede the title and URL in separate
        # messages. An omitted URL is not confirmation of the inherited URL.
        if self is _StreamArt.AWAITING_METADATA:
            if url_changed or (track_changed and url_sent):
                return _StreamArt.CURRENT
            if track_changed and title_sent:
                return _StreamArt.AWAITING_URL
        elif self is _StreamArt.AWAITING_URL:
            # Artist/album may arrive separately after the title.
            if not track_changed or not title_sent:
                return _StreamArt.CURRENT if url_sent else self
            if not url_changed or not current.artwork_url:
                return _StreamArt.CURRENT
        if url_changed and current.artwork_url:
            return _StreamArt.NONE
        return self


class LedFxNowPlaying(Protocol):
    # LedFxCore sets now_playing only in async_start, so the attribute may be
    # missing at runtime: read it with getattr(..., None), not directly.
    @property
    def now_playing(self) -> "NowPlayingService | None": ...

    @property
    def loop(self) -> asyncio.AbstractEventLoop: ...


class _ServerState(Protocol):
    """Metadata field consumed from a Sendspin server state update."""

    @property
    def metadata(self) -> object: ...


class _SentMetadata(TypedDict, total=False):
    """What one message says about the track. A field it leaves out keeps its
    value; None clears it."""

    title: str | None
    artist: str | None
    album: str | None
    artwork_url: str | None


def _sent_metadata(server_state_payload: _ServerState) -> _SentMetadata | None:
    """None when the message isn't about the track. Safe from any thread."""
    from aiosendspin.models.metadata import SessionUpdateMetadata
    from aiosendspin.models.types import UndefinedField

    metadata = server_state_payload.metadata
    if not isinstance(metadata, SessionUpdateMetadata):
        return None
    sent: _SentMetadata = {}
    if not isinstance(metadata.title, UndefinedField):
        sent["title"] = metadata.title
    if not isinstance(metadata.artist, UndefinedField):
        sent["artist"] = metadata.artist
    if not isinstance(metadata.album, UndefinedField):
        sent["album"] = metadata.album
    if not isinstance(metadata.artwork_url, UndefinedField):
        sent["artwork_url"] = metadata.artwork_url
    return sent


class SendspinNowPlayingProvider:
    """Bridges Sendspin metadata callbacks to the NowPlayingService.

    on_metadata, on_artwork, clear and stop are called from the stream's
    thread, or from whichever thread closes the stream. They only hand over:
    everything else here, and every change they lead to, runs on the core's
    event loop, in the order it was reported.

    Created and owned by SendspinAudioStream. Receives ServerStatePayload
    objects from the aiosendspin metadata listener and normalizes them into
    TrackMetadata for the Now Playing Service.

    Accumulates state across incremental updates — only fields explicitly
    sent by the server are updated; UndefinedField values are ignored.

    Args:
        ledfx: LedFxCore instance (.now_playing may be absent or None).
    """

    def __init__(self, ledfx: LedFxNowPlaying) -> None:
        self._ledfx = ledfx
        self._last_artwork_url: str | None = None
        self._fallback: asyncio.Task[None] | None = None
        self._download: asyncio.Task[tuple[bytes, str] | tuple[None, None]] | None = (
            None
        )
        self._worker: asyncio.Task[None] | None = None
        self._pending: bytes | None = None
        self._ingress_lock = threading.Lock()
        self._epoch = 0
        self._stopped = False
        self._incoming: _ArtworkBatch | None = None
        self._ready: tuple[bytes, str, str] | None = None
        self._retries: dict[str, tuple[float, float]] = {}
        self._generation = 0
        # Track the published cover and the latest unverified frame separately.
        # Metadata can advance both while the worker is decoding the frame.
        self._stream_art = _StreamArt.NONE
        self._frame_art = _StreamArt.NONE
        self._hint = _EarlyHint.NONE
        # The track that the last cover from a URL is right for
        self._cover_of: tuple[str | None, ...] | None = None
        # Accumulated track state (survives across incremental updates)
        self._title: str | None = None
        self._artist: str | None = None
        self._album: str | None = None
        self._artwork_url: str | None = None
        _LOGGER.info("Sendspin Now Playing provider initialized")

    def _dispatch(self, callback: Callable[[], None]) -> None:
        # Sendspin's loop also schedules audio. Keep all state transitions,
        # including disconnect, in FIFO order on the core's event loop.
        call_on_loop(self._ledfx.loop, callback)

    def on_metadata(self, server_state_payload: _ServerState) -> None:
        """Handle a server/state update from aiosendspin."""
        sent = _sent_metadata(server_state_payload)
        # A later frame must not run ahead of this metadata update.
        with self._ingress_lock:
            if self._stopped:
                return
            if self._incoming:
                self._incoming.sealed = True
            epoch = self._epoch
        if sent is not None:
            self._dispatch(lambda: self._apply_metadata(sent, epoch))

    def _apply_metadata(self, sent: _SentMetadata, epoch: int) -> None:
        if epoch != self._epoch:
            return  # the stream disconnected or stopped since
        self._title = sent.get("title", self._title)
        self._artist = sent.get("artist", self._artist)
        self._album = sent.get("album", self._album)
        self._artwork_url = sent.get("artwork_url", self._artwork_url)

        # Build TrackMetadata from accumulated state
        track_metadata = TrackMetadata(
            source_id=SOURCE_ID,
            title=self._title,
            artist=self._artist,
            album=self._album,
            artwork_url=self._artwork_url,
        )

        # Forward to Now Playing Service
        now_playing = getattr(self._ledfx, "now_playing", None)
        if now_playing is None:
            return
        previous = now_playing.get_current().metadata
        if not previous or previous.source_id != SOURCE_ID:
            previous = TrackMetadata(source_id=SOURCE_ID)
        if previous.track_identity() != track_metadata.track_identity():
            self._hint = self._hint.next_track()
        url_sent = "artwork_url" in sent
        title_sent = "title" in sent
        self._stream_art = self._stream_art.advance(
            previous, track_metadata, url_sent, title_sent
        )
        self._frame_art = self._frame_art.advance(
            previous, track_metadata, url_sent, title_sent
        )
        now_playing.set_metadata(SOURCE_ID, track_metadata)
        if self._shows_the_urls_cover(now_playing):
            self._cover_of = track_metadata.track_identity()
        self._schedule_fallback(now_playing)

    def _invalidate_frames(self) -> None:
        self._generation += 1
        self._pending = None
        self._frame_art = self._stream_art = _StreamArt.NONE

    def _record_failure(self, url: str) -> None:
        # Progress ticks can arrive much faster than a failed server recovers.
        _, delay = self._retries.pop(url, (0, 2.5))
        delay = min(300, delay * 2)
        if len(self._retries) >= 32:
            del self._retries[next(iter(self._retries))]
        self._retries[url] = (monotonic() + delay, delay)

    def _schedule_fallback(self, now_playing: "NowPlayingService") -> None:
        if self._stream_art is not _StreamArt.NONE:
            return
        current = now_playing.get_current().artwork
        if self._artwork_url == self._last_artwork_url and (
            self._artwork_url is None
            or (current and current.url == self._artwork_url)
            or (self._fallback and not self._fallback.done())
        ):
            return
        self._last_artwork_url = self._artwork_url
        self.cancel_fallback()
        if self._artwork_url is None:
            if current and current.url:
                now_playing.clear_artwork(SOURCE_ID)
            return
        if self._has_to_wait(self._artwork_url) and not self._shows_old_cover(
            now_playing
        ):
            return
        self._fallback = asyncio.create_task(
            self._fetch_fallback(now_playing, self._artwork_url)
        )

    def _has_to_wait(self, url: str) -> bool:
        """Its last download failed, and the next try isn't due yet."""
        return monotonic() < self._retries.get(url, (0, 0))[0]

    def _shows_the_urls_cover(self, service: "NowPlayingService") -> bool:
        """Did the cover on show come from the URL of the track that plays?"""
        artwork = service.get_current().artwork
        return (
            artwork is not None
            and artwork.url is not None
            and artwork.url == self._artwork_url
        )

    def _shows_old_cover(self, service: "NowPlayingService") -> bool:
        """Did the cover on show come from the URL of another track? Nothing says which
        track a streamed one is for, as it can come before its track. So it is never
        taken for old: some servers stream covers, and tell URLs LedFx can't reach."""
        state = service.get_current()
        return (
            state.artwork is not None
            and state.artwork.url is not None
            and state.metadata is not None
            and state.metadata.track_identity() != self._cover_of
        )

    def _drop_old_cover(self, service: "NowPlayingService") -> None:
        """The URL of this track's cover is no use."""
        if self._shows_old_cover(service):
            service.clear_artwork(SOURCE_ID)

    def _refuse_frame(self, service: "NowPlayingService") -> None:
        """The server streamed a new cover that is no use, so the one on show is no
        longer right, unless it came from the URL of the track that plays."""
        if self._shows_the_urls_cover(service):
            return
        self._stream_art = _StreamArt.NONE
        service.clear_artwork(SOURCE_ID)
        self._schedule_fallback(service)

    async def _fetch_fallback(self, service: "NowPlayingService", url: str) -> None:
        """Give the binary channel first chance; never block audio on HTTP."""
        await asyncio.sleep(STREAMED_COVER_HEAD_START_SECONDS)
        # Cancelling a waiter cannot stop urllib in a thread. Keep that task
        # alive and wait for its slot before starting the latest request. The
        # download's time limit bounds this wait too.
        if self._download and not self._download.done():
            await asyncio.shield(self._download)
        if self._has_to_wait(url):
            self._drop_old_cover(service)
            return
        self._download = asyncio.create_task(self._download_url(service, url))
        data, mime = await asyncio.shield(self._download)
        if not data or mime is None:
            self._drop_old_cover(service)
            return
        self._ready = (data, mime, url)
        await asyncio.shield(self._start_worker(service))

    async def _download_url(
        self, service: "NowPlayingService", url: str
    ) -> tuple[bytes, str] | tuple[None, None]:
        # A cancelled waiter must not lose backoff for a failed HTTP request.
        epoch = self._epoch
        result = await on_a_daemon_thread(
            partial(service._download_image, url), "CoverDownload"
        )
        if epoch == self._epoch and (not result[0] or result[1] is None):
            self._record_failure(url)
        return result

    def cancel_fallback(self) -> None:
        self._ready = None
        if self._fallback is not None:
            self._fallback.cancel()
            self._fallback = None

    def on_artwork(self, channel: int, payload: bytes) -> None:
        """Receive the negotiated album channel. Empty frames clear artwork."""
        if channel != 0:
            return
        if len(payload) > MAX_IMAGE_SIZE_BYTES:
            payload = _TOO_LARGE_FRAME
        # Bound retained bytes before crossing from the audio thread. Preserve
        # an intervening clear even if a subsequent frame is malformed.
        with self._ingress_lock:
            if self._stopped:
                return
            if self._incoming is not None:
                if not self._incoming.sealed:
                    self._incoming.payload = payload
                    self._incoming.clear |= not payload
                    return
                # Preserve the frame's position relative to metadata but
                # release its bytes before scheduling the replacement.
                self._incoming.payload = None
            batch = self._incoming = _ArtworkBatch(payload, not payload)
            epoch = self._epoch
        self._dispatch(lambda: self._drain_artwork(batch, epoch))

    def _drain_artwork(self, batch: _ArtworkBatch, epoch: int) -> None:
        with self._ingress_lock:
            if epoch != self._epoch:
                return
            if batch is self._incoming:
                self._incoming = None
            payload, clear = batch.payload, batch.clear
        service = getattr(self._ledfx, "now_playing", None)
        if service is None:
            return
        if clear:
            # A channel clear does not revoke a still-current URL request.
            self._invalidate_frames()
            self._hint = _EarlyHint.CHANNEL_CLEAR
            service.clear_artwork(SOURCE_ID)
        if not payload:
            if clear:
                self._schedule_fallback(service)
            elif not (self._title or self._artist or self._album or self._artwork_url):
                # Only the ordering of a superseded pre-track frame matters;
                # it is not itself a usable or pending cover.
                self._hint = _EarlyHint.PRE_TRACK_FRAME
            return
        self._frame_art = self._classify_frame(service)
        self._pending = payload
        self._start_worker(service)
        if clear:
            self._schedule_fallback(service)

    def _classify_frame(self, service: "NowPlayingService") -> _StreamArt:
        """A replacement or a frame before any track can announce a new album."""
        current = service.get_current().artwork
        # After an explicit channel clear, Music Assistant can send the
        # next cover while the coverless track's metadata is still active.
        if (
            not (self._title or self._artist or self._album or self._artwork_url)
            or self._hint is _EarlyHint.REPLACEMENT
            or (
                self._hint in (_EarlyHint.CHANNEL_CLEAR, _EarlyHint.COVERLESS_TRACK)
                and not self._artwork_url
            )
            or (self._frame_art is not _StreamArt.NONE and not self._artwork_url)
            or self._stream_art is not _StreamArt.NONE
            or (
                current
                and current.source_id == SOURCE_ID
                and current.url
                and current.url == self._artwork_url
            )
        ):
            return _StreamArt.AWAITING_METADATA
        return _StreamArt.CURRENT if self._artwork_url else _StreamArt.AWAITING_URL

    def _start_worker(self, service: "NowPlayingService") -> asyncio.Task[None]:
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._process(service))
        return self._worker

    @staticmethod
    def _prepare(
        service: "NowPlayingService", payload: bytes, mime: str | None, url: str | None
    ) -> "PreparedArtwork | None":
        if mime:
            return service.prepare_artwork(SOURCE_ID, payload, mime, url)
        try:
            with Image.open(io.BytesIO(payload), formats=["JPEG", "PNG"]) as image:
                if max(image.size) > 512:
                    return None
                refuse_too_many_scans(image)
                image.load()
                mime = "image/png" if image.format == "PNG" else "image/jpeg"
        # SyntaxError for a PNG that is broken in the middle
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
            _LOGGER.warning("Ignoring invalid Sendspin album artwork")
            return None
        return service.prepare_artwork(SOURCE_ID, payload, mime)

    async def _process(self, service: "NowPlayingService") -> None:
        """One writer. A ready fallback gets a turn before the next queued frame."""
        while True:
            generation = self._generation
            # Compare request identity, not just URLs: A -> B -> A revokes
            # the first A, even if its preparation hasn't finished yet.
            request = self._fallback
            if self._ready:
                payload, mime, url = self._ready
                self._ready = None
            elif self._pending:
                payload, self._pending = self._pending, None
                mime = url = None
            else:
                break
            try:
                cover = await asyncio.to_thread(
                    self._prepare, service, payload, mime, url
                )
                if (url and request is not self._fallback) or (
                    url is None
                    and (
                        generation != self._generation
                        or self._pending is not None
                        or self._frame_art is _StreamArt.NONE
                    )
                ):
                    if cover:
                        cover.discard()
                    continue
                if cover:
                    previous = service.get_current().artwork
                    service.publish_artwork(cover, activate=url is None)
                    state = service.get_current()
                    if state.artwork == cover.reference:
                        self._hint = _EarlyHint.NONE
                        if url is None:
                            # A late channel copy of a downloaded cover changes
                            # its URL, not its association with the current track.
                            if (
                                not previous
                                or previous.source_id != SOURCE_ID
                                or previous.hash != cover.reference.hash
                            ):
                                self._stream_art = self._frame_art
                            elif self._stream_art is _StreamArt.NONE:
                                self._stream_art = _StreamArt.CURRENT
                            self.cancel_fallback()
                        else:
                            self._retries.pop(url, None)
                            if state.metadata:
                                self._cover_of = state.metadata.track_identity()
                        continue
                if url:
                    self._drop_old_cover(service)
                else:
                    self._refuse_frame(service)
            except Exception:
                _LOGGER.exception("Failed to process Sendspin artwork")
            finally:
                if url is None and self._pending is None:
                    self._frame_art = _StreamArt.NONE
            if url and request is self._fallback:
                self._record_failure(url)

    def clear(self) -> None:
        """The server disconnected: clear Now Playing and what was sent so far."""
        self._end_connection(stopped=False)

    def stop(self) -> None:
        """The stream closed: clear, and drop all that its thread still
        reports, even a late clear. The next stream may be playing by then."""
        self._end_connection(stopped=True)

    def _end_connection(self, *, stopped: bool) -> None:
        with self._ingress_lock:
            if self._stopped:
                return
            self._stopped = stopped
            self._epoch += 1
            if self._incoming:
                self._incoming.payload = b""
            self._incoming = None
        self._dispatch(self._clear)

    def _clear(self) -> None:
        self._invalidate_frames()
        self.cancel_fallback()
        self._retries.clear()
        self._hint = _EarlyHint.NONE
        now_playing = getattr(self._ledfx, "now_playing", None)
        if now_playing is not None:
            now_playing.clear(SOURCE_ID)
        self._last_artwork_url = None
        self._title = None
        self._artist = None
        self._album = None
        self._artwork_url = None
        _LOGGER.info("Sendspin Now Playing provider cleared")
