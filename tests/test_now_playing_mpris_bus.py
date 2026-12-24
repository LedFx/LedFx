"""The Linux provider with players on a D-Bus of its own, never on the user's."""

import asyncio
import shutil
import subprocess
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

if sys.platform != "linux" or shutil.which("dbus-daemon") is None:
    pytest.skip("needs dbus-daemon", allow_module_level=True)

from dbus_fast import Variant
from dbus_fast.aio import MessageBus
from dbus_fast.annotations import DBusDict, DBusInt64, DBusStr
from dbus_fast.service import (
    PropertyAccess,
    ServiceInterface,
    dbus_property,
    dbus_signal,
)

from ledfx.nowplaying.models import TrackMetadata
from ledfx.nowplaying.providers.mpris import MPRISNowPlayingProvider
from ledfx.nowplaying.service import NowPlayingService
from tests.test_utilities.covers import show_cover
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_web import png_bytes

SECOND = 1_000_000  # MPRIS counts in microseconds


class PlayerWithoutPosition(ServiceInterface):
    def __init__(self, title: str = "Song", status: str = "Playing") -> None:
        super().__init__("org.mpris.MediaPlayer2.Player")
        self.status = status
        self.title = title

    @dbus_property(access=PropertyAccess.READ)
    def PlaybackStatus(self) -> DBusStr:
        return self.status

    @dbus_property(access=PropertyAccess.READ)
    def Metadata(self) -> DBusDict:
        return {
            "xesam:title": Variant("s", self.title),
            "mpris:length": Variant("x", 210 * SECOND),
        }

    def now(self, status: str) -> None:
        self.status = status
        self.emit_properties_changed({"PlaybackStatus": status})


class Player(PlayerWithoutPosition):
    def __init__(self) -> None:
        super().__init__()
        self.position = 45 * SECOND
        self.times_asked = 0

    @dbus_property(access=PropertyAccess.READ)
    def Position(self) -> DBusInt64:
        self.times_asked += 1
        return self.position

    @dbus_signal()
    def Seeked(self) -> DBusInt64:
        return self.position


