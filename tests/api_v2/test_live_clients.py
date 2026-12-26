"""The clients over the websocket: who is connected, and what they tell each other."""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.api.v2.core.live_connection import MAX_OPEN_IDS
from ledfx.api.v2.live import clients, close, log
from ledfx.api.v2.live.clients import MAX_WAITING_MESSAGES, live
from ledfx.api.v2.models.live import MessageFromClient
from ledfx.api.v2.models.system import ConnectedClient
from ledfx.api.websocket import WebsocketConnection
from ledfx.events import ClientBroadcastEvent, ClientsUpdatedEvent, Event
from tests.api_v2.live_client import Json, LiveClient, LiveServer, serve_live
from tests.api_v2.test_live_connection import drained, stalled
from tests.test_utilities.waiting import until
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
    assert listed.ip == "127.0.0.1"
    assert listed.connected_at is not None
    # A datetime is rounded to the microsecond, maybe upwards.
    assert before - 1 <= listed.connected_at.timestamp() <= time.time() + 1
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


EVERYONE: Json = {"mode": "all"}


async def joined(server: LiveServer, name: str, client_type: str) -> LiveClient:
    client = await server.connect()
    assert (await join(client, name, client_type=client_type))["type"] == "ok"
    return client


async def tell(client: LiveClient, to: Json, payload: Json, id: int = 9) -> Json:
    return await client.ask(
        "send_client_message", id, topic="custom", to=to, payload=payload
    )


async def payloads(client: LiveClient) -> list[object]:
    """What the client is told next."""
    message = await client.receive()
    assert (message["type"], message["id"], message["missed"]) == (
        "client_messages",
        1,
        0,
    )
    messages = message["messages"]
    assert isinstance(messages, list)
    return [each["payload"] for each in messages]


async def test_a_message_says_who_sent_it(server: LiveServer) -> None:
    tablet = await joined(server, "Tablet", "controller")
    wall = await joined(server, "Wall", "display")

    answer = await tablet.ask(
        "send_client_message",
        9,
        topic="scene_sync",
        to=EVERYONE,
        payload={"scene": "Sunset", "steps": [1, None, {"a": True}]},
    )

    assert answer["type"] == "ok"
    assert await wall.receive() == {
        "type": "client_messages",
        "id": 1,
        "messages": [
            {
                "sender": {
                    "id": server.connections[0].client_id,
                    "name": "Tablet",
                    "client_type": "controller",
                },
                "topic": "scene_sync",
                "payload": {"scene": "Sunset", "steps": [1, None, {"a": True}]},
            }
        ],
        "missed": 0,
    }
    await tablet.expect_nothing_more()  # it is one of the others to nobody but itself


@pytest.mark.parametrize(
    ("to", "hear"),
    [
        ({"mode": "all"}, {"Wall", "Phone"}),
        ({"mode": "type", "client_type": "display"}, {"Tablet", "Wall"}),
        ({"mode": "names", "names": ["Phone", "Nobody"]}, {"Phone"}),
        ({"mode": "names", "names": ["Tablet"]}, {"Tablet"}),
    ],
    ids=["all", "type", "names", "itself"],
)
async def test_who_hears_a_message(
    server: LiveServer, to: Json, hear: set[str]
) -> None:
    clients = {
        "Tablet": await joined(server, "Tablet", "display"),
        "Wall": await joined(server, "Wall", "display"),
        "Phone": await joined(server, "Phone", "mobile"),
    }
    stranger = await server.connect()  # it didn't join
    assert (await tell(clients["Tablet"], to, {"n": 1}))["type"] == "ok"

    for name in hear:
        assert await payloads(clients[name]) == [{"n": 1}]
    for client in [stranger, *clients.values()]:
        await client.expect_nothing_more()


async def test_a_message_to_ids(server: LiveServer) -> None:
    tablet = await joined(server, "Tablet", "display")
    wall = await joined(server, "Wall", "display")
    phone = await joined(server, "Phone", "display")
    to: Json = {"mode": "ids", "client_ids": [server.connections[1].client_id, "gone"]}
    assert (await tell(tablet, to, {}))["type"] == "ok"
    assert await payloads(wall) == [{}]
    await phone.expect_nothing_more()


