"""A song that has no cover doesn't keep the one of the song before."""

import asyncio
import threading
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from ledfx.nowplaying.album_art.base import SearchFailed
from ledfx.nowplaying.album_art.musicbrainz import MusicBrainzArtProvider
from ledfx.nowplaying.models import TrackMetadata
from ledfx.nowplaying.providers.soloist import (
    AuthState,
    PlaybackState,
    SoloistProvider,
)
from ledfx.nowplaying.service import NowPlayingService, PreparedArtwork
from tests.test_utilities.covers import show_cover
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_soloist import CHOSEN, SONG, entity, playback_state
from tests.test_utilities.fake_soloist import position as at
from tests.test_utilities.fake_web import png_bytes


@pytest.fixture
async def core(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[MagicMock]:
    """Only the songs called "My Song" have a cover."""

    async def search(
        self: MusicBrainzArtProvider, track: TrackMetadata
    ) -> bytes | None:
        return png_bytes(4, 4) if track.title == "My Song" else None

    monkeypatch.setattr(MusicBrainzArtProvider, "resolve", search)
    core = fake_ledfx({"now_playing_enabled": True})
    core.loop = asyncio.get_running_loop()
    core.config_dir = str(tmp_path)
    core.now_playing = NowPlayingService(core)
    yield core
    core.now_playing.cancel_album_art_lookup()


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.005)


def has_cover(core: MagicMock) -> bool:
    return core.now_playing.get_current().artwork is not None


async def test_a_song_whose_cover_is_not_found_shows_none(core: MagicMock) -> None:
    for title, found in (("My Song", True), ("Rare", False), ("My Song", True)):
        track = TrackMetadata(source_id="mpris", title=title, artist="Artist")
        core.now_playing.set_metadata("mpris", track)
        await until(lambda found=found: has_cover(core) == found)
    assert core.now_playing.get_current().current_gradient is not None


async def test_a_podcast_does_not_keep_the_cover_of_a_song(core: MagicMock) -> None:
    soloist = SoloistProvider(core, send=AsyncMock())
    song = PlaybackState.model_validate(playback_state(SONG, at(0)))
    podcast = entity("spotify:episode:1", "Episode 1")

    soloist.hear(AuthState.model_validate(CHOSEN))
    soloist.hear(song)
    await until(lambda: has_cover(core))
    soloist.hear(PlaybackState.model_validate(playback_state(podcast, at(0))))
    assert not has_cover(core)

    soloist.hear(song)
    await until(lambda: has_cover(core))