@pytest.fixture
def own_bus(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    daemon = subprocess.Popen(
        ["dbus-daemon", "--session", "--nofork", "--print-address"],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert daemon.stdout is not None
        address = daemon.stdout.readline().strip()
        monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", address)
        yield
    finally:
        daemon.terminate()
        daemon.communicate()


class Told:
    """What the provider told LedFx, one track after the other."""

    def __init__(self) -> None:
        self.tracks: list[TrackMetadata] = []

    def set_metadata(self, _source_id: str, track: TrackMetadata) -> None:
        self.tracks.append(track)

    def clear(self, _source_id: str) -> None: ...

    async def next(self) -> TrackMetadata:
        async with asyncio.timeout(10):
            while not self.tracks:
                await asyncio.sleep(0.005)
        return self.tracks.pop(0)


Play = Callable[[ServiceInterface], Awaitable[Told]]


@pytest.fixture
async def play(own_bus: None) -> AsyncIterator[Play]:
    """Puts a player on the bus, and follows it."""
    bus = await MessageBus().connect()
    providers: list[MPRISNowPlayingProvider] = []

    async def start(player: ServiceInterface) -> Told:
        bus.export("/org/mpris/MediaPlayer2", player)
        await bus.request_name("org.mpris.MediaPlayer2.test")
        told = Told()
        provider = MPRISNowPlayingProvider(MagicMock(now_playing=told))
        providers.append(provider)
        provider.start()
        return told

    yield start
    for provider in providers:
        provider.stop()
    bus.disconnect()


async def test_the_position_comes_with_each_change(play: Play) -> None:
    player = Player()
    told = await play(player)
    track = await told.next()
    assert (track.title, track.position, track.duration) == ("Song", 45.0, 210.0)
    assert track.playing is True

    player.status, player.position = "Paused", 60 * SECOND
    player.emit_properties_changed({"PlaybackStatus": "Paused"})
    track = await told.next()
    assert (track.position, track.playing) == (60.0, False)

    player.position = 100 * SECOND
    player.Seeked()
    track = await told.next()
    assert (track.position, track.playing) == (100.0, False)

    player.title, player.status, player.position = "Next", "Playing", 0
    player.emit_properties_changed({"PlaybackStatus": "Playing"})
    track = await told.next()
    assert (track.title, track.position, track.playing) == ("Next", 0.0, True)


async def test_nobody_asks_as_the_song_goes_on(play: Play) -> None:
    player = Player()
    told = await play(player)
    await told.next()
    asked = player.times_asked

    player.position += SECOND
    await asyncio.sleep(0.3)

    assert player.times_asked == asked
    assert told.tracks == []


async def test_a_player_without_a_position_has_none(play: Play) -> None:
    told = await play(PlayerWithoutPosition())
    track = await told.next()
    assert (track.title, track.position, track.duration) == ("Song", None, 210.0)


class Players:
    """Several of them, and what LedFx shows of them."""

    def __init__(self, service: NowPlayingService) -> None:
        self._service = service
        self._open: dict[ServiceInterface, MessageBus] = {}

    async def open(self, name: str, player: ServiceInterface) -> None:
        bus = await MessageBus().connect()
        self._open[player] = bus
        bus.export("/org/mpris/MediaPlayer2", player)
        await bus.request_name(f"org.mpris.MediaPlayer2.{name}")

    def close(self, player: ServiceInterface) -> None:
        self._open.pop(player).disconnect()

    def close_all(self) -> None:
        for player in list(self._open):
            self.close(player)

    def shown(self) -> str | None:
        track = self._service.get_current().metadata
        return None if track is None else track.title

    async def until_shown(self, title: str | None) -> None:
        async with asyncio.timeout(10):
            while self.shown() != title:
                await asyncio.sleep(0.005)

    async def until_known(self, title: str) -> None:
        """LedFx knows of it, also while another one shows."""
        waiting = self._service._elsewhere
        async with asyncio.timeout(10):
            while title not in [each.track.title for each in waiting.values()]:
                await asyncio.sleep(0.005)


PAUSE_COUNTS_AFTER_S = "ledfx.nowplaying.service.PAUSE_COUNTS_AFTER_S"


@pytest.fixture
async def service(
    own_bus: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    finds_no_album_art: None,
) -> AsyncIterator[NowPlayingService]:
    monkeypatch.setattr(PAUSE_COUNTS_AFTER_S, 0.05)
    core: MagicMock = fake_ledfx()
    core.loop = asyncio.get_running_loop()
    core.config_dir = str(tmp_path)
    core.now_playing = service = NowPlayingService(core)
    yield service
    service.cancel_album_art_lookup()


@pytest.fixture
async def players(service: NowPlayingService) -> AsyncIterator[Players]:
    players = Players(service)
    yield players
    players.close_all()


@pytest.fixture
async def provider(
    service: NowPlayingService,
) -> AsyncIterator[MPRISNowPlayingProvider]:
    provider = MPRISNowPlayingProvider(service._ledfx)
    yield provider
    provider.stop()


async def test_a_paused_player_makes_room_for_one_that_plays(
    players: Players, provider: MPRISNowPlayingProvider
) -> None:
    video, app = PlayerWithoutPosition("Video"), PlayerWithoutPosition("App", "Paused")
    await players.open("video", video)
    await players.open("app", app)
    provider.start()
    await players.until_shown("Video")

    video.now("Paused")
    app.now("Playing")
    await players.until_shown("App")

    video.now("Playing")
    app.now("Paused")
    await players.until_shown("Video")


async def test_a_player_that_loads_its_next_track_keeps_its_place(
    players: Players, provider: MPRISNowPlayingProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(PAUSE_COUNTS_AFTER_S, 3600)
    app = PlayerWithoutPosition("App")
    await players.open("app", app)
    provider.start()
    await players.until_shown("App")
    await players.open("video", PlayerWithoutPosition("Video"))
    await players.until_known("Video")

    app.title = "Next"
    app.now("Paused")
    await players.until_shown("Next")
    await asyncio.sleep(0.1)
    assert players.shown() == "Next"


async def test_at_the_start_one_that_plays_shows_at_once(
    players: Players, provider: MPRISNowPlayingProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(PAUSE_COUNTS_AFTER_S, 3600)
    await players.open("a", PlayerWithoutPosition("Paused", "Paused"))
    await players.open("b", PlayerWithoutPosition("Plays"))
    names = ["org.mpris.MediaPlayer2.a", "org.mpris.MediaPlayer2.b"]
    monkeypatch.setattr(provider, "_list_mpris_players", AsyncMock(return_value=names))
    find_owner = provider._get_name_owner

    async def find_slowly(name: str) -> str | None:
        await asyncio.sleep(0.05)
        return await find_owner(name)

    monkeypatch.setattr(provider, "_get_name_owner", find_slowly)
    provider.start()
    await players.until_shown("Plays")


async def test_when_a_player_closes_another_one_shows(
    players: Players, provider: MPRISNowPlayingProvider
) -> None:
    provider.start()
    video, app = PlayerWithoutPosition("Video"), PlayerWithoutPosition("App", "Paused")
    await players.open("video", video)
    await players.until_shown("Video")
    await players.open("app", app)
    await players.until_known("App")

    players.close(video)
    await players.until_shown("App")
    players.close(app)
    await players.until_shown(None)


async def test_a_player_that_hangs_does_not_hold_up_the_others(
    players: Players, provider: MPRISNowPlayingProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.nowplaying.providers.mpris.PLAYER_ANSWERS_IN_S", 0.2)

    hangs = await MessageBus().connect()
    hangs.add_message_handler(lambda message: message.path == "/org/mpris/MediaPlayer2")
    await hangs.request_name("org.mpris.MediaPlayer2.hangs")
    await players.open("app", PlayerWithoutPosition("App"))
    provider.start()
    await players.until_shown("App")
    hangs.disconnect()


async def test_a_stopped_player_names_no_song(
    players: Players, provider: MPRISNowPlayingProvider
) -> None:
    """Some still name the last one."""
    provider.start()
    app = PlayerWithoutPosition("App")
    await players.open("app", app)
    await players.until_shown("App")
    app.now("Stopped")
    await players.until_shown(None)
    app.now("Playing")
    await players.until_shown("App")


async def test_a_player_without_a_title_hides_no_other(
    players: Players, provider: MPRISNowPlayingProvider
) -> None:
    provider.start()
    await players.open("video", PlayerWithoutPosition(""))
    await players.open("app", PlayerWithoutPosition("App", "Paused"))
    await players.until_shown("App")


async def test_playerctld_only_repeats_another_player(
    players: Players, provider: MPRISNowPlayingProvider, service: NowPlayingService
) -> None:
    await players.open("playerctld", PlayerWithoutPosition("App"))
    provider.start()
    await players.open("app", PlayerWithoutPosition("App"))
    await players.until_shown("App")
    await asyncio.sleep(0.1)
    assert len(provider._players) == 1


async def test_the_switch_forgets_all_players(
    players: Players, provider: MPRISNowPlayingProvider, service: NowPlayingService
) -> None:
    provider.start()
    await players.open("app", PlayerWithoutPosition("App"))
    await players.until_shown("App")
    await players.open("video", PlayerWithoutPosition("Video", "Paused"))
    await players.until_known("Video")

    provider.stop()
    service.purge()
    assert players.shown() is None
    assert (service._elsewhere, service._paused_since) == ({}, {})

    provider.start()
    await players.until_shown("App")


async def test_a_player_with_two_names_is_one(
    players: Players, provider: MPRISNowPlayingProvider, service: NowPlayingService
) -> None:
    player = PlayerWithoutPosition("Song")
    provider.start()
    await players.open("vlc", player)
    await players.until_shown("Song")
    await players._open[player].request_name("org.mpris.MediaPlayer2.vlc.instance7")
    await asyncio.sleep(0.1)
    assert service._elsewhere == {}

    # It gives up the name that it had first.
    await players._open[player].release_name("org.mpris.MediaPlayer2.vlc")
    player.title = "Next"
    player.now("Playing")
    await players.until_shown("Next")
    players.close(player)
    await players.until_shown(None)


async def test_clients_hear_of_one_source(
    players: Players, provider: MPRISNowPlayingProvider, service: NowPlayingService
) -> None:
    provider.start()
    player = PlayerWithoutPosition("Song")
    await players.open("app", player)
    await players.until_shown("Song")
    state = service.get_current()
    assert state.active_source_id is not None
    assert show_cover(service, state.active_source_id, png_bytes(4, 4), "image/png")
    told = state.to_dict()
    assert (told["active_source_id"], told["artwork"]["source_id"]) == (
        "mpris",
        "mpris",
    )
    players.close(player)
    await players.until_shown(None)

    fired = service._ledfx.events.fire_event.call_args_list
    sources = {getattr(call.args[0], "source_id", "mpris") for call in fired}
    assert sources == {"mpris"}
