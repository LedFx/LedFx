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
from collections.abc import Callable
from enum import Enum, auto
from time import monotonic
from typing import TYPE_CHECKING, Protocol

from PIL import Image

from ledfx.nowplaying.models import TrackMetadata
from ledfx.utilities.security_utils import MAX_IMAGE_SIZE_BYTES

if TYPE_CHECKING:
    from ledfx.nowplaying.service import NowPlayingService, PreparedArtwork

_LOGGER = logging.getLogger(__name__)

SOURCE_ID = "sendspin"


class _StreamArt(Enum):
    NONE = auto()
    CURRENT = auto()
    AWAITING_METADATA = auto()


class LedFxNowPlaying(Protocol):
    # LedFxCore sets now_playing only in async_start, so the attribute may be
    # missing at runtime: read it with getattr(..., None), not directly.
    @property
    def now_playing(self) -> "NowPlayingService | None": ...


class _ServerState(Protocol):
    """Metadata field consumed from a Sendspin server state update."""

    @property
    def metadata(self) -> object: ...


class SendspinNowPlayingProvider:
    """Bridges Sendspin metadata callbacks to the NowPlayingService.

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
        self._ready: tuple[bytes, str, str] | None = None
        self._retries: dict[str, tuple[float, float]] = {}
        self._generation = 0
        self._stream_art = _StreamArt.NONE
        # Accumulated track state (survives across incremental updates)
        self._title: str | None = None
        self._artist: str | None = None
        self._album: str | None = None
        self._artwork_url: str | None = None
        _LOGGER.info("Sendspin Now Playing provider initialized")

    def _dispatch(self, callback: Callable[[], None]) -> None:
        # Sendspin's loop also schedules audio. Keep all state transitions,
        # including disconnect, in FIFO order on the core's event loop.
        loop = getattr(self._ledfx, "loop", None)
        if isinstance(loop, asyncio.AbstractEventLoop):
            if not loop.is_closed():
                loop.call_soon_threadsafe(callback)
        else:
            callback()

    def on_metadata(self, server_state_payload: _ServerState) -> None:
        self._dispatch(lambda: self._on_metadata(server_state_payload))

    def _on_metadata(self, server_state_payload: _ServerState) -> None:
        """Handle a server/state metadata update from aiosendspin.

        Sendspin sends incremental updates. UndefinedField means "not sent"
        (keep previous), None means "explicitly cleared", and a value means
        "updated to this".

        Args:
            server_state_payload: _ServerState from the metadata callback.
        """
        from aiosendspin.models.metadata import SessionUpdateMetadata
        from aiosendspin.models.types import UndefinedField

        metadata = server_state_payload.metadata
        if metadata is None:
            return

        if not isinstance(metadata, SessionUpdateMetadata):
            _LOGGER.debug("Ignoring non-metadata server state update")
            return

        # Omitted fields retain their previous value; explicit None clears it.
        if not isinstance(metadata.title, UndefinedField):
            self._title = metadata.title
        if not isinstance(metadata.artist, UndefinedField):
            self._artist = metadata.artist
        if not isinstance(metadata.album, UndefinedField):
            self._album = metadata.album
        if not isinstance(metadata.artwork_url, UndefinedField):
            self._artwork_url = metadata.artwork_url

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
        if self._stream_art is not _StreamArt.NONE and previous:
            # Channel frames have no URL. A replacement cover can precede
            # its metadata; associate it once, ignoring progress-only ticks.
            url_changed = previous.artwork_url != self._artwork_url
            if self._stream_art is _StreamArt.AWAITING_METADATA and (
                url_changed
                or previous.track_identity() != track_metadata.track_identity()
            ):
                self._stream_art = _StreamArt.CURRENT
            elif url_changed and self._artwork_url:
                self._stream_art = _StreamArt.NONE
        now_playing.set_metadata(SOURCE_ID, track_metadata)
        self._schedule_fallback(now_playing)

    def _invalidate_pending(self) -> None:
        self._generation += 1
        self._pending = None
        self.cancel_fallback()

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
        if monotonic() < self._retries.get(self._artwork_url, (0, 0))[0]:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            if now_playing.set_artwork_url(SOURCE_ID, self._artwork_url):
                self._retries.pop(self._artwork_url, None)
            else:
                self._record_failure(self._artwork_url)
        else:
            self._fallback = loop.create_task(
                self._fetch_fallback(now_playing, self._artwork_url)
            )

    async def _fetch_fallback(self, service: "NowPlayingService", url: str) -> None:
        """Give the binary channel first chance; never block audio on HTTP."""
        await asyncio.sleep(0.5)
        # Cancelling a waiter cannot stop urllib in a thread. Keep that task
        # alive and wait for its slot before starting the latest request.
        if self._download and not self._download.done():
            await asyncio.shield(self._download)
        self._download = asyncio.create_task(
            asyncio.to_thread(service._download_image, url)
        )
        data, mime = await asyncio.shield(self._download)
        if not data or mime is None:
            self._record_failure(url)
            return
        self._ready = (data, mime, url)
        await asyncio.shield(self._start_worker(service))

    def cancel_fallback(self) -> None:
        self._ready = None
        if self._fallback is not None:
            self._fallback.cancel()
            self._fallback = None

    def on_artwork(self, channel: int, payload: bytes) -> None:
        """Receive the negotiated album channel. Empty frames clear artwork."""
        self._dispatch(lambda: self._on_artwork(channel, payload))

    def _on_artwork(self, channel: int, payload: bytes) -> None:
        service = getattr(self._ledfx, "now_playing", None)
        if service is None or channel != 0 or len(payload) > MAX_IMAGE_SIZE_BYTES:
            return
        if not payload:
            self._invalidate_pending()
            self._stream_art = _StreamArt.NONE
            service.clear_artwork(SOURCE_ID)
            self._schedule_fallback(service)
            return
        self._pending = payload
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            asyncio.run(self._process(service))
        else:
            self._start_worker(service)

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
                image.load()
                mime = "image/png" if image.format == "PNG" else "image/jpeg"
        except (OSError, ValueError, Image.DecompressionBombError):
            _LOGGER.warning("Ignoring invalid Sendspin album artwork")
            return None
        return service.prepare_artwork(SOURCE_ID, payload, mime)

    async def _process(self, service: "NowPlayingService") -> None:
        """One writer. A ready fallback gets a turn before the next queued frame."""
        while True:
            generation = self._generation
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
                if (
                    generation != self._generation
                    or (url and url != self._artwork_url)
                    or (url is None and self._pending is not None)
                ):
                    if cover:
                        cover.discard()
                    continue
                if cover:
                    if service.get_current().active_source_id != SOURCE_ID:
                        service.set_metadata(
                            SOURCE_ID, TrackMetadata(source_id=SOURCE_ID)
                        )
                    previous = service.get_current().artwork
                    changed = service.publish_artwork(cover)
                    if service.get_current().artwork == cover.reference:
                        if url is None:
                            # A replacement frame with no outstanding URL
                            # may announce the next album. Replays of the
                            # same frame must not claim a later URL.
                            if changed and (
                                not self._artwork_url
                                or self._stream_art is not _StreamArt.NONE
                                or (previous and previous.url == self._artwork_url)
                            ):
                                self._stream_art = _StreamArt.AWAITING_METADATA
                            elif self._stream_art is _StreamArt.NONE:
                                self._stream_art = _StreamArt.CURRENT
                            self.cancel_fallback()
                        else:
                            self._retries.pop(url, None)
                        continue
            except Exception:
                _LOGGER.exception("Failed to process Sendspin artwork")
            if url:
                self._record_failure(url)

    def clear(self) -> None:
        """Clear Now Playing state and reset accumulated state."""
        self._dispatch(self._clear)

    def _clear(self) -> None:
        self._invalidate_pending()
        self._retries.clear()
        self._stream_art = _StreamArt.NONE
        now_playing = getattr(self._ledfx, "now_playing", None)
        if now_playing is not None:
            now_playing.clear(SOURCE_ID)
        self._last_artwork_url = None
        self._title = None
        self._artist = None
        self._album = None
        self._artwork_url = None
        _LOGGER.info("Sendspin Now Playing provider cleared")
