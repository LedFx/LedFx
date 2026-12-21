"""What the websocket endpoints do with their clients when LedFx stops."""

import asyncio
import logging
import struct
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from socket import create_server
from types import SimpleNamespace
from typing import cast

import pytest
from aiohttp import (
    ClientSession,
    ClientWebSocketResponse,
    WSCloseCode,
    WSMsgType,
    WSServerHandshakeError,
    web,
)

from ledfx.api.log import LogEndpoint, LogWebsocket
from ledfx.api.websocket import WebsocketEndpoint
from ledfx.core import LedFxCore
from ledfx.events import Events, LedFxShutdownEvent
from ledfx.log_queue import LogQueue

Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


class Served:
    """One websocket handler, served as LedFx serves it, and its state."""

    def __init__(self, handler: Handler, client: ClientSession) -> None:
        self._handler = handler
        self._running = 0
        self.client = client
        # Set while no handler runs, once one has.
        self.finished = asyncio.Event()
        self.cancelled = 0
        # The newest connection's.
        self.transport: asyncio.Transport | None = None
        self._websockets: list[ClientWebSocketResponse] = []

    async def connect(self) -> ClientWebSocketResponse:
        """Open a websocket that stays open, read or not, until the test ends."""
        websocket = await self.client.ws_connect("/")
        self._websockets.append(websocket)
        return websocket

    async def handle(self, request: web.Request) -> web.StreamResponse:
        self.transport = request.transport
        self._running += 1
        self.finished.clear()
        try:
            return await self._handler(request)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        finally:
            self._running -= 1
            if self._running == 0:
                self.finished.set()


@asynccontextmanager
async def serve(handler: Handler) -> AsyncIterator[Served]:
    """Serve ``handler`` at /. Like LedFx, and unlike aiohttp's TestServer,
    the server does not cancel a handler when its client goes."""
    listening = create_server(("127.0.0.1", 0))
    host, port = listening.getsockname()
    async with ClientSession(f"http://{host}:{port}") as client:
        served = Served(handler, client)
        app = web.Application()
        app.router.add_get("/", served.handle)
        runner = web.AppRunner(app)
        await runner.setup()
        try:
            await web.SockSite(runner, listening).start()
            yield served
        finally:
            await runner.cleanup()


def make_core() -> SimpleNamespace:
    core = SimpleNamespace(
        loop=asyncio.get_running_loop(),
        stopping=False,
        log_queue=LogQueue(asyncio.get_running_loop()),
    )
    core.events = Events(core)
    return core


def write_log(core: SimpleNamespace, message: str) -> None:
    core.log_queue.handle(
        logging.LogRecord("ledfx.test", logging.INFO, __file__, 1, message, None, None)
    )


async def next_line(socket: ClientWebSocketResponse) -> str:
    return (await socket.receive_json(timeout=5))["msg"]


def stop(core: SimpleNamespace) -> None:
    core.stopping = True
    core.events.fire_event(LedFxShutdownEvent())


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


async def fill_send_buffer(transport: asyncio.Transport) -> None:
    """Write text frames until the client, which reads none, takes no more."""
    payload = b"x" * 1_000_000
    final_text_frame, eight_byte_length = 0x81, 127
    frame = (
        struct.pack("!BBQ", final_text_frame, eight_byte_length, len(payload)) + payload
    )
    _low, high = transport.get_write_buffer_limits()
    for _ in range(200):
        transport.write(frame)
        await asyncio.sleep(0.1)
        waiting = transport.get_write_buffer_size()
        await asyncio.sleep(0.1)
        if high < waiting == transport.get_write_buffer_size():
            return
    pytest.fail("the client's connection never filled up")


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
