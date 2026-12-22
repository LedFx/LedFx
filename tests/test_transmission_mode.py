"""transmission_mode: changeable without a restart. And the binary frames that a
subscription can ask for in any mode."""

import asyncio
import json
import logging
import struct
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pybase64
import pytest
from aiohttp import ClientWebSocketResponse, WSMsgType, web

from ledfx.api.config import ConfigEndpoint
from ledfx.api.websocket import WebsocketConnection, binary_vis_frame
from ledfx.configuration.models import RESTART_FIELDS, LedFxConfig
from ledfx.events import Event, Events, VisualisationUpdateEvent
from ledfx.preview import PreviewKind, PreviewSampler
from tests.test_utilities.fake_ledfx import fake_ledfx, give_real_store
from tests.test_utilities.fake_loop import FakeLoop
from tests.test_websocket_subscribe import make_connection, take_control, wire_client


def test_changing_it_needs_no_restart():
    assert "transmission_mode" not in RESTART_FIELDS


async def test_a_running_preview_switches_at_its_next_frame(tmp_path: Path) -> None:
    core = fake_ledfx()
    store = give_real_store(core, tmp_path)
    loop = core.loop = FakeLoop()
    core.events = Events(core)
    sampler = PreviewSampler(core)
    received: list[VisualisationUpdateEvent] = []
    core.events.add_listener(received.append, Event.VISUALISATION_UPDATE)

    def show_a_frame() -> None:
        sampler.submit(PreviewKind.VIRTUAL, "strip", np.full((2, 3), 7), 1)
        loop.run_ready()
        loop.advance(1)

    show_a_frame()
    request = MagicMock()
    request.json = AsyncMock(return_value={"transmission_mode": "uncompressed"})
    response = await ConfigEndpoint(core).put(request)
    show_a_frame()

    assert response.text is not None
    assert json.loads(response.text)["payload"]["reason"] == "Configuration Updated"
    assert [event.pixels for event in received] == ["BwcHBwcH", [[7, 7]] * 3]
    core.stop.assert_not_called()
    assert store.save_now()
    saved = json.loads((tmp_path / "config.json").read_text())
    assert saved["transmission_mode"] == "uncompressed"


def test_binary_frame_layout():
    pixels = bytes(range(12))
    frame = binary_vis_frame(
        {"id": 7, "pixels": pixels, "shape": (2, 2), "is_device": True}
    )
    assert struct.unpack("<BBBBIHH", frame[:12]) == (0x4C, 1, 1, 3, 7, 2, 2)
    assert frame[12:] == pixels


def test_oversized_dimension_raises_struct_error():
    with pytest.raises(struct.error):
        binary_vis_frame({"id": 1, "pixels": b"\0" * 3, "shape": (1, 70000)})


def test_a_frame_leaves_out_the_pixels_after_its_last_full_row():
    """7 pixels in 4 rows have the shape (4, 1)."""
    frame = binary_vis_frame({"id": 7, "pixels": bytes(range(21)), "shape": (4, 1)})
    assert struct.unpack("<BBBBIHH", frame[:12]) == (0x4C, 1, 0, 3, 7, 4, 1)
    assert frame[12:] == bytes(range(12))


def test_a_shape_without_pixels_raises_struct_error():
    with pytest.raises(struct.error):
        binary_vis_frame({"id": 1, "pixels": b"\0" * 9, "shape": (4, 0)})


class Previews:
    """A websocket connection to a LedFx that shows previews."""

    def __init__(self) -> None:
        core, self.connection = make_connection()
        self.config = core.config = LedFxConfig.model_validate(
            {"visualisation_maxlen": 65536}
        )
        self._sampler = PreviewSampler(cast(MagicMock, core))
        self._core: SimpleNamespace = core

    def subscribe(self, id: int, vis_id: str, **options: object) -> None:
        self.connection.subscribe_event_handler(
            {
                "id": id,
                "event_type": Event.VISUALISATION_UPDATE,
                "event_filter": {"vis_id": vis_id},
                **options,
            }
        )

    async def show(
        self, vis_id: str, colour: int = 7, pixels: int = 2, rows: int = 1
    ) -> None:
        self._sampler.forget(
            PreviewKind.VIRTUAL, vis_id
        )  # no wait for the next frame's turn
        self._sampler.submit(
            PreviewKind.VIRTUAL, vis_id, np.full((pixels, 3), colour), rows
        )


async def _receive(socket: ClientWebSocketResponse) -> bytes | dict[str, object]:
    message = await socket.receive(timeout=5)
    if message.type == WSMsgType.BINARY:
        return message.data
    body: dict[str, object] = message.json()
    return body


async def test_only_who_asks_for_binary_frames_gets_them() -> None:
    previews = Previews()
    async with wire_client(previews.connection) as (socket, _):
        await _receive(socket)  # the client's id
        previews.subscribe(1, "strip", binary=True)
        previews.subscribe(2, "wall")
        await previews.show("strip")
        assert await _receive(socket) == (
            struct.pack("<BBBBIHH", 0x4C, 1, 0, 3, 1, 1, 2) + b"\7" * 6
        )
        await previews.show("wall")
        assert await _receive(socket) == {
            "id": 2,
            "type": "event",
            "event_type": "visualisation_update",
            "is_device": False,
            "vis_id": "wall",
            "pixels": "BwcHBwcH",
            "shape": [1, 2],
        }


