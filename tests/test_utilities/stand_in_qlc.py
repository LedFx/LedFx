"""A QLC+ on loopback, for the tests of its integration."""

import asyncio
from collections.abc import Awaitable, Callable
from types import TracebackType
from typing import Self

from aiohttp import web
from aiohttp.test_utils import TestServer
from pydantic import JsonValue

ConsoleAnswer = Callable[[web.Request], Awaitable[web.Response]]

EMPTY_CONSOLE: JsonValue = {"version": 1, "selectedPage": 0, "pages": []}


class StandInQlc:
    """Serves /vc.json and /qlcplusWS as QLC+ 5.3.1 does. Use it in an
    `async with`: it stops at the end."""

    def __init__(
        self,
        console: JsonValue = EMPTY_CONSOLE,
        *,
        answer_console: ConsoleAnswer | None = None,
        port: int | None = None,
        answers_pings: bool = True,
        accepts_websockets: bool = True,
    ) -> None:
        """answer_console takes the place of serving console. port is a free
        one when it isn't given. Without accepts_websockets, one that is asked
        for gets no answer."""
        self.console = console
        self.received: list[str] = []
        self.sockets: list[web.WebSocketResponse] = []
        self._answers_pings = answers_pings
        self._accepts_websockets = accepts_websockets
        app = web.Application()
        app.router.add_get("/vc.json", answer_console or self._answer_console)
        app.router.add_get("/qlcplusWS", self._open_websocket)
        self._server = TestServer(app, host="127.0.0.1", port=port)

    @property
    def port(self) -> int:
        assert self._server.port is not None
        return self._server.port

    async def __aenter__(self) -> Self:
        await self._server.start_server()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.close_connections()
        await self._server.close()

    async def close_connections(self) -> None:
        for socket in self.sockets:
            await socket.close()

    async def _answer_console(self, _: web.Request) -> web.Response:
        return web.json_response(self.console)

    async def _open_websocket(self, request: web.Request) -> web.WebSocketResponse:
        if not self._accepts_websockets:
            await asyncio.Event().wait()
        socket = web.WebSocketResponse(autoping=self._answers_pings)
        await socket.prepare(request)
        self.sockets.append(socket)
        async for message in socket:
            if message.type == web.WSMsgType.TEXT:
                self.received.append(message.data)
        return socket
