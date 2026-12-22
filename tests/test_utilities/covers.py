"""Show a cover in a test, as a source of tracks does."""

from ledfx.nowplaying.service import NowPlayingService


def show_cover(
    service: NowPlayingService,
    source_id: str,
    data: bytes,
    content_type: str,
    url: str | None = None,
    artwork_hash: str | None = None,
) -> bool:
    """Whether the cover shown is another one now."""
    cover = service.prepare_artwork(source_id, data, content_type, url, artwork_hash)
    return cover is not None and service.publish_artwork(cover)