async def test_a_podcast_does_not_get_the_cover_that_a_song_waits_for(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its search is over when the podcast starts, however late it finds one."""
    may_answer = asyncio.Event()
    is_over = asyncio.Event()

    async def slow_search(self: MusicBrainzArtProvider, track: TrackMetadata) -> bytes:
        try:
            await may_answer.wait()
        finally:
            is_over.set()
        return png_bytes(4, 4)

    monkeypatch.setattr(MusicBrainzArtProvider, "resolve", slow_search)
    soloist = SoloistProvider(core, send=AsyncMock())
    podcast = entity("spotify:episode:1", "Episode 1")
    soloist.hear(PlaybackState.model_validate(playback_state(SONG, at(0))))
    await asyncio.sleep(0)  # the search starts
    soloist.hear(PlaybackState.model_validate(playback_state(podcast, at(0))))

    async with asyncio.timeout(5):
        await is_over.wait()
    assert not may_answer.is_set()
    assert not has_cover(core)


async def test_the_next_track_ends_the_search_for_a_players_cover(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows can take its time to give the cover of the next one."""
    has_begun, is_over = asyncio.Event(), asyncio.Event()

    async def slow_search(self: MusicBrainzArtProvider, track: TrackMetadata) -> None:
        has_begun.set()
        try:
            await asyncio.Event().wait()
        finally:
            is_over.set()

    monkeypatch.setattr(MusicBrainzArtProvider, "resolve", slow_search)
    core.now_playing.set_metadata("smtc", TrackMetadata("smtc", title="First"))
    core.now_playing.request_album_art_lookup("smtc")  # Windows had none
    async with asyncio.timeout(5):
        await has_begun.wait()

    core.now_playing.set_metadata("smtc", TrackMetadata("smtc", title="Second"))
    async with asyncio.timeout(1):
        await is_over.wait()


def is_refused(core: MagicMock, monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """MusicBrainz gives no answer from now on."""
    search = AsyncMock(side_effect=SearchFailed("It is too busy"))
    monkeypatch.setattr(MusicBrainzArtProvider, "resolve", search)
    return search


async def tell(
    core: MagicMock, source: str, position: float, playing: bool = True
) -> None:
    """The player tells of its song, and a search that this starts ends."""
    track = TrackMetadata(source, title="Song", position=position, playing=playing)
    is_new = core.now_playing.set_metadata(source, track)
    if is_new and source == "smtc":  # Windows has no cover for it
        core.now_playing.request_album_art_lookup(source)
    resolver = core.now_playing._art_resolver
    await until(lambda: resolver._resolve_task is None)


@pytest.mark.parametrize("source", ["mpris", "spotify", "smtc"])
async def test_a_refused_search_is_made_again_at_a_pause_or_a_seek(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    search = is_refused(core, monkeypatch)
    await tell(core, source, 10)
    assert search.await_count == 1
    for tick in (10.1, 10.2, 10.3):
        await tell(core, source, tick)
    assert search.await_count == 1

    await tell(core, source, 10.3, playing=False)
    assert search.await_count == 2
    await tell(core, source, 10.3)
    assert search.await_count == 3
    search.side_effect = None
    search.return_value = None  # an answer: there is no cover
    await tell(core, source, 90)
    assert search.await_count == 4
    await tell(core, source, 10)
    assert search.await_count == 4


async def test_a_seek_does_not_start_a_second_search_beside_the_first(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    search = is_refused(core, monkeypatch)
    await tell(core, "mpris", 10)
    has_begun = asyncio.Event()

    async def slow_search(_track: TrackMetadata) -> None:
        has_begun.set()
        await asyncio.Event().wait()

    search.side_effect = slow_search
    resolver = core.now_playing._art_resolver
    running: asyncio.Task[None] | None = None
    for position in (50, 90, 130):
        track = TrackMetadata("mpris", title="Song", position=position, playing=True)
        core.now_playing.set_metadata("mpris", track)
        async with asyncio.timeout(5):
            await has_begun.wait()
        running = running or resolver._resolve_task
        assert running is not None and not running.done()
        assert resolver._resolve_task is running
    assert search.await_count == 2


async def test_a_refused_search_is_not_made_again_with_the_switch_off(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    search = is_refused(core, monkeypatch)
    await tell(core, "spotify", 10)
    core.settings.update({"now_playing_enabled": False})
    await tell(core, "spotify", 10, playing=False)
    assert search.await_count == 1


async def test_a_refused_search_is_not_made_again_for_a_server_with_its_own_covers(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    search = is_refused(core, monkeypatch)
    await tell(core, "mpris", 10)
    for position in (10, 90):
        await tell(core, "sendspin", position)
    assert search.await_count == 1


async def test_a_refused_search_is_not_made_again_once_there_is_a_cover(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    search = is_refused(core, monkeypatch)
    await tell(core, "smtc", 10)
    assert show_cover(core.now_playing, "smtc", png_bytes(4, 4), "image/png")
    await tell(core, "smtc", 90)
    assert search.await_count == 1


async def test_a_song_gets_its_cover_back_after_a_server_has_played(
    core: MagicMock,
) -> None:
    def cover_of() -> str | None:
        artwork = core.now_playing.get_current().artwork
        return None if artwork is None else artwork.source_id

    song = TrackMetadata(source_id="spotify", title="My Song", artist="Artist")
    core.now_playing.set_metadata("spotify", song)
    await until(lambda: cover_of() == "spotify")

    other = TrackMetadata(source_id="sendspin", title="From the server")
    core.now_playing.set_metadata("sendspin", other)
    assert show_cover(core.now_playing, "sendspin", png_bytes(8, 8), "image/png")
    core.now_playing.set_metadata("sendspin", TrackMetadata(source_id="sendspin"))
    core.now_playing.clear_artwork("sendspin")
    await until(lambda: cover_of() == "spotify")


async def test_back_to_the_last_song_ends_the_search_for_the_next_ones_cover(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str | None] = []

    async def search(self: MusicBrainzArtProvider, track: TrackMetadata) -> bytes:
        asked.append(track.title)
        await asyncio.sleep(0.02)
        return png_bytes(4 if track.title == "My Song" else 8, 4)

    def width() -> int | None:
        artwork = core.now_playing.get_current().artwork
        return None if artwork is None else artwork.width

    def play(title: str) -> None:
        track = TrackMetadata("mpris", title=title, artist="Artist")
        core.now_playing.set_metadata("mpris", track)

    monkeypatch.setattr(MusicBrainzArtProvider, "resolve", search)
    play("My Song")
    await until(lambda: width() == 4)
    play("Next")
    await until(lambda: asked == ["My Song", "Next"])
    play("My Song")
    await asyncio.sleep(0.2)
    assert width() == 4
    assert asked == ["My Song", "Next"]

    play("Next")
    await until(lambda: width() == 8)


@pytest.mark.parametrize("source", ["mpris", "spotify"])
@pytest.mark.parametrize("is_written", [False, True])
async def test_the_switch_leaves_no_file_of_a_cover_that_is_being_written(
    core: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    source: str,
    is_written: bool,
) -> None:
    service: NowPlayingService = core.now_playing
    prepare = service.prepare_artwork
    is_held, may_go_on, is_done = (threading.Event() for _ in range(3))

    def hold() -> None:
        is_held.set()
        assert may_go_on.wait(10)

    def held_prepare(source_id: str, data: bytes, kind: str) -> PreparedArtwork | None:
        if not is_written:
            hold()
        cover = prepare(source_id, data, kind)
        if is_written:
            hold()
        is_done.set()
        return cover

    def files() -> list[Path]:
        return [path for path in tmp_path.rglob("*") if path.is_file()]

    monkeypatch.setattr(service, "prepare_artwork", held_prepare)
    track = TrackMetadata(source, title="My Song", artist="Artist")
    service.set_metadata(source, track)
    await until(is_held.is_set)
    assert len(files()) == is_written

    core.config.now_playing_enabled = False
    service.purge()
    may_go_on.set()
    await until(is_done.is_set)
    await until(lambda: not files())
    await asyncio.sleep(0.05)  # nor does a file come later
    assert files() == []
    assert not has_cover(core)
