"""LedFx notices when PipeWire restarts, and opens its audio input again (#1712).

The PipeWire here is a socket of the test's own that says nothing.
"""

import asyncio
import logging
import os
import socket
import sys
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from ledfx import pipewire_watch
from ledfx.audio_service import AudioService
from ledfx.effects.audio import AudioInputSource
from ledfx.pipewire_watch import PipeWireWatch, pipewire_socket
from tests.test_utilities.audio_core import MICROPHONE, a_core
from tests.test_utilities.audio_input_guard import NO_PIPEWIRE, ConnectsToPipeWire
from tests.test_utilities.fake_portaudio import (
    FakePortAudio,
    listen,
    open_devices,
    portaudio,
)
from tests.test_utilities.refusals import Refusals

__all__ = ["portaudio"]  # a fixture

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="PipeWire is Linux's")


class StandInPipeWire:
    """Accepts connections. A stopping one ends them at once."""

    def __init__(self, path: Path) -> None:
        self.path = str(path)
        self.stopping = False
        self.clients: list[asyncio.StreamWriter] = []
        self.accepted = 0
        self.left = 0  # how many clients ended their connection
        self._server: asyncio.Server | None = None

    async def start(self) -> None:
        self._server = await asyncio.start_unix_server(self._accept, self.path)

    async def _accept(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.accepted += 1
        if self.stopping:
            writer.close()
        else:
            self.clients.append(writer)
            await reader.read()
            self.left += 1

    def drop_clients(self) -> None:
        while self.clients:
            self.clients.pop().close()

    async def stop(self) -> None:
        assert self._server is not None
        self._server.close()
        self.drop_clients()
        if os.path.exists(self.path):
            os.unlink(self.path)


async def until(condition: Callable[[], object]) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.005)


@pytest.fixture(autouse=True)
def short_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pipewire_watch, "RETRY_SECONDS", 0.01)
    monkeypatch.setattr(pipewire_watch, "SETTLE_SECONDS", 0.05)


@pytest.fixture
async def pipewire(tmp_path: Path) -> AsyncIterator[StandInPipeWire]:
    stand_in = StandInPipeWire(tmp_path / "sound-server")
    await stand_in.start()
    yield stand_in
    await stand_in.stop()


class Restarts:
    """Counts the restarts that a watch tells of."""

    def __init__(self) -> None:
        self.count = 0

    def tell(self) -> None:
        self.count += 1

    async def reach(self, count: int) -> None:
        await until(lambda: self.count == count)


@pytest.fixture
async def restarts(pipewire: StandInPipeWire) -> AsyncIterator[Restarts]:
    """A watch on the stand-in, connected."""
    heard = Restarts()
    watch = PipeWireWatch(pipewire.path, heard.tell)
    watch.start()
    await until(lambda: pipewire.clients)
    await asyncio.sleep(0.1)  # the connection has settled
    yield heard
    await watch.stop()


async def test_each_restart_is_told_once(
    pipewire: StandInPipeWire, restarts: Restarts
) -> None:
    assert restarts.count == 0
    for expected in (1, 2, 3):
        await pipewire.stop()
        await pipewire.start()
        await restarts.reach(expected)
        await asyncio.sleep(0.1)
        assert restarts.count == expected


async def test_the_watch_knows_whether_pipewire_is_away(
    pipewire: StandInPipeWire,
) -> None:
    told_while_away: list[bool] = []
    watch = PipeWireWatch(pipewire.path, lambda: told_while_away.append(watch.is_away))
    watch.start()
    await until(lambda: pipewire.clients)
    assert not watch.is_away
    for tells in (1, 2):
        await pipewire.stop()
        await until(lambda: watch.is_away)
        await pipewire.start()
        await until(lambda: not watch.is_away)
        assert len(told_while_away) == tells
    # Whoever is told has the input to itself.
    assert told_while_away == [True, True]
    await pipewire.stop()
    await until(lambda: watch.is_away)
    await watch.stop()
    assert not watch.is_away


