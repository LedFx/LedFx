"""open_picture_stream over the websocket: what a browser draws goes to the lights."""

from collections.abc import AsyncIterator
from types import SimpleNamespace

import numpy as np
import pytest

from ledfx.api.v2.live import close
from ledfx.api.v2.live.pictures import PICTURE, live
from ledfx.effects.frontend import FrontendEffect
from ledfx.events import Event, FrontendVisualiserDataEvent
from tests.api_v2.live_client import Json, LiveClient, LiveServer, serve_live
from tests.api_v2.test_live_clients import problem
from tests.api_v2.test_live_sound import Clock, clock
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.websocket_server import make_core

__all__ = ["clock"]  # the time that the limits go by

ROUTERS = [live, close.live]


@pytest.fixture
async def core() -> SimpleNamespace:
    return make_core()


@pytest.fixture
async def server(core: SimpleNamespace) -> AsyncIterator[LiveServer]:
    async with serve_live(core, ROUTERS) as served:
        yield served


@pytest.fixture
def pictures(core: SimpleNamespace) -> list[FrontendVisualiserDataEvent]:
    """What the effect is told."""
    told: list[FrontendVisualiserDataEvent] = []
    core.events.add_listener(told.append, Event.FRONTEND_VISUALISER_DATA)
    return told


async def open_stream(client: LiveClient, id: int = 6) -> Json:
    return await client.ask("open_picture_stream", id, name="Visualizer")


def picture(rows: int, columns: int, red: int = 0, id: int = 6) -> bytes:
    pixels = np.zeros((rows, columns, 3), np.uint8)
    pixels[0, columns - 1, 0] = red
    return PICTURE.pack(id, rows, columns, pixels.tobytes())


async def test_a_picture_reaches_the_effect(
    server: LiveServer, pictures: list[FrontendVisualiserDataEvent]
) -> None:
    client = await server.connect()
    assert (await open_stream(client))["type"] == "ok"
    await client.socket.send_bytes(picture(2, 3, red=200))
    await client.expect_nothing_more()

    [told] = pictures
    assert (told.vis_id, told.shape) == ("Visualizer", (2, 3))
    assert told.pixels.shape == (2, 3, 3)
    assert told.pixels[0, 2].tolist() == [200, 0, 0]
    assert told.pixels.sum() == 200


async def test_the_effect_shows_one_stream_until_it_has_paused(
    server: LiveServer,
    core: SimpleNamespace,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = FrontendEffect(fake_ledfx(), {})
    monkeypatch.setattr("ledfx.effects.frontend.time", clock)
    core.events.add_listener(
        effect._handle_visualiser_data, Event.FRONTEND_VISUALISER_DATA
    )

    def shown() -> int:
        assert effect._incoming_pixels is not None
        return int(effect._incoming_pixels[0, 0, 0])

    client = await server.connect()
    await open_stream(client, 1)
    await open_stream(client, 2)
    await client.socket.send_bytes(picture(1, 1, red=10, id=1))
    await client.socket.send_bytes(picture(1, 1, red=20, id=2))
    await client.expect_nothing_more()
    assert shown() == 10

    await client.ask("close", 1)
    assert shown() == 10  # the last picture stays
    clock.now += 3.1
    await client.socket.send_bytes(picture(1, 1, red=20, id=2))
    await client.expect_nothing_more()
    assert shown() == 20


@pytest.mark.parametrize(
    ("rows", "columns"), [(257, 256), (0, 5)], ids=["large", "empty"]
)
async def test_a_picture_has_a_largest_size(
    server: LiveServer,
    pictures: list[FrontendVisualiserDataEvent],
    rows: int,
    columns: int,
) -> None:
    client = await server.connect()
    await open_stream(client)
    data = bytes(rows * columns * 3)
    await client.socket.send_bytes(PICTURE.pack(6, rows, columns, data))
    assert problem(await client.receive()) == (422, "picture_size_wrong")
    await client.socket.send_bytes(picture(128, 512))
    await client.expect_nothing_more()
    assert len(pictures) == 1


async def test_pictures_that_come_too_fast_are_left_out(
    server: LiveServer, pictures: list[FrontendVisualiserDataEvent], clock: Clock
) -> None:
    client = await server.connect()
    await open_stream(client)
    for _ in range(40):  # a quarter of a second's worth may come at once
        await client.socket.send_bytes(picture(1, 1))
    assert problem(await client.receive()) == (429, "pictures_too_fast")
    await client.expect_nothing_more()
    assert len(pictures) == 15

    for _ in range(60):  # a second, in time
        clock.now += 1 / 60
        await client.socket.send_bytes(picture(1, 1))
        await client.expect_nothing_more()
    assert len(pictures) == 75
