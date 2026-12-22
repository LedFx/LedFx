"""subscribe_spectrum over the websocket, from the melbanks on."""

import struct
from collections.abc import AsyncIterator
from types import SimpleNamespace

import numpy as np
import pytest
from aiohttp import WSMsgType

from ledfx.api.v2.live.spectrum import live
from ledfx.configuration.models import AudioConfig, LedFxConfig
from ledfx.effects.melbank import Melbanks
from ledfx.spectrum import Spectrum
from tests.api_v2.live_client import LiveClient, LiveServer, serve_live
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.websocket_server import make_core

HEADER = struct.Struct("<BBHHHI")


@pytest.fixture
async def server() -> AsyncIterator[LiveServer]:
    core = make_core()
    core.config = LedFxConfig()
    core.spectrum = Spectrum(core)
    async with serve_live(core, [live]) as served:
        yield served


def melbanks_of(server: LiveServer, *, listening: bool = True) -> Melbanks:
    """Melbanks that give their spectrum to this server's clients."""
    ledfx = fake_ledfx()
    ledfx.spectrum = server.connections[0]._ledfx.spectrum
    audio = SimpleNamespace(_config=AudioConfig(), _audio_stream_active=listening)
    return Melbanks(ledfx, audio, ledfx.config.melbanks.model_dump())


async def receive_levels(client: LiveClient, id: int) -> list[float]:
    message = await client.socket.receive(timeout=5)
    assert message.type is WSMsgType.BINARY, message
    kind, _, rows, columns, _, of_id = HEADER.unpack_from(message.data)
    assert (kind, rows, of_id) == (2, 1, id)
    levels = np.frombuffer(message.data, "<f4", offset=HEADER.size)
    assert len(levels) == columns
    return levels.tolist()


async def test_the_bands_are_said_once_and_then_only_how_loud_they_are(
    server: LiveServer,
) -> None:
    client = await server.connect()
    answer = await client.ask("subscribe_spectrum", 7, fps=60)
    melbanks = melbanks_of(server)
    highest = melbanks.melbank_processors[-1].melbank_frequencies.tolist()

    melbanks.melbanks_filtered[-1][:3] = [0.25, 0.5, 1.5]
    melbanks.send_spectrum()
    bands = await client.receive()
    levels = await receive_levels(client, 7)

    assert answer == {"type": "ok", "id": 7, "fps": 60}
    assert bands == {"type": "spectrum_bands", "id": 7, "frequencies_hz": highest}
    assert highest == sorted(highest)
    assert levels[:4] == [0.25, 0.5, 1.5, 0]
    assert len(levels) == len(highest)

    server.connections[0]._ledfx.spectrum._watchers[0].due_at = 0
    melbanks.send_spectrum()
    assert await receive_levels(client, 7) == levels
    await client.expect_nothing_more()


async def test_the_bytes_of_kind_2_never_change(server: LiveServer) -> None:
    """If this fails, don't change what it expects: clients read these bytes.
    Another layout needs a kind of its own."""
    client = await server.connect()
    await client.ask("subscribe_spectrum", 0x01020304)
    [watcher] = server.connections[0]._ledfx.spectrum._watchers
    watcher.on_spectrum(np.array([0.0, 0.5, 1.5]), np.array([40, 400, 4000]))
    assert (await client.receive())["type"] == "spectrum_bands"

    message = await client.socket.receive(timeout=5)

    assert message.data == bytes(
        [
            *(2, 0),  # the kind, and a reserved byte
            *(1, 0),  # rows
            *(3, 0),  # columns
            *(0, 0),  # reserved
            *(4, 3, 2, 1),  # the id
            *(0, 0, 0, 0),  # 0.0 as a 32-bit float
            *(0, 0, 0, 0x3F),  # 0.5
            *(0, 0, 0xC0, 0x3F),  # 1.5
        ]
    )


async def test_other_bands_are_said_before_their_first_frame(
    server: LiveServer,
) -> None:
    client = await server.connect()
    await client.ask("subscribe_spectrum", 7, fps=120)
    for _ in range(2):  # the second as after a change of the settings
        server.connections[0]._ledfx.spectrum._watchers[0].due_at = 0
        melbanks_of(server).send_spectrum()
        assert (await client.receive())["type"] == "spectrum_bands"
        await receive_levels(client, 7)


async def test_nothing_comes_while_ledfx_does_not_listen(server: LiveServer) -> None:
    client = await server.connect()
    await client.ask("subscribe_spectrum", 7)
    melbanks_of(server, listening=False).send_spectrum()
    await client.expect_nothing_more()


async def test_the_ok_says_no_more_than_ledfx_reads_the_sound(
    server: LiveServer,
) -> None:
    client = await server.connect()
    assert (await client.ask("subscribe_spectrum", 7, fps=120))["fps"] == 60
    assert (await client.ask("subscribe_spectrum", 7, fps=20))["fps"] == 20


async def test_nothing_is_computed_once_nobody_watches(
    server: LiveServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = await server.connect()
    await client.ask("subscribe_spectrum", 7)
    melbanks = melbanks_of(server)
    wanted: list[int] = []
    monkeypatch.setattr(melbanks, "want", wanted.append)
    melbanks.send_spectrum()
    assert wanted == [len(melbanks.melbank_processors) - 1]

    await client.socket.close()
    await server.served.finished.wait()
    melbanks.send_spectrum()
    assert len(wanted) == 1
