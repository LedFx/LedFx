"""GET /api/v2/websocket: who may open it, and subscribe_changes over it."""

import asyncio
from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest
from aiohttp import WSServerHandshakeError, web
from aiohttp.test_utils import TestClient

from ledfx.api.v2.core.live import LiveMessages, discover_live_routers
from ledfx.configuration.fields import VirtualIdStr
from ledfx.events import (
    AudioDeviceListChangedEvent,
    BaseConfigUpdateEvent,
    LedFxShutdownEvent,
    Resource,
    ResourceChangedEvent,
    VirtualPauseEvent,
    VirtualRemovedEvent,
)
from tests.api_v2.live_client import LiveClient, greeted
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import deliver_events

Client = TestClient[web.Request, web.Application]
PATH = "/api/v2/websocket"


@pytest.fixture
async def v2_ledfx() -> MagicMock:
    ledfx = fake_ledfx()
    deliver_events(ledfx)
    return ledfx


@pytest.fixture
async def live(v2_client: Client, v2_ledfx: MagicMock) -> AsyncIterator[LiveClient]:
    client = await greeted(await v2_client.ws_connect(PATH))
    yield client
    v2_ledfx.events.fire_event(LedFxShutdownEvent())


def test_the_built_in_messages_are_found() -> None:
    types = {
        handler.message_type
        for handler in LiveMessages(discover_live_routers()).handlers
    }
    assert types >= {"close", "subscribe_changes"}


@pytest.mark.parametrize(
    "origin",
    ["http://127.0.0.1:8888", "http://10.1.2.3:8888", "http://ledfx.local:8888"],
)
async def test_a_page_on_the_home_network_connects(
    v2_client: Client, origin: str
) -> None:
    socket = await v2_client.ws_connect(PATH, headers={"Origin": origin})
    await greeted(socket)
    await socket.close()


@pytest.mark.parametrize(
    "headers",
    [{"Origin": "https://evil.example"}, {"Host": "evil.example"}],
    ids=["origin", "host"],
)
async def test_another_site_is_refused_with_a_problem(
    v2_client: Client, headers: dict[str, str]
) -> None:
    with pytest.raises(WSServerHandshakeError) as refused:
        await v2_client.ws_connect(PATH, headers=headers)
    assert refused.value.status == 403
    response = await v2_client.get(PATH, headers=headers)
    assert response.content_type == "application/problem+json"


async def test_a_plain_get_is_a_problem(v2_client: Client) -> None:
    response = await v2_client.get(PATH)
    assert response.status == 400
    assert response.content_type == "application/problem+json"


async def test_no_client_is_taken_while_ledfx_stops(
    v2_client: Client, v2_ledfx: MagicMock
) -> None:
    v2_ledfx.stopping = True
    with pytest.raises(WSServerHandshakeError) as refused:
        await v2_client.ws_connect(PATH)
    assert refused.value.status == 503


async def test_messages_are_not_compressed(v2_client: Client) -> None:
    socket = await v2_client.ws_connect(PATH, compress=15)
    assert socket.compress == 0
    await socket.close()


async def test_a_subscriber_hears_which_resources_change(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    assert await live.ask("subscribe_changes", 5) == {
        "type": "ok",
        "id": 5,
        "fps": None,
    }

    v2_ledfx.events.fire_event(VirtualPauseEvent("strip", True))
    v2_ledfx.events.fire_event(VirtualPauseEvent("strip", False))
    v2_ledfx.events.fire_event(ResourceChangedEvent(Resource.PRESET, "single_color"))
    v2_ledfx.events.fire_event(VirtualRemovedEvent(VirtualIdStr("old")))
    v2_ledfx.events.fire_event(AudioDeviceListChangedEvent())

    # All fired before the writer ran, so they come together, each once.
    assert await live.receive() == {
        "type": "changes",
        "id": 5,
        "changes": [
            {"resource": "virtual", "id": "strip", "change": "changed"},
            {"resource": "preset", "id": "single_color", "change": "changed"},
            {"resource": "virtual", "id": "old", "change": "removed"},
            {"resource": "audio_device", "id": None, "change": "changed"},
        ],
    }


async def test_a_subscriber_hears_only_of_the_resources_it_names(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    await live.ask("subscribe_changes", 5, resources=["config", "preset"])

    v2_ledfx.events.fire_event(VirtualPauseEvent("strip", True))
    v2_ledfx.events.fire_event(ResourceChangedEvent(Resource.SCENE, "disco"))
    v2_ledfx.events.fire_event(BaseConfigUpdateEvent({}))

    changes = await live.receive()
    assert changes["changes"] == [
        {"resource": "config", "id": None, "change": "changed"}
    ]
    await live.expect_nothing_more()


@pytest.mark.parametrize("resources", [[], ["lamp"], "virtual", [1]])
async def test_a_resource_ledfx_does_not_know_is_refused(
    live: LiveClient, v2_ledfx: MagicMock, resources: object
) -> None:
    listening = dict(v2_ledfx.events._listeners)
    answer = await live.ask("subscribe_changes", 5, resources=resources)
    problem = answer["problem"]
    assert isinstance(problem, dict)
    assert problem["status"] == 422
    assert problem["errors"][0]["loc"][0] == "resources"
    assert v2_ledfx.events._listeners == listening


async def test_two_subscriptions_and_two_clients_each_hear_a_change(
    v2_client: Client, live: LiveClient, v2_ledfx: MagicMock
) -> None:
    other = await greeted(await v2_client.ws_connect(PATH))
    await live.ask("subscribe_changes", 1)
    await live.ask("subscribe_changes", 2, resources=["virtual"])
    await other.ask("subscribe_changes", 1)

    v2_ledfx.events.fire_event(VirtualPauseEvent("strip", True))

    assert [(await live.receive())["id"], (await live.receive())["id"]] == [1, 2]
    assert (await other.receive())["id"] == 1


async def test_what_is_worked_out_is_watched_while_a_client_listens(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    watch = v2_ledfx.derived_changes.watch
    await live.ask("subscribe_changes", 5, resources=["scene"])
    watch.assert_called_once_with({Resource.SCENE})
    watch.return_value.assert_not_called()
    await live.ask("close", 5)
    watch.return_value.assert_called_once_with()


async def test_a_closed_subscription_hears_nothing(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    listening = dict(v2_ledfx.events._listeners)
    await live.ask("subscribe_changes", 5)
    v2_ledfx.events.fire_event(VirtualPauseEvent("strip", True))
    await live.receive()
    await live.ask("close", 5)
    v2_ledfx.events.fire_event(VirtualPauseEvent("strip", False))
    await asyncio.sleep(0)
    await live.expect_nothing_more()
    assert v2_ledfx.events._listeners == listening


async def test_the_route_is_not_in_the_openapi_document(v2_client: Client) -> None:
    document = await (await v2_client.get("/api/v2/openapi.json")).json()
    assert PATH not in document["paths"]
