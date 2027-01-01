"""Shared fixtures for the v2 API tests."""

import traceback
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from pydantic_core import ErrorDetails

from ledfx.api.origin_policy import origin_middleware
from ledfx.api.v2 import mount_v2
from ledfx.api.v2.core import problem
from ledfx.api.v2.core import router as router_module
from ledfx.api.v2.core.binding import LEDFX_KEY, bind
from ledfx.api.v2.core.problem import problem_for, problem_response
from ledfx.api.v2.core.router import Router
from ledfx.errors import FieldError, field_error
from ledfx.translations import ENGLISH, TRANSLATIONS
from tests.test_utilities.boundary_scan import SRC_DIR
from tests.test_utilities.fake_ledfx import fake_ledfx

Client = TestClient[web.Request, web.Application]
ServeRoutes = Callable[[Router], Awaitable[Client]]
ServeCore = Callable[[MagicMock], Awaitable[Client]]


@pytest.fixture(autouse=True)
def every_type_says_what_is_wrong(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A ValueError of one of LedFx's validators needs a key (BadValue): it is the
    type of the error, which clients may go by. Of value_error they learn nothing.
    And the catalogue has the English of each type, for translators."""
    without_key: list[str] = []
    untranslatable: set[str] = set()

    def noted(error: ErrorDetails) -> FieldError:
        found = field_error(error)
        raised = error.get("ctx", {}).get("error")
        if found.type == "value_error" and isinstance(raised, ValueError):
            place = traceback.extract_tb(raised.__traceback__)[-1]
            if Path(place.filename).is_relative_to(SRC_DIR):
                without_key.append(f"{place.filename}:{place.lineno}: {raised}")
        elif found.type not in TRANSLATIONS.texts(ENGLISH):
            untranslatable.add(found.type)
        return found

    monkeypatch.setattr(problem, "field_error", noted)
    yield
    assert not without_key
    assert not untranslatable, "add them to OF_PYDANTIC in tests/catalogue.py"


@web.middleware
async def _problems(
    request: web.Request,
    handler: Callable[[web.Request], Awaitable[web.StreamResponse]],
) -> web.StreamResponse:
    try:
        return await handler(request)
    except web.HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - a stand-in for the v2 middleware
        return problem_response(problem_for(exc, "req-test"))


@pytest.fixture
async def serve_routes() -> AsyncIterator[ServeRoutes]:
    """Serve one router's bound routes at their bare paths (no /api/v2, no
    mount_v2), with errors turned into Problems."""
    clients: list[Client] = []

    async def serve(router: Router) -> Client:
        app = web.Application(client_max_size=5 * 1024 * 1024)
        app.middlewares.append(_problems)
        app[LEDFX_KEY] = fake_ledfx()
        for spec in router.routes:
            app.router.add_route(spec.method, spec.path, bind(spec).__call__)
        client = Client(TestServer(app))
        await client.start_server()
        clients.append(client)
        return client

    yield serve
    for client in clients:
        await client.close()


@pytest.fixture
def v2_ledfx() -> MagicMock:
    """The core behind v2_client. Override it in a test module to seed state."""
    return fake_ledfx()


@pytest.fixture(autouse=True)
def _record_for_a_moment(monkeypatch: pytest.MonkeyPatch) -> None:
    """A support package takes no 10 seconds in a test."""
    monkeypatch.setattr("ledfx.api.v2.recording.RECORD_FOR_S", 0.01)


@pytest.fixture
def v2_routers() -> list[Router]:
    """Extra routers v2_client mounts as extensions. Override to add some."""
    return []


@pytest.fixture
async def v2_client(
    v2_ledfx: MagicMock, v2_routers: list[Router], monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Client]:
    """The real v2 mount (built-in routes + v2_routers) on a bare app, with
    the same body limit and origin middleware as HttpServer."""
    monkeypatch.setattr(router_module, "_EXTENSIONS", list(v2_routers))
    async with Client(TestServer(_v2_app(v2_ledfx))) as client:
        yield client


@pytest.fixture
async def serve_core() -> AsyncIterator[ServeCore]:
    """Serve the real v2 mount over another core, as v2_client does: LedFx
    after a restart, say."""
    clients: list[Client] = []

    async def serve(core: MagicMock) -> Client:
        client = Client(TestServer(_v2_app(core)))
        clients.append(client)
        await client.start_server()
        return client

    yield serve
    for client in clients:
        await client.close()


def _v2_app(core: MagicMock) -> web.Application:
    app = web.Application(
        client_max_size=5 * 1024 * 1024, middlewares=[origin_middleware(core)]
    )
    mount_v2(app, core)
    return app
