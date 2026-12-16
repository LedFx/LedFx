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
from typing import TYPE_CHECKING, Protocol

from PIL import Image

from ledfx.nowplaying.models import TrackMetadata
from ledfx.utilities.security_utils import MAX_IMAGE_SIZE_BYTES

if TYPE_CHECKING:
    from ledfx.nowplaying.service import NowPlayingService

_LOGGER = logging.getLogger(__name__)

SOURCE_ID = "sendspin"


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
        self._download: asyncio.Task[tuple] | None = None
        self._worker: asyncio.Task[None] | None = None
        self._pending: bytes | None = None
        self._generation = 0
        self._has_stream_art = False
        # Accumulated track state (survives across incremental updates)
        self._title: str | None = None
        self._artist: str | None = None
        self._album: str | None = None
        self._artwork_url: str | None = None
        _LOGGER.info("Sendspin Now Playing provider initialized")

    def on_metadata(self, server_state_payload: _ServerState) -> None:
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
        if (
            self._has_stream_art
            and self._artwork_url
            and previous
            and any(previous.track_identity())
            and previous.track_identity() != track_metadata.track_identity()
        ):
            # Metadata and channel artwork are independently retained. A new
            # track may need URL fallback, but does not revoke a valid cover.
            self._has_stream_art = False
            self._last_artwork_url = None
        now_playing.set_metadata(SOURCE_ID, track_metadata)
        self._schedule_fallback(now_playing)

    def _reset_artwork(self, service: "NowPlayingService") -> None:
        self._generation += 1
        self._pending = None
        self._has_stream_art = False
        self.cancel_fallback()
        self._last_artwork_url = None
        service.clear_artwork(SOURCE_ID)

    def _schedule_fallback(self, now_playing: "NowPlayingService") -> None:
        if self._has_stream_art:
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
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            now_playing.set_artwork_url(SOURCE_ID, self._artwork_url)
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
        if data:
            while self._worker and not self._worker.done():
                await asyncio.shield(self._worker)
            if not self._has_stream_art:
                self._worker = asyncio.create_task(
                    self._process(service, self._generation, data, mime, url)
                )
                await asyncio.shield(self._worker)

    def cancel_fallback(self) -> None:
        if self._fallback is not None:
            self._fallback.cancel()
            self._fallback = None

    def on_artwork(self, channel: int, payload: bytes) -> None:
        """Receive the negotiated album channel. Empty frames clear artwork."""
        service = getattr(self._ledfx, "now_playing", None)
        if service is None or channel != 0 or len(payload) > MAX_IMAGE_SIZE_BYTES:
            return
        if not payload:
            self._reset_artwork(service)
            self._schedule_fallback(service)
            return
        # A burst occupies at most one worker and one pending frame.
        if self._worker and not self._worker.done():
            self._pending = payload
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            asyncio.run(self._process(service, self._generation, payload))
        else:
            self._worker = loop.create_task(
                self._process(service, self._generation, payload)
            )

    @staticmethod
    def _prepare(
        service: "NowPlayingService", payload: bytes, mime: str | None, url: str | None
    ):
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

    async def _process(
        self,
        service: "NowPlayingService",
        generation: int,
        payload: bytes,
        mime: str | None = None,
        url: str | None = None,
    ) -> None:
        while payload:
            try:
                if generation != self._generation:
                    continue
                cover = await asyncio.to_thread(
                    self._prepare, service, payload, mime, url
                )
                if (
                    cover
                    and generation == self._generation
                    and (url is None or url == self._artwork_url)
                ):
                    if service.get_current().active_source_id != SOURCE_ID:
                        service.set_metadata(
                            SOURCE_ID, TrackMetadata(source_id=SOURCE_ID)
                        )
                    service.publish_artwork(cover)
                    if url is None and service.get_current().artwork == cover.reference:
                        self._has_stream_art = True
                        self.cancel_fallback()
                elif cover:
                    cover.discard()
            except Exception:
                _LOGGER.exception("Failed to process Sendspin artwork")
            finally:
                payload, self._pending = self._pending or b"", None
                generation = self._generation
                mime = url = None

    def clear(self) -> None:
        """Clear Now Playing state and reset accumulated state."""
        self.cancel_fallback()
        self._generation += 1
        self._pending = None
        self._has_stream_art = False
        now_playing = getattr(self._ledfx, "now_playing", None)
        if now_playing is not None:
            now_playing.clear(SOURCE_ID)
        self._last_artwork_url = None
        self._title = None
        self._artist = None
        self._album = None
        self._artwork_url = None
        _LOGGER.info("Sendspin Now Playing provider cleared")
