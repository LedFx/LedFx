"""Album-art resolver — orchestrates album-art provider lookups.

Triggered by track changes.  Runs lookups asynchronously so metadata
updates are never blocked.  Keeps only the last normalized track key to
avoid duplicate lookups for the same track.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from ledfx.log_records import Named
from ledfx.loop_thread import assert_loop_thread
from ledfx.nowplaying.album_art.base import AlbumArtProvider, SearchFailed
from ledfx.nowplaying.models import TrackMetadata

if TYPE_CHECKING:
    from ledfx.assets import AssetWork
    from ledfx.nowplaying.service import NowPlayingService, PreparedArtwork

_LOGGER = logging.getLogger(__name__)

# Content-type sniffing for raw bytes returned by providers
_MAGIC = [
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
]


def _detect_content_type(data: bytes) -> str:
    for magic, ct in _MAGIC:
        if data[: len(magic)] == magic:
            return ct
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


class AlbumArtResolver:
    """Orchestrator that resolves album art from an ordered list of providers.
    Loop only.

    Args:
        providers: Ordered list of :class:`AlbumArtProvider` instances.
        service: The :class:`~ledfx.nowplaying.service.NowPlayingService`
            instance to deliver resolved artwork to.
        loop: The core's event loop, which runs the lookups.
        asset_work: The core's, which decodes the covers.
    """

    def __init__(
        self,
        providers: list[AlbumArtProvider],
        service: NowPlayingService,
        loop: asyncio.AbstractEventLoop,
        asset_work: AssetWork,
    ) -> None:
        self._providers = providers
        self._service = service
        self._asset_work = asset_work
        self._loop = loop
        self._last_key: tuple[str, ...] | None = None
        # The last search found nothing as nobody answered: another one may help.
        self.got_no_answer = False
        self._resolve_task: asyncio.Task[None] | None = None

    def on_track_changed(self, metadata: TrackMetadata) -> None:
        """Called when a track change is detected.

        If the normalized key differs from the last lookup, schedules an
        async artwork resolution without blocking the caller.

        Args:
            metadata: The new track metadata.
        """
        assert_loop_thread(self._loop)
        key = self._normalize_key(metadata)
        if key == self._last_key:
            return

        self._last_key = key
        self.got_no_answer = False

        # Cancel any in-flight lookup for the previous track.
        if self._resolve_task is not None and not self._resolve_task.done():
            self._resolve_task.cancel()
            self._resolve_task = None

        # If the source already supplies an artwork URL, the service will
        # download it directly — MusicBrainz is only a fallback for sources
        # that provide no artwork (e.g. SMTC without thumbnail).
        if metadata.artwork_url:
            _LOGGER.debug(
                "AlbumArtResolver: artwork URL provided by source, skipping lookup"
            )
            return

        if not self._loop.is_running():
            _LOGGER.warning("AlbumArtResolver: no running event loop, skipping lookup")
            return

        self._resolve_task = self._loop.create_task(self._resolve(metadata))

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_key(metadata: TrackMetadata) -> tuple[str, ...]:
        return (
            (metadata.artist or "").strip().lower(),
            (metadata.title or "").strip().lower(),
            (metadata.album or "").strip().lower(),
        )

    def cancel_pending(self) -> None:
        """Cancel any in-flight provider lookup (e.g. source supplied artwork)."""
        if self._resolve_task is not None and not self._resolve_task.done():
            self._resolve_task.cancel()
            _LOGGER.debug("AlbumArtResolver: pending lookup cancelled")
        self._resolve_task = None

    def forget_track(self) -> None:
        """Cancel the lookup, and look the same track up again when it returns:
        its cover is gone."""
        self.cancel_pending()
        self._last_key = None
        self.got_no_answer = False

    async def _resolve(self, metadata: TrackMetadata) -> None:
        try:
            for provider in self._providers:
                try:
                    data = await provider.resolve(metadata)
                except SearchFailed as error:
                    _LOGGER.warning("No cover for now: %s", error)
                    self._last_key = None
                    self.got_no_answer = True
                    continue
                except Exception as exc:  # noqa: BLE001
                    _LOGGER.warning(
                        "AlbumArtResolver: provider %s raised: %s",
                        type(provider).__name__,
                        exc,
                    )
                    continue

                if data:
                    try:
                        await self._deliver(data)
                    except Exception as exc:  # noqa: BLE001
                        _LOGGER.warning(
                            "AlbumArtResolver: failed to deliver artwork: %s",
                            exc,
                        )
                    break
            else:
                _LOGGER.debug(
                    "AlbumArtResolver: no artwork found for %r - %r",
                    Named(metadata.artist),
                    Named(metadata.title),
                )
        finally:
            # A cancelled lookup ends after the next one has started.
            if self._resolve_task is asyncio.current_task():
                self._resolve_task = None
        self._service.drop_the_last_tracks_cover()

    async def _deliver(self, data: bytes) -> None:
        """Prepare the cover off the loop, then show it. A new track cancels
        this, and nothing shows. The cover belongs to the source active now."""
        source_id = self._service.get_current().active_source_id
        if source_id is None:
            return
        cover = await prepare_off_the_loop(
            self._service,
            self._asset_work,
            source_id,
            data,
            _detect_content_type(data),
        )
        if cover is None:
            return
        self._service.publish_artwork(cover)


async def prepare_off_the_loop(
    service: NowPlayingService,
    asset_work: AssetWork,
    source_id: str,
    data: bytes,
    content_type: str,
) -> PreparedArtwork | None:
    """NowPlayingService.prepare_artwork in a thread. Cancelled, it leaves no
    file behind. Loop only."""
    preparing = asset_work.decode(
        service.prepare_artwork, source_id, data, content_type
    )
    try:
        return await asyncio.shield(preparing)
    except asyncio.CancelledError:
        # The thread goes on: what it leaves has nobody else to delete it.
        preparing.add_done_callback(_discard_prepared)
        raise


def _discard_prepared(preparing: asyncio.Future[PreparedArtwork | None]) -> None:
    if preparing.cancelled() or preparing.exception() is not None:
        return
    cover = preparing.result()
    if cover is not None:
        cover.discard()