async def test_a_change_of_mode_leaves_binary_frames_alone() -> None:
    previews = Previews()
    async with wire_client(previews.connection) as (socket, _):
        await _receive(socket)
        previews.subscribe(1, "strip", binary=True)
        previews.subscribe(2, "wall")
        for mode, wall in (("uncompressed", [[7, 7]] * 3), ("compressed", "BwcHBwcH")):
            previews.config.transmission_mode = mode
            await previews.show("strip")
            strip = await _receive(socket)
            assert isinstance(strip, bytes) and strip[12:] == b"\7" * 6
            await previews.show("wall")
            frame = await _receive(socket)
            assert isinstance(frame, dict) and frame["pixels"] == wall


async def test_a_new_subscription_with_the_id_of_a_binary_one_starts_afresh() -> None:
    previews = Previews()
    async with wire_client(previews.connection) as (socket, _):
        await _receive(socket)
        previews.subscribe(1, "strip", binary=True)
        previews.subscribe(1, "strip")
        await previews.show("strip")
        assert not isinstance(await _receive(socket), bytes)


async def test_a_frame_too_wide_for_the_header_is_sent_as_json(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """65535 is the most columns that the header can say."""
    previews = Previews()
    async with wire_client(previews.connection) as (socket, _):
        await _receive(socket)
        previews.subscribe(1, "strip", binary=True)
        with caplog.at_level(logging.WARNING):
            await previews.show("strip", pixels=65536)
            wide = await _receive(socket)
        await previews.show("strip", pixels=65535)
        widest = await _receive(socket)
    assert isinstance(wide, dict)
    assert wide["shape"] == [1, 65536]
    assert wide["pixels"] == pybase64.b64encode(b"\7" * 65536 * 3).decode()
    assert isinstance(widest, bytes) and len(widest) == 12 + 65535 * 3
    assert not caplog.records


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"id": -1}, "a binary subscription needs an id from 0 to 4294967295"),
        ({"id": 2**32}, "a binary subscription needs an id from 0 to 4294967295"),
        ({"event_filter": None}, "a binary subscription needs a vis_id to filter by"),
        (
            {"event_filter": {"is_device": True}},
            "a binary subscription needs a vis_id to filter by",
        ),
        ({"event_type": "effect_set"}, "only visualisation_update can be binary"),
        ({"binary": 1}, "binary must be a boolean"),
    ],
)
async def test_what_a_binary_frame_cannot_say_is_refused(
    change: dict[str, object], error: str
) -> None:
    connection = Previews().connection
    message: dict[str, object] = {
        "id": 1,
        "event_type": "visualisation_update",
        "event_filter": {"vis_id": "strip"},
        "binary": True,
        **change,
    }
    connection.subscribe_event_handler(message)
    assert take_control(connection) == {
        "id": message["id"],
        "success": False,
        "error": {"message": error},
    }
    assert not connection._listeners


async def test_a_refused_replacement_leaves_the_earlier_subscription() -> None:
    previews = Previews()
    async with wire_client(previews.connection) as (socket, _):
        await _receive(socket)
        previews.subscribe(1, "strip", binary=True)
        previews.subscribe(1, "strip", binary="yes")
        refusal = await _receive(socket)
        assert isinstance(refusal, dict) and refusal["success"] is False
        await previews.show("strip")
        assert isinstance(await _receive(socket), bytes)


async def test_a_shape_without_pixels_is_sent_as_json() -> None:
    previews = Previews()
    async with wire_client(previews.connection) as (socket, _):
        await _receive(socket)
        previews.subscribe(1, "strip", binary=True)
        await previews.show("strip", pixels=0)
        frame = await _receive(socket)
    assert isinstance(frame, dict)
    assert frame["shape"] == [1, 0]


@pytest.mark.parametrize("id", [0, 2**32 - 1])
async def test_the_ends_of_the_id_range_are_taken(id: int) -> None:
    previews = Previews()
    async with wire_client(previews.connection) as (socket, _):
        await _receive(socket)
        previews.subscribe(id, "strip", binary=True)
        await previews.show("strip")
        frame = await _receive(socket)
    assert isinstance(frame, bytes)
    assert struct.unpack_from("<I", frame, 4) == (id,)


class SlowSocket:
    """Takes nothing until it is released."""

    closed = False

    def __init__(self) -> None:
        self.writing = asyncio.Event()
        self.released = asyncio.Event()
        self.frames: list[bytes] = []

    async def send_bytes(self, frame: bytes) -> None:
        self.writing.set()
        await self.released.wait()
        self.frames.append(frame)


async def test_a_slow_client_gets_the_newest_frame_and_no_backlog() -> None:
    previews = Previews()
    connection: WebsocketConnection = previews.connection
    socket = SlowSocket()
    connection._socket = cast(web.WebSocketResponse, socket)
    previews.subscribe(1, "strip", binary=True)
    sender = asyncio.create_task(connection._sender())
    try:
        await previews.show("strip", colour=1)
        await asyncio.wait_for(socket.writing.wait(), timeout=5)
        for colour in range(2, 10):
            await previews.show("strip", colour=colour)
            await asyncio.sleep(0.01)
            assert len(connection._vis_slots) == 1
        socket.released.set()
        async with asyncio.timeout(5):
            while len(socket.frames) < 2:
                await asyncio.sleep(0)
        await asyncio.sleep(0.01)
        assert [frame[12] for frame in socket.frames] == [1, 9]
    finally:
        connection.close()
        await asyncio.gather(sender, return_exceptions=True)