async def test_a_client_that_is_listed_twice_gets_a_message_once(
    server: LiveServer,
) -> None:
    tablet = await joined(server, "Tablet", "display")
    wall = await joined(server, "Wall", "display")
    sent: list[ClientBroadcastEvent] = []
    server.connections[0]._ledfx.events.add_listener(
        sent.append, Event.CLIENT_BROADCAST
    )
    wall_id = server.connections[1].client_id
    twice: list[Json] = [
        {"mode": "ids", "client_ids": [wall_id, wall_id]},
        {"mode": "names", "names": ["Wall", "Wall"]},
    ]
    for to in twice:
        assert (await tell(tablet, to, {"n": 1}))["type"] == "ok"
        assert await payloads(wall) == [{"n": 1}]
    assert [event.target_uuids for event in sent] == [[wall_id], [wall_id]]
    await wall.expect_nothing_more()


async def test_a_message_for_nobody_is_refused(server: LiveServer) -> None:
    tablet = await joined(server, "Tablet", "display")
    assert problem(await tell(tablet, EVERYONE, {})) == (409, "no_client_for_message")


async def test_a_client_is_reached_by_its_name_as_it_is_listed(
    server: LiveServer,
) -> None:
    tablet = await joined(server, "Tablet", "display")
    other = join_v1(server, " Wall ")
    try:
        for name, status in ((" Wall ", "ok"), ("Wall", "error")):
            to: Json = {"mode": "names", "names": [name]}
            assert (await tell(tablet, to, {}))["type"] == status
    finally:
        del WebsocketConnection.client_metadata[other.uid]


