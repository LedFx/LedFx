"""What the websocket endpoints do with their clients when LedFx stops."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import cast

import pytest
from aiohttp import (
    ClientWebSocketResponse,
    WSCloseCode,
    WSMsgType,
    WSServerHandshakeError,
)

from ledfx.api.log import LogEndpoint, LogWebsocket
from ledfx.api.websocket import WebsocketEndpoint
from ledfx.core import LedFxCore
from tests.test_utilities.websocket_server import (
    Served,
    fill_send_buffer,
    make_core,
    serve,
    stop,
)


def write_log(core: SimpleNamespace, message: str) -> None:
    core.log_queue.handle(
        logging.LogRecord("ledfx.test", logging.INFO, __file__, 1, message, None, None)
    )


async def next_line(socket: ClientWebSocketResponse) -> str:
    return (await socket.receive_json(timeout=5))["msg"]


async def test_the_log_websocket_closes_with_service_restart_when_ledfx_stops() -> None:
    core = make_core()
    async with serve(LogEndpoint(core).handler) as served:
        socket = await served.connect()
        write_log(core, "hello")
        assert await next_line(socket) == "hello"

        stop(core)
        closed = await socket.receive(timeout=5)
        await asyncio.wait_for(served.finished.wait(), timeout=5)

    assert closed.type is WSMsgType.CLOSE
    assert closed.data == WSCloseCode.SERVICE_RESTART


async def test_a_log_websocket_is_refused_while_ledfx_stops() -> None:
    core = make_core()
    core.stopping = True
    async with serve(LogEndpoint(core).handler) as served:
        with pytest.raises(WSServerHandshakeError) as refused:
            await served.connect()

    assert refused.value.status == 503


async def test_a_log_websocket_that_was_opening_when_the_stop_began_is_closed() -> None:
    """The stop can begin after the endpoint's check and before the websocket
    listens for the shutdown event. handle() starts after that check."""
    core = make_core()
    core.stopping = True
    async with serve(LogWebsocket(cast(LedFxCore, core)).handle) as served:
        socket = await served.connect()
        closed = await socket.receive(timeout=5)
        await asyncio.wait_for(served.finished.wait(), timeout=5)

    assert closed.type is WSMsgType.CLOSE
    assert closed.data == WSCloseCode.SERVICE_RESTART
    assert core.events._listeners == {}
    # The sender was cancelled before it started; the handler was not.
    assert served.cancelled == 0


async def open_log(served: Served) -> ClientWebSocketResponse:
    return await served.connect()


async def open_events(served: Served) -> ClientWebSocketResponse:
    socket = await served.connect()
    assert (await socket.receive_json())["event_type"] == "client_id"
    return socket


both_endpoints = pytest.mark.parametrize(
    ("endpoint", "connect"),
    [
        pytest.param(LogEndpoint, open_log, id="log"),
        pytest.param(WebsocketEndpoint, open_events, id="websocket"),
    ],
)
Endpoint = type[LogEndpoint] | type[WebsocketEndpoint]
Connect = Callable[[Served], Awaitable[ClientWebSocketResponse]]


@both_endpoints
async def test_a_client_that_stopped_reading_does_not_hold_up_the_stop(
    endpoint: Endpoint, connect: Connect
) -> None:
    """The close frame waits for room in the full send buffer. What is left
    in it is dropped: after a restart, nothing would send it."""
    core = make_core()
    async with serve(endpoint(core).handler) as served:
        await connect(served)
        transport = served.transport
        assert transport is not None
        await fill_send_buffer(transport)

        stop(core)
        await asyncio.wait_for(served.finished.wait(), timeout=4)
        assert transport.get_write_buffer_size() == 0


async def test_a_client_is_dropped_when_the_sender_was_waiting_for_room() -> None:
    core = make_core()
    async with serve(LogEndpoint(core).handler) as served:
        await open_log(served)
        transport = served.transport
        assert transport is not None
        await fill_send_buffer(transport)
        write_log(core, "x" * 1_000_000)
        await asyncio.sleep(0.1)

        stop(core)
        await asyncio.wait_for(served.finished.wait(), timeout=4)
        assert transport.get_write_buffer_size() == 0


async def test_a_client_that_is_only_behind_gets_the_close_code() -> None:
    """The sender waits for room in the send buffer when the stop begins, and
    the client reads on."""
    core = make_core()
    async with serve(LogEndpoint(core).handler) as served:
        socket = await open_log(served)
        transport = served.transport
        assert transport is not None
        await fill_send_buffer(transport)
        write_log(core, "x" * 1_000_000)
        await asyncio.sleep(0.1)

        stop(core)
        received = await socket.receive(timeout=5)
        while received.type is WSMsgType.TEXT:
            received = await socket.receive(timeout=5)
        await asyncio.wait_for(served.finished.wait(), timeout=4)

    assert received.type is WSMsgType.CLOSE
    assert received.data == WSCloseCode.SERVICE_RESTART


async def test_a_stalled_log_client_holds_up_neither_the_next_one_nor_the_stop() -> (
    None
):
    core = make_core()
    async with serve(LogEndpoint(core).handler) as served:
        await open_log(served)
        transport = served.transport
        assert transport is not None
        await fill_send_buffer(transport)

        second = await asyncio.wait_for(open_log(served), timeout=4)
        write_log(core, "hello")
        assert await next_line(second) == "hello"

        stop(core)
        closed = await second.receive(timeout=5)
        await asyncio.wait_for(served.finished.wait(), timeout=4)

    assert closed.data == WSCloseCode.SERVICE_RESTART


async def test_a_stop_limits_a_close_that_had_already_begun() -> None:
    core = make_core()
    async with serve(WebsocketEndpoint(core).handler) as served:
        socket = await open_events(served)
        await socket.send_str("not JSON")  # the server closes the websocket
        await asyncio.sleep(0.2)
        assert not served.finished.is_set()

        stop(core)
        await asyncio.wait_for(served.finished.wait(), timeout=4)


async def test_a_slow_client_still_gets_its_time_while_ledfx_keeps_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("ledfx.api.websocket_stop.STOP_CLOSE_TIMEOUT", 0.05)
    core = make_core()
    async with serve(WebsocketEndpoint(core).handler) as served:
        socket = await open_events(served)
        await socket.send_str("not JSON")  # the server closes the websocket
        await asyncio.sleep(0.5)
        assert not served.finished.is_set()

        closed = await socket.receive(timeout=5)
        await asyncio.wait_for(served.finished.wait(), timeout=5)

    assert closed.type is WSMsgType.CLOSE
    assert closed.data == WSCloseCode.OK


@both_endpoints
async def test_a_client_that_never_answers_the_close_does_not_hold_up_the_stop(
    endpoint: Endpoint, connect: Connect
) -> None:
    core = make_core()
    async with serve(endpoint(core).handler) as served:
        # Answers a close only in receive(), which is not called.
        await connect(served)

        stop(core)
        await asyncio.wait_for(served.finished.wait(), timeout=4)
