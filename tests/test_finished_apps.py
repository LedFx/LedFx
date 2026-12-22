"""A finished application, and all it holds, can be freed."""

import asyncio
import gc
import weakref
from collections.abc import Awaitable, Callable
from unittest.mock import MagicMock

import pytest
from aiohttp import ClientSession, web, web_app
from aiohttp.test_utils import TestClient, TestServer

from ledfx.configuration.models import LedFxConfig
from ledfx.http_manager import HttpServer, forget_finished_apps


@web.middleware
async def _pass_on(
    request: web.Request,
    handler: Callable[[web.Request], Awaitable[web.StreamResponse]],
) -> web.StreamResponse:
    return await handler(request)


async def _answer(request: web.Request) -> web.Response:
    return web.Response()


async def _served_app() -> weakref.ref[web.Application]:
    """An application with a middleware that answered a request, now closed."""
    app = web.Application(middlewares=[_pass_on])
    app.router.add_get("/", _answer)
    async with TestClient(TestServer(app)) as client:
        assert (await client.get("/")).status == 200
    return weakref.ref(app)


async def test_a_closed_app_is_freed() -> None:
    app = await _served_app()
    gc.collect()
    assert app() is not None, "aiohttp lets go of it: remove forget_finished_apps"
    forget_finished_apps()
    gc.collect()
    assert app() is None


async def _served_core() -> weakref.ref[MagicMock]:
    """The core of a web server that answered a request, now stopped."""
    core = MagicMock(icon=None, loop=asyncio.get_running_loop(), config=LedFxConfig())
    server = HttpServer(core, "127.0.0.1", 0, 0)
    await server.start()
    assert server.runner is not None
    port = server.runner.addresses[0][1]
    async with ClientSession() as client:
        await client.get(f"http://127.0.0.1:{port}/manifest.json")
    await server.stop()
    # aiohttp read the file on a thread of the executor. That thread lets go of
    # the request, and so of the core, only after the answer is already sent.
    await asyncio.get_running_loop().shutdown_default_executor()
    return weakref.ref(core)


async def test_a_stopped_web_server_lets_go_of_its_core() -> None:
    """An in-place restart makes a new core: the one before it must not stay."""
    core = await _served_core()
    gc.collect()
    assert core() is None


async def test_the_web_server_stops_without_aiohttps_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cache is private: an aiohttp without it must not stop a restart."""
    core = MagicMock(icon=None, loop=asyncio.get_running_loop(), config=LedFxConfig())
    server = HttpServer(core, "127.0.0.1", 0, 0)
    await server.start()
    monkeypatch.delattr(web_app, "_cached_build_middleware")
    await server.stop()
