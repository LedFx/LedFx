"""Shared by the v2 websocket tests: a client that speaks its messages, and a
server for a chosen set of them."""

import asyncio
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import cast

from aiohttp import ClientWebSocketResponse, web

from ledfx.api.v2.core.live import LiveMessages, LiveRouter
from ledfx.api.v2.core.live_connection import Connection
from ledfx.core import LedFxCore
from tests.test_utilities.websocket_server import Served, serve, stop

Json = dict[str, object]


class LiveClient:
    """The client's end of one v2 websocket."""

    def __init__(self, socket: ClientWebSocketResponse) -> None:
        self.socket = socket

    async def send(self, type: str, id: int, **fields: object) -> None:
        await self.socket.send_json({"type": type, "id": id, **fields})

    async def receive(self) -> Json:
        message: Json = await self.socket.receive_json(timeout=5)
        return message

    async def ask(self, type: str, id: int, **fields: object) -> Json:
        """Send a message, and return the next one that comes back."""
        await self.send(type, id, **fields)
        return await self.receive()

    async def expect_nothing_more(self) -> None:
        """Whatever LedFx still had to say would come before the answer to
        one more message."""
        assert (await self.ask("nonsense", 4_000_000_000))["type"] == "error"


async def greeted(socket: ClientWebSocketResponse) -> LiveClient:
    """The client on this websocket, its hello received."""
    client = LiveClient(socket)
    assert (await client.receive())["type"] == "hello"
    return client


@dataclass
class LiveServer:
    served: Served
    # LedFx's end of each connection, oldest first.
    connections: list[Connection] = field(default_factory=list)

    async def connect(self) -> LiveClient:
        return await greeted(await self.served.connect())


@asynccontextmanager
async def serve_live(
    core: SimpleNamespace, routers: Sequence[LiveRouter]
) -> AsyncGenerator[LiveServer, None]:
    """Serve the messages of these routers, and no others. LedFx stops at the
    end."""
    messages = LiveMessages(routers)
    connections: list[Connection] = []

    async def handler(request: web.Request) -> web.StreamResponse:
        connection = Connection(cast(LedFxCore, core), request, messages)
        connections.append(connection)
        return await connection.run()

    async with serve(handler, core) as served:
        try:
            yield LiveServer(served, connections)
        finally:
            stop(core)  # else the server waits for clients that are still there


async def until(condition: Callable[[], bool]) -> None:
    """Wait until condition() is true, for at most 5 seconds."""
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)
