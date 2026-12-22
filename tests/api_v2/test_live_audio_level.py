"""subscribe_audio_level over the websocket."""

import asyncio
from collections.abc import AsyncIterator

import pytest

from ledfx.api.v2.live import audio_level, close
from tests.api_v2.live_client import LiveServer, serve_live
from tests.test_utilities.websocket_server import make_core


class Sound:
    """Stands in for the AudioService: how loud it is, and who asked."""

    def __init__(self) -> None:
        self.level: float | None = None
        self.asked = 0

    def measured_volume(self) -> float | None:
        self.asked += 1
        return self.level


@pytest.fixture
def sound(monkeypatch: pytest.MonkeyPatch) -> Sound:
    monkeypatch.setattr(audio_level, "INTERVAL_S", 0.01)
    return Sound()


@pytest.fixture
async def server(sound: Sound) -> AsyncIterator[LiveServer]:
    core = make_core()
    core.audio_service = sound
    async with serve_live(core, [audio_level.live, close.live]) as served:
        yield served


async def test_the_first_level_does_not_wait_for_its_turn(
    server: LiveServer, sound: Sound, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(audio_level, "INTERVAL_S", 3600.0)
    sound.level = 0.42
    client = await server.connect()
    await client.ask("subscribe_audio_level", 7)
    assert await client.receive() == {"type": "audio_level", "id": 7, "level": 0.42}


async def test_the_level_comes_again_and_again(
    server: LiveServer, sound: Sound
) -> None:
    sound.level = 0.41999
    client = await server.connect()
    assert (await client.ask("subscribe_audio_level", 7))["type"] == "ok"
    assert await client.receive() == {"type": "audio_level", "id": 7, "level": 0.42}
    sound.level = 0.1
    while (message := await client.receive())["level"] == 0.42:
        pass
    assert message == {"type": "audio_level", "id": 7, "level": 0.1}


async def test_null_comes_once_and_the_numbers_go_on_with_the_sound(
    server: LiveServer, sound: Sound
) -> None:
    client = await server.connect()
    await client.ask("subscribe_audio_level", 7)
    assert await client.receive() == {"type": "audio_level", "id": 7, "level": None}
    before = sound.asked
    while sound.asked < before + 3:
        await asyncio.sleep(0.01)
    await client.expect_nothing_more()
    sound.level = 0.0  # an open input in a silent room
    assert await client.receive() == {"type": "audio_level", "id": 7, "level": 0.0}


async def test_nobody_asks_once_the_client_has_closed_it(
    server: LiveServer, sound: Sound
) -> None:
    client = await server.connect()
    await client.ask("subscribe_audio_level", 7)
    await client.receive()
    assert (await client.ask("close", 7))["type"] == "ok"
    await client.expect_nothing_more()
    asked = sound.asked
    await asyncio.sleep(0.05)
    assert sound.asked == asked


def test_it_comes_ten_times_a_second() -> None:
    assert audio_level.INTERVAL_S == 0.1
