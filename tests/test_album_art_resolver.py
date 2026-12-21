"""AlbumArtResolver keeps track of the one lookup it has running."""

import asyncio
from unittest.mock import MagicMock

from ledfx.nowplaying.album_art.base import AlbumArtProvider
from ledfx.nowplaying.album_art.resolver import AlbumArtResolver
from ledfx.nowplaying.models import TrackMetadata


class SlowProvider(AlbumArtProvider):
    """Finds every cover, once the test lets it answer."""

    def __init__(self) -> None:
        self.may_answer = asyncio.Event()
        self.started: list[str | None] = []

    async def resolve(self, metadata: TrackMetadata) -> bytes | None:
        self.started.append(metadata.title)
        await self.may_answer.wait()
        return b"cover"


async def _let_tasks_run() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_a_cancelled_lookup_does_not_forget_the_one_after_it() -> None:
    """The source's own artwork arrives while the second track's lookup runs,
    so that lookup must still be there to cancel."""
    provider = SlowProvider()
    service = MagicMock()
    resolver = AlbumArtResolver(providers=[provider], service=service)
    resolver.on_track_changed(TrackMetadata(source_id="smtc", title="A"))
    await _let_tasks_run()
    resolver.on_track_changed(TrackMetadata(source_id="smtc", title="B"))
    await _let_tasks_run()
    assert provider.started == ["A", "B"]

    resolver.cancel_pending()
    provider.may_answer.set()
    await _let_tasks_run()

    service.set_artwork_resolved.assert_not_called()
