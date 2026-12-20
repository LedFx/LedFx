"""What the websocket endpoints do with their clients when LedFx stops."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from socket import create_server
from types import SimpleNamespace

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
from ledfx.events import Events, LedFxShutdownEvent

Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


class Served:
    """One websocket handler, served as LedFx serves it, and its state."""

    def __init__(self, handler: Handler, client: ClientSession) -> None:
        self._handler = handler
        self.client = client
        self.finished = asyncio.Event()
        self.cancelled = 0
        self._websockets: list[ClientWebSocketResponse] = []

    async def connect(self) -> ClientWebSocketResponse:
        """Open a websocket that stays open, read or not, until the test ends."""
        websocket = await self.client.ws_connect("/")
        self._websockets.append(websocket)
        return websocket

    async def handle(self, request: web.Request) -> web.StreamResponse:
        try:
            return await self._handler(request)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        finally:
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
        log_queue=SimpleNamespace(queue=asyncio.Queue()),
    )
    core.events = Events(core)
    return core


def stop(core: SimpleNamespace) -> None:
    core.stopping = True
    core.events.fire_event(LedFxShutdownEvent())


async def test_the_log_websocket_closes_with_service_restart_when_ledfx_stops() -> None:
    core = make_core()
    async with serve(LogEndpoint(core).handler) as served:
        socket = await served.connect()
        core.log_queue.queue.put_nowait(SimpleNamespace(msg="hello"))
        assert await socket.receive_json(timeout=5) == {"msg": "hello"}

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
    async with serve(LogWebsocket(core, core.log_queue.queue).handle) as served:
        socket = await served.connect()
        closed = await socket.receive(timeout=5)
        await asyncio.wait_for(served.finished.wait(), timeout=5)

    assert closed.type is WSMsgType.CLOSE
    assert closed.data == WSCloseCode.SERVICE_RESTART
    assert core.events._listeners == {}
    # The sender was cancelled before it started; the handler was not.
    assert served.cancelled == 0
