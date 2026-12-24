"""join_clients over the websocket: who is connected, by name."""

import asyncio
import time
from collections.abc import AsyncIterator, Iterator

import pytest

from ledfx.api.v2.core.live_connection import MAX_OPEN_IDS
from ledfx.api.v2.live import close, log
from ledfx.api.v2.live.clients import live
from ledfx.api.v2.models.system import ConnectedClient
from ledfx.api.websocket import WebsocketConnection
from ledfx.events import ClientsUpdatedEvent, Event
from tests.api_v2.live_client import Json, LiveClient, LiveServer, serve_live
from tests.test_utilities.websocket_server import make_core

ROUTERS = [live, close.live, log.live]


@pytest.fixture(autouse=True)
def nobody_else(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(WebsocketConnection, "client_metadata", {})
    yield
    assert WebsocketConnection.client_metadata == {}, "a client stayed in the list"


@pytest.fixture
async def server() -> AsyncIterator[LiveServer]:
    async with serve_live(make_core(), ROUTERS) as served:
        yield served


def names() -> list[str | None]:
    return [client.name for client in ConnectedClient.all()]


def problem(answer: Json) -> tuple[object, object]:
    """The status of a refusal, and the key of its sentence."""
    assert answer["type"] == "error"
    refused = answer["problem"]
    assert isinstance(refused, dict)
    message = refused["message"]
    return refused["status"], message and message["key"]


async def join(
    client: LiveClient, name: str | None, id: int = 1, client_type: str = "display"
) -> Json:
    return await client.ask("join_clients", id, name=name, client_type=client_type)


def join_v1(server: LiveServer, name: str) -> WebsocketConnection:
    """A client of v1's websocket that says its name."""
    connection = WebsocketConnection(server.connections[0]._ledfx)
    connection.uid = "client-of-v1"
    connection.set_client_info_handler(
        {"id": 1, "data": {"name": name, "type": "mobile"}}
    )
    return connection


async def test_a_client_that_joins_is_listed_until_it_goes(server: LiveServer) -> None:
    before = time.time()
    client = await server.connect()
    assert ConnectedClient.all() == []

    assert (await join(client, " Kitchen tablet "))["type"] == "ok"

    [listed] = ConnectedClient.all()
    assert listed.id == server.connections[0].client_id
    assert (listed.name, listed.client_type) == ("Kitchen tablet", "display")
    assert (listed.ip, listed.device_id) == ("127.0.0.1", None)
    assert listed.connected_at is not None
    assert before - 1 <= listed.connected_at.timestamp() <= time.time()
    transport = server.served.transport
    assert transport is not None
    transport.abort()  # it vanishes, with no close
    await asyncio.wait_for(server.served.finished.wait(), timeout=5)
    assert ConnectedClient.all() == []


async def test_a_client_can_leave_and_stay_connected(server: LiveServer) -> None:
    client = await server.connect()
    await join(client, "Tablet")
    assert (await client.ask("close", 1))["type"] == "ok"
    assert names() == []
    assert (await join(client, "Tablet", id=2))["type"] == "ok"


async def test_a_client_without_a_name_gets_the_one_v1_would_give(
    server: LiveServer,
) -> None:
    client = await server.connect()
    await join(client, None)
    assert names() == [f"Client-{server.connections[0].client_id[:8]}"]


async def test_two_clients_that_want_one_name_at_once(server: LiveServer) -> None:
    clients = [await server.connect() for _ in range(5)]
    answers = await asyncio.gather(*(join(client, "Tablet") for client in clients))

    assert sorted(str(answer["type"]) for answer in answers) == ["error"] * 4 + ["ok"]
    refused = [answer for answer in answers if answer["type"] == "error"]
    assert {problem(answer) for answer in refused} == {(409, "client_name_in_use")}
    assert names() == ["Tablet"]


async def test_the_clients_of_both_websockets_share_the_names(
    server: LiveServer,
) -> None:
    client = await server.connect()
    await join(client, "Tablet")
    of_v1 = join_v1(server, "Tablet")
    assert names() == ["Tablet", "Tablet (2)"]

    other = await server.connect()
    assert problem(await join(other, "Tablet (2)")) == (409, "client_name_in_use")

    del WebsocketConnection.client_metadata[of_v1.uid]
    assert (await join(other, "Tablet (2)"))["type"] == "ok"


async def test_a_client_changes_its_name_with_the_same_id(server: LiveServer) -> None:
    client, other = await server.connect(), await server.connect()
    await join(other, "Taken")
    await join(client, "Tablet")
    assert (await join(client, "Tablet", client_type="mobile"))["type"] == "ok"
    assert [c.client_type for c in ConnectedClient.all()] == ["display", "mobile"]
    assert (await join(client, "Phone"))["type"] == "ok"
    assert names() == ["Taken", "Phone"]

    assert problem(await join(client, "Taken")) == (409, "client_name_in_use")
    assert names() == ["Taken", "Phone"]
    await client.ask("close", 1)
    assert names() == ["Taken"]


async def test_a_connection_joins_once(server: LiveServer) -> None:
    client = await server.connect()
    await join(client, "Tablet", id=1)
    assert problem(await join(client, "Phone", id=2)) == (409, "client_joined_already")
    assert names() == ["Tablet"]


async def test_a_join_that_is_one_id_too_many_leaves_nobody(server: LiveServer) -> None:
    client = await server.connect()
    for id in range(MAX_OPEN_IDS):
        assert (await client.ask("subscribe_log", id))["type"] == "ok"
    assert problem(await join(client, "Tablet", id=MAX_OPEN_IDS))[0] == 409
    assert names() == []


@pytest.mark.parametrize("name", ["", "   ", "x" * 65, "two\nlines", "\x1b[2J", 5])
async def test_a_bad_name_is_refused(server: LiveServer, name: object) -> None:
    client = await server.connect()
    answer = await client.ask("join_clients", 1, name=name, client_type="display")
    assert problem(answer)[0] == 422
    assert names() == []


async def test_whoever_watches_hears_that_the_clients_change(
    server: LiveServer,
) -> None:
    client = await server.connect()
    heard: list[ClientsUpdatedEvent] = []
    server.connections[0]._ledfx.events.add_listener(
        heard.append, Event.CLIENTS_UPDATED
    )
    await join(client, "Tablet")
    await client.expect_nothing_more()
    assert len(heard) == 1
    await client.ask("close", 1)
    await client.expect_nothing_more()
    assert len(heard) == 2
