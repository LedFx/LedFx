"""AlbumArtResolver looks covers up on the core's loop, one track at a time."""

import asyncio
import threading
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from ledfx.assets import AssetWork, StagedAsset
from ledfx.nowplaying.album_art.base import AlbumArtProvider, SearchFailed
from ledfx.nowplaying.album_art.resolver import AlbumArtResolver
from ledfx.nowplaying.models import ArtworkReference, NowPlayingState, TrackMetadata
from ledfx.nowplaying.service import NowPlayingService, PreparedArtwork
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.loop_in_thread import loop_running_in_another_thread


class SlowProvider(AlbumArtProvider):
    """Finds every cover, once the test lets it answer."""

    def __init__(self) -> None:
        self.may_answer = asyncio.Event()
        self.started: list[str | None] = []

    async def resolve(self, metadata: TrackMetadata) -> bytes | None:
        self.started.append(metadata.title)
        await self.may_answer.wait()
        return b"cover"


def _track(title: str) -> TrackMetadata:
    return TrackMetadata(source_id="smtc", title=title)


async def _let_tasks_run() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


@pytest.fixture
def service() -> MagicMock:
    service = MagicMock(spec=NowPlayingService)
    service.get_current.return_value = NowPlayingState(active_source_id="smtc")
    return service


@pytest.fixture
def provider() -> SlowProvider:
    return SlowProvider()


@pytest.fixture
async def resolver(service: MagicMock, provider: SlowProvider) -> AlbumArtResolver:
    return AlbumArtResolver(
        [provider], service, asyncio.get_running_loop(), AssetWork()
    )


async def test_a_cancelled_lookup_does_not_forget_the_one_after_it(
    resolver: AlbumArtResolver, provider: SlowProvider, service: MagicMock
) -> None:
    """The source's own artwork arrives while the second track's lookup runs,
    so that lookup must still be there to cancel."""
    resolver.on_track_changed(_track("A"))
    await _let_tasks_run()
    resolver.on_track_changed(_track("B"))
    await _let_tasks_run()
    assert provider.started == ["A", "B"]

    resolver.cancel_pending()
    provider.may_answer.set()
    await _let_tasks_run()

    service.prepare_artwork.assert_not_called()


async def test_a_forgotten_track_is_looked_up_again(
    resolver: AlbumArtResolver, provider: SlowProvider, service: MagicMock
) -> None:
    resolver.on_track_changed(_track("A"))
    await _let_tasks_run()
    resolver.forget_track()
    provider.may_answer.set()
    await _let_tasks_run()
    service.prepare_artwork.assert_not_called()

    resolver.on_track_changed(_track("A"))
    await _let_tasks_run()
    assert provider.started == ["A", "A"]
    resolver.cancel_pending()


@pytest.mark.parametrize(
    ("failure", "times"), [(SearchFailed("It is too busy"), 2), (None, 1)]
)
async def test_only_a_search_with_an_answer_is_remembered(
    service: MagicMock, failure: SearchFailed | None, times: int
) -> None:
    """Without one, the same song can ask again."""
    provider = MagicMock(spec=AlbumArtProvider)
    provider.resolve = AsyncMock(return_value=None, side_effect=failure)
    resolver = AlbumArtResolver(
        [provider], service, asyncio.get_running_loop(), AssetWork()
    )
    for _ in range(2):
        resolver.on_track_changed(_track("A"))
        await _let_tasks_run()
    assert provider.resolve.await_count == times
    assert service.drop_the_last_tracks_cover.call_count == times


async def test_a_cover_is_prepared_off_the_loop_and_published_on_it(
    resolver: AlbumArtResolver, provider: SlowProvider, service: MagicMock
) -> None:
    ran_on: dict[str, int] = {}
    cover = PreparedArtwork(ArtworkReference(source_id="smtc"))
    published = asyncio.Event()

    def prepare(source_id: str, data: bytes, content_type: str) -> PreparedArtwork:
        ran_on["prepare"] = threading.get_ident()
        return cover

    def publish(prepared: PreparedArtwork) -> bool:
        ran_on["publish"] = threading.get_ident()
        assert prepared is cover
        published.set()
        return True

    service.prepare_artwork.side_effect = prepare
    service.publish_artwork.side_effect = publish
    provider.may_answer.set()

    resolver.on_track_changed(_track("A"))
    await asyncio.wait_for(published.wait(), 5)

    assert ran_on["prepare"] != threading.get_ident()
    assert ran_on["publish"] == threading.get_ident()


async def test_a_cover_is_read_on_one_of_the_two_picture_threads(
    provider: SlowProvider, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each thread that reads covers keeps the memory of its largest one."""
    core = fake_ledfx()
    core.loop = asyncio.get_running_loop()
    core.config_dir = str(tmp_path)
    monkeypatch.setattr(
        "ledfx.nowplaying.service.MusicBrainzArtProvider", lambda: provider
    )
    core.now_playing = service = NowPlayingService(core)
    read_on = asyncio.get_running_loop().create_future()

    def prepare(source_id: str, data: bytes, content_type: str) -> None:
        core.loop.call_soon_threadsafe(
            read_on.set_result, threading.current_thread().name
        )

    monkeypatch.setattr(service, "prepare_artwork", prepare)
    provider.may_answer.set()
    service.set_metadata("smtc", _track("A"))
    service.request_album_art_lookup("smtc")

    assert (await asyncio.wait_for(read_on, 5)).startswith("pictures")


async def test_a_cover_whose_track_is_over_leaves_nothing_behind(
    resolver: AlbumArtResolver,
    provider: SlowProvider,
    service: MagicMock,
    tmp_path: Path,
) -> None:
    """The track changes while its cover is prepared, which can't be stopped."""
    private_file = tmp_path / ".asset_a.tmp"
    private_file.write_bytes(b"cover")
    staged = StagedAsset(str(private_file), str(tmp_path / "a.png"), "a.png")
    preparing, may_finish = threading.Event(), threading.Event()

    def prepare(source_id: str, data: bytes, content_type: str) -> PreparedArtwork:
        preparing.set()
        assert may_finish.wait(5)
        return PreparedArtwork(ArtworkReference(source_id="smtc"), staged)

    service.prepare_artwork.side_effect = prepare
    provider.may_answer.set()
    resolver.on_track_changed(_track("A"))
    assert await asyncio.to_thread(preparing.wait, 5)

    provider.may_answer.clear()
    resolver.on_track_changed(_track("B"))
    may_finish.set()
    async with asyncio.timeout(5):
        while private_file.exists():
            await asyncio.sleep(0.01)

    service.publish_artwork.assert_not_called()
    resolver.cancel_pending()


def test_a_track_change_on_another_thread_is_refused(
    service: MagicMock, provider: SlowProvider
) -> None:
    with loop_running_in_another_thread() as running:
        resolver = AlbumArtResolver([provider], service, running.loop, AssetWork())
        with pytest.raises(RuntimeError, match="event loop thread"):
            resolver.on_track_changed(_track("A"))
