"""open_sound_stream over the websocket: a browser is a sound input."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from ledfx.api import web_audio, websocket
from ledfx.api.v2.core import allowance
from ledfx.api.v2.live import close
from ledfx.api.v2.live.sound import SOUND_BLOCK, _SentSound, live
from ledfx.api.v2.models.live import BinaryHeader
from ledfx.api.web_audio import WEB_AUDIO_CLIENTS, WebAudioStream
from ledfx.events import AudioDeviceListChangedEvent, Event
from tests.api_v2.live_client import Json, LiveClient, LiveServer, serve_live
from tests.api_v2.test_live_clients import problem
from tests.test_utilities.websocket_server import make_core

ROUTERS = [live, close.live]
RATE = 48000
BLOCK = RATE // 60


class Clock:
    """The time that the limits go by, which only the test moves."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(allowance, "time", clock)
    return clock


@pytest.fixture(autouse=True)
def nobody_else() -> Iterator[None]:
    """No other test's inputs. LedFx keeps its own in the list while it stops."""
    with (
        patch.dict(WEB_AUDIO_CLIENTS, clear=True),
        patch.dict(web_audio._SOURCES, clear=True),
    ):
        yield


@pytest.fixture
def heard(monkeypatch: pytest.MonkeyPatch) -> list[np.ndarray]:
    """The blocks that LedFx analyses while it listens to "Tablet"."""
    blocks: list[np.ndarray] = []
    stream = WebAudioStream("Tablet", lambda block, *_: blocks.append(block), 60)
    stream.start()
    monkeypatch.setattr(websocket, "ACTIVE_AUDIO_STREAM", stream)
    return blocks


@pytest.fixture
async def server() -> AsyncIterator[LiveServer]:
    core = make_core()
    core.audio_service = MagicMock()
    async with serve_live(core, ROUTERS) as served:
        yield served


async def open_stream(
    client: LiveClient, id: int = 5, name: str = "Tablet", rate: int = RATE
) -> Json:
    return await client.ask("open_sound_stream", id, name=name, sample_rate=rate)


def block(value: int, samples: int = BLOCK, id: int = 5) -> bytes:
    data = np.full(samples, value, "<i2").tobytes()
    return SOUND_BLOCK.pack(id, 1, samples, data)


async def send(client: LiveClient, *blocks: bytes) -> None:
    for each in blocks:
        await client.socket.send_bytes(each)


async def settled(server: LiveServer, client: LiveClient) -> None:
    """Wait until LedFx has analysed all that client sent. It had no more to say."""
    await client.expect_nothing_more()
    for connection in server.connections:
        for taker in connection._takers.values():
            sound = getattr(taker.take, "__self__", None)
            assert isinstance(sound, _SentSound)
            while sound._waiting:
                await asyncio.sleep(0)


def values(heard: list[np.ndarray]) -> list[float]:
    """The first sample of each block."""
    return [float(block[0]) for block in heard]


async def test_the_sound_of_a_client_is_heard(
    server: LiveServer, heard: list[np.ndarray]
) -> None:
    client = await server.connect()
    assert (await open_stream(client))["type"] == "ok"
    assert WEB_AUDIO_CLIENTS == {"Tablet": RATE}

    await send(client, block(32767), block(-32768), block(0))
    await settled(server, client)

    assert [len(each) for each in heard] == [BLOCK] * 3
    assert values(heard) == [1.0, -1.0, 0.0]


