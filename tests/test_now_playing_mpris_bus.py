"""The Linux provider with a player on a D-Bus of its own, never on the user's."""

import asyncio
import shutil
import subprocess
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from unittest.mock import MagicMock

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

SECOND = 1_000_000  # MPRIS counts in microseconds


class PlayerWithoutPosition(ServiceInterface):
    def __init__(self) -> None:
        super().__init__("org.mpris.MediaPlayer2.Player")
        self.status = "Playing"
        self.title = "Song"

    @dbus_property(access=PropertyAccess.READ)
    def PlaybackStatus(self) -> DBusStr:
        return self.status

    @dbus_property(access=PropertyAccess.READ)
    def Metadata(self) -> DBusDict:
        return {
            "xesam:title": Variant("s", self.title),
            "mpris:length": Variant("x", 210 * SECOND),
        }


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
