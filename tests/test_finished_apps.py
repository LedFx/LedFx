"""A finished test's application, and all it holds, can be freed."""

import gc
import weakref
from collections.abc import Awaitable, Callable

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from tests.test_utilities.finished_apps import forget_finished_apps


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