async def test_a_block_of_another_size_is_cut_to_ledfx_s(
    server: LiveServer, heard: list[np.ndarray]
) -> None:
    client = await server.connect()
    await open_stream(client)
    await send(client, *[block(1, samples=1024)] * 3)
    await settled(server, client)
    assert [len(each) for each in heard] == [BLOCK] * (3 * 1024 // BLOCK)


async def test_an_input_that_is_not_the_chosen_one_is_not_heard(
    server: LiveServer, heard: list[np.ndarray]
) -> None:
    client = await server.connect()
    await open_stream(client, name="Phone")
    await send(client, block(1))
    await settled(server, client)
    assert heard == []


async def test_the_input_goes_with_its_id_or_its_connection(
    server: LiveServer,
) -> None:
    client = await server.connect()
    core = server.connections[0]._ledfx
    notices: list[AudioDeviceListChangedEvent] = []
    core.events.add_listener(notices.append, Event.AUDIO_DEVICE_LIST_CHANGED)
    await open_stream(client, 5, "Tablet")
    await open_stream(client, 6, "Phone")
    assert list(WEB_AUDIO_CLIENTS) == ["Tablet", "Phone"]
    assert len(notices) == 2

    assert (await client.ask("close", 5))["type"] == "ok"
    assert list(WEB_AUDIO_CLIENTS) == ["Phone"]
    assert len(notices) == 3

    transport = server.served.transport
    assert transport is not None
    transport.abort()  # it vanishes, with no close
    await asyncio.wait_for(server.served.finished.wait(), timeout=5)
    assert WEB_AUDIO_CLIENTS == {}


async def test_a_chosen_input_that_is_back_is_listened_to_again(
    server: LiveServer,
) -> None:
    client = await server.connect()
    take_up = server.connections[0]._ledfx.audio_service.take_up_web_audio
    assert isinstance(take_up, MagicMock)
    await open_stream(client)
    take_up.assert_called_once_with("Tablet")
    await open_stream(client, rate=44100)  # the same id: it is the same input
    take_up.assert_called_once_with("Tablet")
    assert WEB_AUDIO_CLIENTS == {"Tablet": 44100}
    await client.ask("close", 5)
    await open_stream(client)
    assert take_up.call_count == 2


async def test_of_two_streams_with_one_name_the_latest_is_heard(
    server: LiveServer, heard: list[np.ndarray]
) -> None:
    first, second = await server.connect(), await server.connect()
    await open_stream(first, rate=44100)
    await open_stream(second)
    assert WEB_AUDIO_CLIENTS == {"Tablet": RATE}

    await send(first, block(32767, samples=735))
    await settled(server, first)
    await send(second, block(-32768))
    await settled(server, second)
    assert values(heard) == [-1.0]

    await second.ask("close", 5)
    assert WEB_AUDIO_CLIENTS == {"Tablet": 44100}
    await send(first, block(32767, samples=735))
    await settled(server, first)
    assert values(heard) == [-1.0, 1.0]
    assert len(heard[-1]) == 735


async def test_sound_that_comes_too_fast_is_left_out(
    server: LiveServer, heard: list[np.ndarray], clock: Clock
) -> None:
    client = await server.connect()
    await open_stream(client)
    # A quarter of a second at once: 15 blocks. Then one error for all the rest.
    await send(client, *[block(1)] * 40)
    answer = await client.receive()
    assert (answer["id"], problem(answer)) == (5, (429, "sound_too_fast"))
    await settled(server, client)
    assert len(heard) == 15

    for _ in range(60):  # a second, in time
        clock.now += 1 / 60
        await send(client, block(1))
        await settled(server, client)
    assert len(heard) == 75


async def test_the_rest_of_ledfx_has_its_turn_between_two_pieces(
    server: LiveServer, heard: list[np.ndarray]
) -> None:
    client = await server.connect()
    await open_stream(client)
    heard_at_each_turn: list[int] = []

    async def other_work() -> None:
        while len(heard) < 6:
            await asyncio.sleep(0)
            heard_at_each_turn.append(len(heard))

    work = asyncio.create_task(other_work())
    await send(client, block(1, samples=RATE // 10))
    await asyncio.wait_for(work, timeout=5)
    steps = np.diff([0, *heard_at_each_turn])
    assert steps.max() == 1


async def test_sound_that_waits_ends_with_its_stream(
    server: LiveServer, heard: list[np.ndarray]
) -> None:
    client = await server.connect()
    await open_stream(client)
    sound = _SentSound("Tablet", RATE, asyncio.get_running_loop())
    web_audio.list_web_audio(sound, server.connections[0]._ledfx, "Tablet", RATE)
    header = BinaryHeader(kind=3, rows=1, columns=RATE // 10, id=5)
    sound.take(header, block(1, samples=RATE // 10))
    web_audio.forget_source(sound, server.connections[0]._ledfx)
    await settled(server, client)
    assert heard == []
    assert not sound._waiting


async def test_what_is_too_large_or_too_fast_is_not_even_converted(
    server: LiveServer, heard: list[np.ndarray], monkeypatch: pytest.MonkeyPatch
) -> None:
    convert = MagicMock(wraps=web_audio.pcm16_to_float32)
    monkeypatch.setattr("ledfx.api.v2.live.sound.pcm16_to_float32", convert)
    client = await server.connect()
    await open_stream(client)
    await send(client, block(1, samples=RATE // 10 + 1))
    assert problem(await client.receive()) == (422, "sound_block_size_wrong")
    await send(client, *[block(1)] * 40)
    await settled(server, client)
    assert convert.call_count == 15


@pytest.mark.parametrize(
    "bad",
    [
        SOUND_BLOCK.pack(5, 2, 10, bytes(40)),
        SOUND_BLOCK.pack(5, 1, 10, bytes(19)),
        b"\x04" + block(1)[1:],
    ],
    ids=["two rows", "too short", "another kind"],
)
async def test_a_bad_block_is_refused_and_the_stream_goes_on(
    server: LiveServer, heard: list[np.ndarray], bad: bytes
) -> None:
    client = await server.connect()
    await open_stream(client)
    await send(client, bad, block(32767))
    answer = await client.receive()
    assert (answer["id"], problem(answer)[0]) == (5, 422)
    await settled(server, client)
    assert values(heard) == [1.0]


@pytest.mark.parametrize(
    "wrong",
    [
        {"sample_rate": 7999},
        {"sample_rate": 384001},
        {"sample_rate": 48000.5},
        {"name": ""},
        {"name": "a\nb"},
    ],
    ids=str,
)
async def test_a_stream_that_is_not_right_is_not_opened(
    server: LiveServer, wrong: Json
) -> None:
    client = await server.connect()
    message: Json = {"name": "Tablet", "sample_rate": RATE, **wrong}
    assert problem(await client.ask("open_sound_stream", 5, **message))[0] == 422
    assert WEB_AUDIO_CLIENTS == {}


async def test_a_connection_has_at_most_four_streams(server: LiveServer) -> None:
    client = await server.connect()
    core = server.connections[0]._ledfx
    for id in range(4):
        assert (await open_stream(client, id, f"Tablet {id}"))["type"] == "ok"
    notices: list[AudioDeviceListChangedEvent] = []
    core.events.add_listener(notices.append, Event.AUDIO_DEVICE_LIST_CHANGED)
    refused = await open_stream(client, 4, "Tablet 4")
    assert problem(refused) == (409, "too_many_streams_open")
    assert notices == []  # it was never an input
    assert (await open_stream(client, 0, "Tablet 0"))["type"] == "ok"  # replaces
    await client.ask("close", 1)
    assert (await open_stream(client, 4, "Tablet 4"))["type"] == "ok"
