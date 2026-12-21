"""GET /api/config and GET /api/schema with a body that names the keys to
answer with, over real HTTP: the shared handler reads the body first, which a
request made by hand doesn't show."""

from collections.abc import AsyncIterator

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from pydantic import JsonValue

from ledfx.api.config import ConfigEndpoint
from ledfx.api.schema import SchemaEndpoint
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.v1_golden.harness import build_app

Client = TestClient[web.Request, web.Application]


@pytest.fixture
async def client() -> AsyncIterator[Client]:
    core = fake_ledfx({"port": 8889})
    core.hosts = ["192.0.2.2"]
    async with TestClient(
        TestServer(build_app(core, (ConfigEndpoint, SchemaEndpoint)))
    ) as test_client:
        yield test_client


@pytest.mark.parametrize(
    ("wanted", "answer"),
    [
        ("port", {"port": 8889}),
        (["port", "hosts"], {"port": 8889, "hosts": ["192.0.2.2"]}),
        (["port", "no-such-key"], {"port": 8889}),
        # No key is an object or a list, so these name none.
        (["port", {"a": 1}, ["hosts"], None], {"port": 8889}),
    ],
)
async def test_config_answers_with_the_keys_asked_for(
    client: Client, wanted: JsonValue, answer: dict[str, object]
) -> None:
    response = await client.get("/api/config", json=wanted)
    assert response.status == 200
    assert await response.json() == answer


@pytest.mark.parametrize(
    "wanted", ["audio", ["audio"], ["audio", {"a": 1}, ["effects"], None]]
)
async def test_schema_answers_with_the_schemas_asked_for(
    client: Client, wanted: JsonValue
) -> None:
    response = await client.get("/api/schema", json=wanted)
    assert response.status == 200
    assert list(await response.json()) == ["audio"]


@pytest.mark.parametrize("path", ["/api/config", "/api/schema"])
async def test_everything_without_a_body_or_a_known_key(
    client: Client, path: str
) -> None:
    everything = await (await client.get(path)).json()
    assert len(everything) > 5
    assert await (await client.get(path, json="no-such-key")).json() == everything


@pytest.mark.parametrize("path", ["/api/config", "/api/schema"])
async def test_a_body_that_is_not_json_is_refused(client: Client, path: str) -> None:
    response = await client.get(path, data="port")
    assert response.status == 400


async def no_data() -> AsyncIterator[bytes]:
    """A body sent in chunks, without any."""
    for chunk in list[bytes]():
        yield chunk


@pytest.mark.parametrize("path", ["/api/config", "/api/schema"])
async def test_a_chunked_body_without_data_is_refused(
    client: Client, path: str
) -> None:
    """It has no JSON in it, where a request without a body asks for everything."""
    response = await client.get(path, data=no_data())
    assert response.status == 400
