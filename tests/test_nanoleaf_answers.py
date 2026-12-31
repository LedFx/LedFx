"""What NanoleafDevice says when the panel answers something it should
not: a sentence the user can act on, never the panel's token."""

import asyncio
import logging
import traceback
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import aiohttp
import numpy as np
import pytest

from ledfx.devices import NotPaired, OddReply
from ledfx.devices.nanoleaf import NanoleafDevice
from ledfx.errors import RefusedConfig
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import settle
from tests.test_utilities.logged import logged
from tests.test_utilities.sentences import key_of

TOKEN = "s3cret-value"
OUTPUT_LOGGER = "ledfx.devices.output_supervisor"
BROKEN_HTTP = b"this is not HTTP\r\n\r\n"
CUT_OFF = b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{"auth_token": "s3cret-value'


@asynccontextmanager
async def panel_that_answers(answer: bytes) -> AsyncGenerator[int, None]:
    """Serve on loopback, with this answer to every request; the port."""

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(answer)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    async with server:
        yield server.sockets[0].getsockname()[1]


def http(status: str, body: str) -> bytes:
    return (
        f"HTTP/1.1 {status}\r\nContent-Length: {len(body)}\r\n"
        f"Connection: close\r\n\r\n{body}"
    ).encode()


def panels(
    port: int,
    auth_token: str = TOKEN,
    sync_mode: str = "UDP",
    pixel_layout: list[dict[str, int]] | None = None,
) -> NanoleafDevice:
    if pixel_layout is None:
        pixel_layout = [{"panelId": 7}]
    config = NanoleafDevice.Config.model_validate(
        {
            "name": "panels",
            "ip_address": "127.0.0.1",
            "port": port,
            "auth_token": auth_token,
            "sync_mode": sync_mode,
            "model": "NL29",
            "pixel_layout": pixel_layout,
            "pixel_count": 1,
        }
    )
    return NanoleafDevice(device_context(), config)


async def error_of_setup(answer: bytes, auth_token: str = TOKEN) -> ValueError:
    async with panel_that_answers(answer) as port:
        device = panels(port, auth_token)
        with pytest.raises(ValueError) as raised:
            await device.async_initialize()
        await device.async_shutdown()
    return raised.value


@pytest.mark.parametrize("auth_token", [TOKEN, ""], ids=["info", "new token"])
@pytest.mark.parametrize("answer", [BROKEN_HTTP, CUT_OFF], ids=["not HTTP", "cut off"])
async def test_a_broken_answer_at_setup_does_not_show_the_token(
    auth_token: str, answer: bytes
) -> None:
    error = await error_of_setup(answer, auth_token)
    assert isinstance(error.__cause__, aiohttp.ClientError)
    assert TOKEN not in "".join(traceback.format_exception(error))


@pytest.mark.parametrize("sync_mode", ["TCP", "UDP"])
async def test_a_broken_answer_while_streaming_does_not_show_the_token(
    sync_mode: str, caplog: pytest.LogCaptureFixture
) -> None:
    """In TCP mode the answer to a frame, in UDP mode to the switch to
    streaming."""
    caplog.set_level(logging.DEBUG)
    async with panel_that_answers(BROKEN_HTTP) as port:
        device = panels(port, sync_mode=sync_mode)
        device.activate()
        await settle(device)
        if sync_mode == "TCP":
            device.flush(np.array([[1, 2, 3]]))
        async with asyncio.timeout(2):
            while not logged(caplog, OUTPUT_LOGGER) or device.online:
                await asyncio.sleep(0.01)
        await device.async_shutdown()
    assert TOKEN not in caplog.text


@pytest.mark.parametrize("status", ["401 Unauthorized", "403 Forbidden"])
@pytest.mark.parametrize("body", ["", '{"refused": "s3cret-value"}'])
async def test_a_refused_token_is_a_refused_setting(status: str, body: str) -> None:
    error = await error_of_setup(http(status, body))
    assert isinstance(error, RefusedConfig)
    assert error.setting == "auth_token"
    assert key_of(error.told) == "nanoleaf_token_not_accepted"
    assert TOKEN not in "".join(traceback.format_exception(error))


@pytest.mark.parametrize(
    ("status", "key"),
    [
        ("401 Unauthorized", "nanoleaf_login_not_accepted"),
        ("403 Forbidden", "nanoleaf_login_not_accepted"),
        ("500 Internal Server Error", "nanoleaf_refused_frame"),
    ],
)
async def test_a_panel_that_refuses_to_stream_says_why(status: str, key: str) -> None:
    async with panel_that_answers(http(status, TOKEN)) as port:
        device = panels(port)
        device.activate()
        await settle(device)
        assert device.trouble is not None
        assert key_of(device.trouble.told) == key
        await device.async_shutdown()


async def test_a_panel_whose_layout_was_never_read_says_so() -> None:
    async with panel_that_answers(http("200 OK", "{}")) as port:
        device = panels(port, pixel_layout=[])
        device.activate()
        await settle(device)
        assert device.trouble is not None
        assert key_of(device.trouble.told) == "nanoleaf_layout_not_read"
        await device.async_shutdown()


@pytest.mark.parametrize(
    ("auth_token", "refusal"),
    [(TOKEN, OddReply), ("", NotPaired)],
    ids=["info", "new token"],
)
async def test_a_redirect_at_setup_is_not_followed(
    auth_token: str, refusal: type[OddReply | NotPaired]
) -> None:
    """Not to another host, nor to an address whose error would quote it."""
    redirect = (
        "HTTP/1.1 307 Temporary Redirect\r\nContent-Length: 0\r\n"
        f"Location: redis://127.0.0.1/{TOKEN}\r\nConnection: close\r\n\r\n"
    )
    async with panel_that_answers(redirect.encode()) as port:
        device = panels(port, auth_token)
        with pytest.raises(refusal) as raised:
            await device.async_initialize()
        await device.async_shutdown()
    assert TOKEN not in "".join(traceback.format_exception(raised.value))


@pytest.mark.parametrize("auth_token", [TOKEN, ""], ids=["info", "new token"])
@pytest.mark.parametrize("body", ["<html>Router</html>", '{"hello": "s3cret-value"}'])
async def test_something_that_is_no_nanoleaf_is_an_odd_reply(
    auth_token: str, body: str
) -> None:
    error = await error_of_setup(http("200 OK", body), auth_token)
    assert isinstance(error, OddReply)
    assert TOKEN not in "".join(traceback.format_exception(error))
