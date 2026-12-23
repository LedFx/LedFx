"""The log websocket serves several clients side by side (#2356)."""

import asyncio
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from aiohttp import WSCloseCode, web
from aiohttp.abc import AbstractStreamWriter
from aiohttp.web_request import BaseRequest

from ledfx.api.log import LogEndpoint
from tests.test_websocket_stop import (
    Served,
    make_core,
    next_line,
    serve,
    stop,
    write_log,
)

Prepare = Callable[
    [web.WebSocketResponse, BaseRequest], Awaitable[AbstractStreamWriter | None]
]


@asynccontextmanager
async def serve_log(core: SimpleNamespace) -> AsyncGenerator[Served, None]:
    """The log websocket, stopped at the end as LedFx stops it: the server
    waits for the clients that are still connected."""
    async with serve(LogEndpoint(core).handler) as served:
        try:
            yield served
        finally:
            stop(core)


async def test_every_client_gets_every_line() -> None:
    core = make_core()
    write_log(core, "before")
    async with serve_log(core) as served:
        clients = [await served.connect() for _ in range(3)]
        assert [await next_line(client) for client in clients] == ["before"] * 3

        write_log(core, "after")
        assert [await next_line(client) for client in clients] == ["after"] * 3


async def test_a_client_that_leaves_takes_nothing_from_the_others() -> None:
    core = make_core()
    async with serve_log(core) as served:
        leaving, staying = await served.connect(), await served.connect()
        await leaving.close()

        write_log(core, "still here")
        assert await next_line(staying) == "still here"


async def test_clients_that_open_at_the_same_moment_all_get_lines_and_the_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core = make_core()
    prepare: Prepare = web.WebSocketResponse.prepare
    second_is_open = asyncio.Event()
    opening: list[web.WebSocketResponse] = []

    async def suspend_the_first(
        response: web.WebSocketResponse, request: BaseRequest
    ) -> AbstractStreamWriter | None:
        opening.append(response)
        if len(opening) == 1:
            await second_is_open.wait()
        return await prepare(response, request)

    monkeypatch.setattr(web.WebSocketResponse, "prepare", suspend_the_first)
    async with serve_log(core) as served:
        first_opens = asyncio.create_task(served.connect())
        async with asyncio.timeout(5):
            while not opening:
                await asyncio.sleep(0.01)
        second = await served.connect()
        write_log(core, "one")
        assert await next_line(second) == "one"
        second_is_open.set()
        first = await first_opens

        assert await next_line(first) == "one"
        write_log(core, "two")
        assert [await next_line(client) for client in (first, second)] == ["two"] * 2

        stop(core)
        closed = [await client.receive(timeout=5) for client in (first, second)]
        await asyncio.wait_for(served.finished.wait(), timeout=4)

    assert [close.data for close in closed] == [WSCloseCode.SERVICE_RESTART] * 2


async def test_a_record_that_json_cannot_hold_does_not_end_the_log() -> None:
    """A library can log a field of any type (logging's extra=)."""
    core = make_core()
    record = logging.LogRecord(
        "a.library", logging.INFO, __file__, 1, "odd field", None, None
    )
    record.connection = object()
    async with serve_log(core) as served:
        client = await served.connect()
        core.log_queue.handle(record)
        assert await next_line(client) == "odd field"

        write_log(core, "still here")
        assert await next_line(client) == "still here"


@pytest.mark.parametrize("text", ["not JSON", "0", "{}", ""])
async def test_what_a_client_sends_is_ignored(
    text: str, caplog: pytest.LogCaptureFixture
) -> None:
    core = make_core()
    async with serve_log(core) as served:
        client = await served.connect()
        await client.send_str(text)
        await asyncio.sleep(0.1)

        write_log(core, "still connected")
        assert await next_line(client) == "still connected"

    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
