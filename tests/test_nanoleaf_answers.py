"""What NanoleafDevice says when the panel answers something it should
not: a sentence the user can act on, never the panel's token."""

import asyncio
import logging
import traceback
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import numpy as np
import pytest

from ledfx.devices.nanoleaf import NanoleafDevice
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import reason_offline, settle

TOKEN = "s3cret-value"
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


@pytest.mark.parametrize(("auth_token", "what"), [(TOKEN, "info"), ("", "auth token")])
@pytest.mark.parametrize("answer", [BROKEN_HTTP, CUT_OFF], ids=["not HTTP", "cut off"])
async def test_a_broken_answer_at_setup_does_not_show_the_token(
    auth_token: str, what: str, answer: bytes
) -> None:
    error = await error_of_setup(answer, auth_token)
    assert f"could not fetch Nanoleaf {what}" in str(error)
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
            while "panels" not in caplog.text or device.online:
                await asyncio.sleep(0.01)
        await device.async_shutdown()
    assert "Nanoleaf" in caplog.text or "WriteTCP" in caplog.text
    assert TOKEN not in caplog.text


@pytest.mark.parametrize("status", ["401 Unauthorized", "403 Forbidden"])
@pytest.mark.parametrize("body", ["", '{"refused": "s3cret-value"}'])
async def test_a_refused_token_says_how_to_get_a_new_one(
    status: str, body: str
) -> None:
    error = await error_of_setup(http(status, body))
    assert "does not accept this auth_token" in str(error)
    assert "power button" in str(error)
    assert TOKEN not in "".join(traceback.format_exception(error))


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        ("401 Unauthorized", "The Nanoleaf no longer accepts LedFx."),
        ("403 Forbidden", "The Nanoleaf no longer accepts LedFx."),
        ("500 Internal Server Error", "The Nanoleaf refused what LedFx sent."),
    ],
)
async def test_a_panel_that_refuses_to_stream_says_why(
    status: str, reason: str
) -> None:
    async with panel_that_answers(http(status, TOKEN)) as port:
        device = panels(port)
        device.activate()
        await settle(device)
        assert reason_offline(device) == reason
        await device.async_shutdown()


async def test_a_panel_whose_layout_was_never_read_says_so() -> None:
    async with panel_that_answers(http("200 OK", "{}")) as port:
        device = panels(port, pixel_layout=[])
        device.activate()
        await settle(device)
        assert (
            reason_offline(device)
            == "LedFx has not read the layout of the Nanoleaf's panels yet."
        )
        await device.async_shutdown()


@pytest.mark.parametrize("auth_token", [TOKEN, ""], ids=["info", "new token"])
async def test_a_redirect_at_setup_is_not_followed(auth_token: str) -> None:
    """Not to another host, nor to an address whose error would quote it."""
    redirect = (
        "HTTP/1.1 307 Temporary Redirect\r\nContent-Length: 0\r\n"
        f"Location: redis://127.0.0.1/{TOKEN}\r\nConnection: close\r\n\r\n"
    )
    async with panel_that_answers(redirect.encode()) as port:
        device = panels(port, auth_token)
        with pytest.raises(Exception, match="No token|not like a Nanoleaf") as raised:
            await device.async_initialize()
        await device.async_shutdown()
    assert TOKEN not in "".join(traceback.format_exception(raised.value))


@pytest.mark.parametrize("auth_token", [TOKEN, ""], ids=["info", "new token"])
@pytest.mark.parametrize("body", ["<html>Router</html>", '{"hello": "s3cret-value"}'])
async def test_something_that_is_no_nanoleaf_says_to_check_the_address(
    auth_token: str, body: str
) -> None:
    error = await error_of_setup(http("200 OK", body), auth_token)
    assert "not like a Nanoleaf" in str(error)
    assert "Check its IP address and port" in str(error)
    assert TOKEN not in "".join(traceback.format_exception(error))