async def test_the_service_says_whether_pipewire_is_away(
    pipewire: StandInPipeWire, monkeypatch: pytest.MonkeyPatch
) -> None:
    audio: AudioService = a_core(always_on=False, audio=MICROPHONE).audio_service
    assert not audio.pipewire_is_away()
    monkeypatch.setenv("PIPEWIRE_REMOTE", pipewire.path)
    audio.watch_pipewire()
    await until(lambda: pipewire.clients)
    assert not audio.pipewire_is_away()
    await pipewire.stop()
    await until(audio.pipewire_is_away)
    await audio.close()


async def test_the_log_says_that_pipewire_stopped(
    pipewire: StandInPipeWire, restarts: Restarts, caplog: pytest.LogCaptureFixture
) -> None:
    await pipewire.stop()
    await pipewire.start()
    await restarts.reach(1)
    [told] = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert told.getMessage().startswith("PipeWire stopped.")


async def test_a_pipewire_that_is_stopping_is_not_back_yet(
    pipewire: StandInPipeWire, restarts: Restarts
) -> None:
    pipewire.stopping = True
    pipewire.drop_clients()
    await until(lambda: pipewire.accepted > 3)
    assert restarts.count == 0

    pipewire.stopping = False
    await restarts.reach(1)


async def test_a_pipewire_that_stays_away_is_told_too(
    pipewire: StandInPipeWire, restarts: Restarts, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stream has to be closed before PortAudio uses up the memory."""
    monkeypatch.setattr(pipewire_watch, "LONGEST_WAIT_SECONDS", 0.1)
    await pipewire.stop()
    await restarts.reach(1)
    await asyncio.sleep(0.2)
    assert restarts.count == 1  # once, however long it stays away

    await pipewire.start()
    await restarts.reach(2)


async def test_what_pipewire_sends_is_dropped(
    pipewire: StandInPipeWire, restarts: Restarts
) -> None:
    [client] = pipewire.clients
    async with asyncio.timeout(5):
        for _ in range(64):
            client.write(bytes(1_000_000))
            await client.drain()  # waits for ever if LedFx doesn't read
    assert restarts.count == 0


async def test_without_pipewire_nothing_is_watched(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    heard = Restarts()
    watch = PipeWireWatch(str(tmp_path / "none"), heard.tell)
    watch.start()
    await asyncio.sleep(0.05)
    await watch.stop()
    assert heard.count == 0
    assert caplog.records == []


async def test_a_restart_just_after_ledfx_starts_is_told_too(
    pipewire: StandInPipeWire, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stream can be open already, before the first connection settled."""
    monkeypatch.setattr(pipewire_watch, "SETTLE_SECONDS", 0.5)
    heard = Restarts()
    watch = PipeWireWatch(pipewire.path, heard.tell)
    watch.start()
    await until(lambda: pipewire.clients)
    await pipewire.stop()
    await pipewire.start()
    await heard.reach(1)
    await watch.stop()


async def test_a_pipewire_that_stopped_before_the_first_try_is_told_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LedFx had opened its stream just before."""
    monkeypatch.setattr(pipewire_watch, "LONGEST_WAIT_SECONDS", 0.1)
    path = tmp_path / "sound-server"
    with socket.socket(socket.AF_UNIX) as listening:
        listening.bind(str(path))  # and stays there, but refuses from now on
    heard = Restarts()
    watch = PipeWireWatch(str(path), heard.tell)
    watch.start()
    await heard.reach(1)

    pipewire = StandInPipeWire(path)
    await pipewire.start()
    await heard.reach(2)
    await watch.stop()
    await pipewire.stop()


async def test_a_watch_goes_on_after_what_it_calls_fails(
    pipewire: StandInPipeWire, caplog: pytest.LogCaptureFixture
) -> None:
    calls = Restarts()

    def fail() -> None:
        calls.tell()
        raise RuntimeError("no refresh")

    watch = PipeWireWatch(pipewire.path, fail)
    watch.start()
    await until(lambda: pipewire.clients)
    for expected in (1, 2):
        await pipewire.stop()
        await pipewire.start()
        await calls.reach(expected)
    await watch.stop()
    assert "no refresh" in caplog.text


async def test_the_tries_to_connect_have_a_pause_between_them(
    pipewire: StandInPipeWire, restarts: Restarts, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pipewire_watch, "RETRY_SECONDS", 0.2)
    pipewire.stopping = True
    before = pipewire.accepted
    pipewire.drop_clients()
    await asyncio.sleep(0.5)
    assert 1 <= pipewire.accepted - before <= 3
    assert restarts.count == 0


@pytest.mark.parametrize("away", [False, True])
async def test_a_stopped_watch_does_not_connect_again(
    pipewire: StandInPipeWire, away: bool
) -> None:
    watch = PipeWireWatch(pipewire.path, Restarts().tell)
    watch.start()
    await until(lambda: pipewire.clients)
    if away:
        await pipewire.stop()
        await asyncio.sleep(0.05)  # it tries to connect
    await watch.stop()
    if not away:
        await pipewire.stop()
    await pipewire.start()
    await asyncio.sleep(0.2)
    assert pipewire.accepted == 1


async def test_a_stopped_watch_leaves_pipewire(pipewire: StandInPipeWire) -> None:
    heard = Restarts()
    watch = PipeWireWatch(pipewire.path, heard.tell)
    watch.start()
    await until(lambda: pipewire.clients)
    await watch.stop()
    await until(lambda: pipewire.left == 1)
    await pipewire.stop()
    await asyncio.sleep(0.1)
    assert heard.count == 0


def test_the_socket_is_where_pipewires_clients_look(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PIPEWIRE_RUNTIME_DIR")
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1000")
    assert pipewire_socket() == "/run/user/1000/pipewire-0"
    monkeypatch.setenv("PIPEWIRE_RUNTIME_DIR", "/run/pipewire")
    assert pipewire_socket() == "/run/pipewire/pipewire-0"
    monkeypatch.setenv("PIPEWIRE_REMOTE", "studio")
    assert pipewire_socket() == "/run/pipewire/studio"
    monkeypatch.setenv("PIPEWIRE_REMOTE", "/srv/studio")
    assert pipewire_socket() == "/srv/studio"


async def test_the_input_is_opened_again_after_a_restart(
    pipewire: StandInPipeWire,
    portaudio: FakePortAudio,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PIPEWIRE_REMOTE", pipewire.path)
    core = a_core(always_on=False, audio=MICROPHONE)
    audio: AudioService = core.audio_service
    listen(core)
    [dead] = portaudio.streams
    audio.watch_pipewire()
    try:
        await until(lambda: pipewire.clients)
        await asyncio.sleep(0.1)
        await pipewire.stop()
        await pipewire.start()
        await until(lambda: len(portaudio.streams) == 2)
        await until(AudioInputSource.stream_active)
        assert not dead.is_open
        assert open_devices(portaudio) == ["mic"]
    finally:
        await audio.close()
    await until(lambda: pipewire.left == 2)  # and it is left alone from now on


async def test_only_linux_is_watched(
    pipewire: StandInPipeWire, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PIPEWIRE_REMOTE", pipewire.path)
    monkeypatch.setattr("ledfx.audio_service.sys", SimpleNamespace(platform="darwin"))
    audio: AudioService = a_core(always_on=False, audio=MICROPHONE).audio_service
    audio.watch_pipewire()
    await asyncio.sleep(0.05)
    await audio.close()
    assert pipewire.accepted == 0


async def test_the_tests_do_not_reach_this_machines_pipewire(
    refusals: Refusals, tmp_path: Path
) -> None:
    assert pipewire_socket() == os.path.join(NO_PIPEWIRE, "pipewire-0")
    with refusals.expected("connecting to PipeWire"), pytest.raises(ConnectsToPipeWire):
        await asyncio.open_unix_connection(str(tmp_path / "pipewire-0"))