async def test_a_message_is_built_once_for_all_that_get_it(
    server: LiveServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    build = MagicMock(wraps=MessageFromClient)
    monkeypatch.setattr(clients, "MessageFromClient", build)
    tablet = await joined(server, "Tablet", "controller")
    walls = [await joined(server, f"Wall {n}", "display") for n in range(5)]
    for number in range(2):
        assert (await tell(tablet, EVERYONE, {"n": number}))["type"] == "ok"
        for wall in walls:
            assert await payloads(wall) == [{"n": number}]
    assert build.call_count == 2


async def test_a_client_joins_before_it_sends(server: LiveServer) -> None:
    await joined(server, "Wall", "display")
    stranger = await server.connect()
    assert problem(await tell(stranger, EVERYONE, {})) == (409, "client_not_joined")


async def test_a_payload_has_at_most_2_kb(server: LiveServer) -> None:
    """As a browser writes JSON: with no spaces between its parts."""
    tablet = await joined(server, "Tablet", "display")
    wall = await joined(server, "Wall", "display")
    numbers = list(range(500))
    around = len(json.dumps({"n": numbers, "text": ""}, separators=(",", ":")))
    fits: Json = {"n": numbers, "text": "x" * (2048 - around)}
    assert (await tell(tablet, EVERYONE, fits))["type"] == "ok"
    assert await payloads(wall) == [fits]

    # Two bytes for each of these.
    too_large: Json = {"n": numbers, "text": "\u00e9" * ((2048 - around) // 2 + 1)}
    refused = await tell(tablet, EVERYONE, too_large)
    assert problem(refused) == (413, "client_message_too_large")
    await wall.expect_nothing_more()


@pytest.mark.parametrize(
    "wrong",
    [
        {"payload": [1]},
        {"topic": "gossip"},
        {"to": {"mode": "names"}},
        {"to": {"mode": "names", "names": []}},
        {"to": {"mode": "all", "names": ["Wall"]}},
        {"to": {"mode": "nobody"}},
        {"sender": "Wall"},
    ],
    ids=str,
)
async def test_a_message_that_is_not_right_reaches_nobody(
    server: LiveServer, wrong: Json
) -> None:
    tablet = await joined(server, "Tablet", "display")
    wall = await joined(server, "Wall", "display")
    message: Json = {"topic": "custom", "to": EVERYONE, "payload": {}}
    answer = await tablet.ask("send_client_message", 9, **{**message, **wrong})
    assert problem(answer)[0] == 422
    await wall.expect_nothing_more()


async def test_a_client_that_left_hears_nothing_more(server: LiveServer) -> None:
    tablet = await joined(server, "Tablet", "display")
    wall = await joined(server, "Wall", "display")
    phone = await joined(server, "Phone", "display")
    await wall.ask("close", 1)
    assert (await tell(tablet, EVERYONE, {"n": 1}))["type"] == "ok"
    assert await payloads(phone) == [{"n": 1}]
    await wall.expect_nothing_more()


async def test_a_client_with_a_new_name_hears_a_message_once(
    server: LiveServer,
) -> None:
    tablet = await joined(server, "Tablet", "display")
    wall = await joined(server, "Wall", "display")
    await join(wall, "Ceiling")
    await tell(tablet, {"mode": "names", "names": ["Ceiling"]}, {"n": 1})
    assert await payloads(wall) == [{"n": 1}]
    await wall.expect_nothing_more()


async def test_a_slow_client_misses_the_oldest_and_holds_up_nobody(
    server: LiveServer,
) -> None:
    tablet = await joined(server, "Tablet", "display")
    slow = await stalled(server)
    connection = server.connections[-1]
    await slow.send("join_clients", 1, name="Slow", client_type="display")
    await until(lambda: "Slow" in names())
    phone = await joined(server, "Phone", "display")

    for number in range(MAX_WAITING_MESSAGES + 3):
        assert (await tell(tablet, EVERYONE, {"n": number}))["type"] == "ok"
        assert await payloads(phone) == [{"n": number}]

    connection.send_newest(5, b"last")
    received = [json.loads(m) for m in await drained(slow) if isinstance(m, str)]
    [told] = [message for message in received if message["type"] == "client_messages"]
    assert told["missed"] == 3
    assert [m["payload"]["n"] for m in told["messages"]] == list(
        range(3, MAX_WAITING_MESSAGES + 3)
    )


async def test_what_waits_for_a_client_comes_after_it_changed_its_name(
    server: LiveServer,
) -> None:
    tablet = await joined(server, "Tablet", "display")
    slow = await stalled(server)
    connection = server.connections[-1]
    await slow.send("join_clients", 1, name="Slow", client_type="display")
    await until(lambda: "Slow" in names())
    assert (await tell(tablet, EVERYONE, {"n": 1}))["type"] == "ok"
    await slow.send("join_clients", 1, name="Wall", client_type="display")
    await until(lambda: "Wall" in names())
    assert (await tell(tablet, EVERYONE, {"n": 2}))["type"] == "ok"

    connection.send_newest(5, b"last")
    received = [json.loads(m) for m in await drained(slow) if isinstance(m, str)]
    [told] = [message for message in received if message["type"] == "client_messages"]
    assert [m["payload"]["n"] for m in told["messages"]] == [1, 2]


async def test_the_clients_of_both_websockets_reach_each_other(
    server: LiveServer,
) -> None:
    tablet = await joined(server, "Tablet", "controller")
    old = join_v1(server, "Old page")
    heard: list[ClientBroadcastEvent] = []
    old._ledfx.events.add_listener(heard.append, Event.CLIENT_BROADCAST)
    try:
        to: Json = {"mode": "names", "names": ["Old page"]}
        assert (await tell(tablet, to, {"n": 1}))["type"] == "ok"
        [event] = heard
        assert event.to_dict() | {"broadcast_id": "?"} == {
            "event_type": "client_broadcast",
            "broadcast_type": "custom",
            "broadcast_id": "?",
            "sender_uuid": server.connections[0].client_id,
            "sender_name": "Tablet",
            "sender_type": "controller",
            "target_uuids": [old.uid],
            "payload": {"n": 1},
        }

        old.broadcast_handler(
            {
                "id": 2,
                "data": {
                    "broadcast_type": "scene_sync",
                    "target": {"mode": "uuids", "uuids": [event.sender_uuid]},
                    "payload": {"n": 2},
                },
            }
        )
        answer = await tablet.receive()
        assert isinstance(answer["messages"], list)
        [message] = answer["messages"]
        assert message == {
            "sender": {"id": old.uid, "name": "Old page", "client_type": "mobile"},
            "topic": "scene_sync",
            "payload": {"n": 2},
        }
    finally:
        del WebsocketConnection.client_metadata[old.uid]
