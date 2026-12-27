"""A websocket handler served as LedFx serves it, for tests that look at what
happens to its clients."""

import asyncio
import struct
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from socket import SO_RCVBUF, SO_SNDBUF, SOL_SOCKET, create_server
from types import SimpleNamespace
from typing import cast

import pytest
from aiohttp import (
    ClientConnectionError,
    ClientSession,
    ClientWebSocketResponse,
    WSMsgType,
    web,
)

from ledfx.api.v2.core.binding import LEDFX_KEY
from ledfx.core import LedFxCore
from ledfx.events import Events, LedFxShutdownEvent
from ledfx.log_queue import LogQueue

Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]

# What the system keeps for each end of a connection. Left to itself it makes
# these larger as it goes, so a connection that was full for a second could
# take another megabyte.
SOCKET_BUFFER_BYTES = 65536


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
        socket = websocket.get_extra_info("socket")
        socket.setsockopt(SOL_SOCKET, SO_RCVBUF, SOCKET_BUFFER_BYTES)
        self._websockets.append(websocket)
        return websocket

    async def let_go(self) -> None:
        """Have each client answer the close of LedFx, which has begun to stop, as a
        browser does. LedFx waits a second for one that doesn't."""
        for websocket in self._websockets:
            with suppress(ClientConnectionError):  # it has gone already
                while (await websocket.receive()).type in (
                    WSMsgType.TEXT,
                    WSMsgType.BINARY,
                ):
                    pass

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
async def serve(
    handler: Handler, core: SimpleNamespace | None = None
) -> AsyncGenerator[Served, None]:
    """Serve ``handler`` at /, to requests that depend on core. Like LedFx, and
    unlike aiohttp's TestServer, the server does not cancel a handler when its
    client goes."""
    listening = create_server(("127.0.0.1", 0))
    # Each connection that it accepts gets this too.
    listening.setsockopt(SOL_SOCKET, SO_SNDBUF, SOCKET_BUFFER_BYTES)
    host, port = listening.getsockname()
    async with ClientSession(f"http://{host}:{port}") as client:
        served = Served(handler, client)
        app = web.Application()
        if core is not None:
            app[LEDFX_KEY] = cast(LedFxCore, core)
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


def stop(core: SimpleNamespace) -> None:
    core.stopping = True
    core.events.fire_event(LedFxShutdownEvent())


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
