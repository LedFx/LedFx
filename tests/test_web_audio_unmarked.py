"""The web UI's "WebSocket v2" audio: 16-bit samples in a binary frame that
nothing marks as audio. UIs from 2.0.110 to 2.2.0-b16 send it."""

import asyncio
import logging
import struct
from collections.abc import AsyncGenerator, Iterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from aiohttp import ClientWebSocketResponse, web
from aiohttp.test_utils import TestClient, TestServer

from ledfx.api import websocket
from ledfx.api.websocket import WebAudioStream, WebsocketConnection
from ledfx.events import Event, Events

CLIENT = "browser-tab"


@pytest.fixture
def callback() -> Iterator[MagicMock]:
    """LedFx's audio callback, with CLIENT chosen as the audio device."""
    callback = MagicMock()
    stream = WebAudioStream(CLIENT, callback, blocks_per_second=60)
    stream.start()
    with (
        patch.object(websocket, "ACTIVE_AUDIO_STREAM", stream),
        patch.dict(websocket.WEB_AUDIO_CLIENTS, clear=True),
    ):
        yield callback


def heard(callback: MagicMock) -> np.ndarray:
    """All samples the callback was given, in order."""
    blocks = [call.args[0] for call in callback.call_args_list]
    return np.concatenate([np.empty(0, np.float32), *blocks])


class Browser:
    """A web UI connected to LedFx."""

    def __init__(self, socket: ClientWebSocketResponse, events: Events) -> None:
        self._socket = socket
        self.pictures: list[Event] = []
        events.add_listener(self.pictures.append, Event.FRONTEND_VISUALISER_DATA)

    async def configure(
        self, client: str = CLIENT, buffer_size: object = 1024, sample_rate: int = 48000
    ) -> None:
        await self._socket.send_json(
            {
                "id": 8000,
                "type": "audio_stream_config",
                "client": client,
                "data": {"sampleRate": sample_rate, "bufferSize": buffer_size},
            }
        )

    async def send(self, *frames: bytes) -> None:
        """Send binary frames, and wait until LedFx has handled them."""
        for frame in frames:
            await self._socket.send_bytes(frame)
        await self._socket.send_json({"id": 1, "type": "no_such_command"})
        while (await self._socket.receive_json()).get("id") != 1:
            pass


@asynccontextmanager
async def open_browser() -> AsyncGenerator[Browser, None]:
    core = SimpleNamespace(
        loop=asyncio.get_running_loop(), stopping=False, audio_service=MagicMock()
    )
    core.events = Events(core)

    async def handle(request: web.Request) -> web.StreamResponse:
        return await WebsocketConnection(core).handle(request)

    app = web.Application()
    app.router.add_get("/websocket", handle)
    async with TestClient(TestServer(app)) as client:
        yield Browser(await client.ws_connect("/websocket"), core.events)


def picture(vis_id: str, client_id: str, width: int, height: int) -> bytes:
    """A frontend visualiser frame."""
    return b"".join(
        (
            struct.pack("<BHHB", 1, width, height, len(vis_id)),
            vis_id.encode(),
            struct.pack("<B", len(client_id)),
            client_id.encode(),
            bytes(width * height * 3),
        )
    )


@pytest.mark.parametrize(
    ("sample_rate", "block_size"), [(44100, 735), (48000, 800), (96000, 1600)]
)
async def test_the_samples_are_analysed_in_order(
    callback: MagicMock, sample_rate: int, block_size: int
) -> None:
    # Every 16-bit value, so the first bytes of the frames take any value.
    samples = np.arange(-32768, 32768, dtype="<i2")
    async with open_browser() as browser:
        await browser.configure(sample_rate=sample_rate)
        await browser.send(*(part.tobytes() for part in np.split(samples, 64)))

    expected = websocket.pcm16_to_float32(samples.tobytes())
    assert len(heard(callback)) == len(samples) // block_size * block_size
    np.testing.assert_array_equal(heard(callback), expected[: len(heard(callback))])


async def test_a_first_byte_of_1_is_still_audio(callback: MagicMock) -> None:
    # 1 is also the type byte of a visualiser frame.
    samples = np.full(1024, 0x0101, dtype="<i2")
    async with open_browser() as browser:
        await browser.configure()
        await browser.send(samples.tobytes())

        assert browser.pictures == []
    assert len(heard(callback)) == 800


async def test_a_picture_as_long_as_the_audio_is_still_a_picture(
    callback: MagicMock,
) -> None:
    frame = picture("v" * 120, "c" * 121, width=20, height=30)
    assert len(frame) == 2048
    async with open_browser() as browser:
        await browser.configure()
        await browser.send(frame)

        assert len(browser.pictures) == 1
    callback.assert_not_called()


@pytest.mark.parametrize("length", [0, 1, 2046, 2047, 2049, 4096, 1 << 20])
async def test_a_frame_of_another_length_is_not_audio(
    callback: MagicMock, length: int
) -> None:
    async with open_browser() as browser:
        await browser.configure()
        await browser.send(bytes(length))

    callback.assert_not_called()


async def test_a_connection_that_announced_no_audio_sends_none(
    callback: MagicMock,
) -> None:
    async with open_browser() as streaming, open_browser() as other:
        await streaming.configure()
        await other.send(bytes(2048))

    callback.assert_not_called()


@pytest.mark.parametrize("buffer_size", [None, 512, 2048, "1024", [1024]])
async def test_only_the_buffer_size_of_those_uis_announces_it(
    callback: MagicMock, buffer_size: object
) -> None:
    async with open_browser() as browser:
        await browser.configure(buffer_size=buffer_size)
        await browser.send(bytes(2048))

    callback.assert_not_called()


async def test_the_audio_of_a_client_that_is_not_the_audio_device_is_ignored(
    callback: MagicMock,
) -> None:
    async with open_browser() as browser:
        await browser.configure(client="another-tab")
        await browser.send(bytes(2048))

    callback.assert_not_called()


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param(b"\x07 nothing LedFx knows", id="unknown type"),
        pytest.param(b"\x01\x01", id="cut off"),
        pytest.param(picture("v", "c", 2, 2)[:-1], id="a pixel is not whole"),
        pytest.param(b"\x01\x01\x00\x01\x00\x01\xff\x00\x00\x00\x00", id="bad id"),
    ],
)
async def test_bad_frames_are_logged_once(
    bad: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    """A client can send them without end. After a good one, the next is news."""

    def warnings() -> int:
        return sum(record.levelno == logging.WARNING for record in caplog.records)

    async with open_browser() as browser:
        await browser.send(bad, bad, bad)
        assert warnings() == 1
        await browser.send(picture("v", "c", 2, 2), bad)
        assert len(browser.pictures) == 1
        assert warnings() == 2
