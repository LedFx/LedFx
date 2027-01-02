"""One connection of the v2 websocket: its answers, its lanes and its end."""

import asyncio
import json
import logging
import struct
from itertools import pairwise
from typing import Literal, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import WSCloseCode, WSMsgType, web

from ledfx.api.v2.core import live_connection
from ledfx.api.v2.core.live import LiveRouter
from ledfx.api.v2.core.live_connection import MAX_OPEN_IDS, MAX_WAITING, Connection
from ledfx.api.v2.live import close
from ledfx.api.v2.models.live import (
    BinaryHeader,
    BinaryMessage,
    ClientMessage,
    Ok,
    ResourceNotice,
    ServerMessage,
)
from ledfx.errors import NotFound
from ledfx.events import Resource, ResourceChange
from tests.api_v2.live_client import (
    Json,
    LiveClient,
    LiveServer,
    serve_live,
)
from tests.test_utilities.logged import logged
from tests.test_utilities.waiting import until
from tests.test_utilities.websocket_server import (
    fill_send_buffer,
    make_core,
    stop,
)

live = LiveRouter(tag="toys")


class Listen(ClientMessage):
    """Opens a stream that does nothing until the test sends on it."""

    type: Literal["listen"]


class ListenToNothing(ClientMessage):
    type: Literal["listen_to_nothing"]


class Say(ClientMessage):
    """Opens nothing."""

    type: Literal["say"]


class ListenAndSay(ClientMessage):
    """Opens a stream that starts at once."""

    type: Literal["listen_and_say"]
    fail: bool = False


class Take(ClientMessage):
    """Opens a stream that the client fills."""

    type: Literal["take"]
    fail: bool = False


class Crash(ClientMessage):
    type: Literal["crash"]


class Said(ServerMessage):
    type: Literal["said"] = "said"
    word: str


@pytest.fixture(autouse=True)
def closed() -> list[int]:
    """The ids whose stream was closed, in order."""
    CLOSED.clear()
    TAKEN.clear()
    return CLOSED


CLOSED: list[int] = []


@live.on()
def listen(message: Listen, connection: Connection) -> Ok:
    connection.on_close(lambda: CLOSED.append(message.id))
    return Ok(id=message.id)


PIECE = BinaryMessage(
    kind=200,
    name="Piece",
    summary="Something.",
    data="bytes.",
    data_type="uint8",
    values_per_cell=1,
)
TAKEN: list[bytes] = []


@live.on(takes=[PIECE])
def take(message: Take, connection: Connection) -> Ok:
    def keep(header: BinaryHeader, piece: bytes) -> None:
        data = bytes(PIECE.data_of(piece))
        if data == b"bad":
            raise NotFound("Thing", "gone")
        TAKEN.append(data)

    connection.on_binary(PIECE, keep)
    connection.on_close(lambda: CLOSED.append(message.id))
    if message.fail:
        raise NotFound("Thing", "gone")
    return Ok(id=message.id)


@live.on()
def listen_to_nothing(message: ListenToNothing, connection: Connection) -> Ok:
    connection.on_close(lambda: CLOSED.append(message.id))
    raise NotFound("Thing", "gone")


@live.on()
def listen_and_say(message: ListenAndSay, connection: Connection) -> Ok:
    connection.on_close(lambda: None)
    connection.send_changes(message.id, [notice("first")])
    connection.send_newest(message.id, b"first")
    if message.fail:
        raise NotFound("Thing", "gone")
    return Ok(id=message.id)


@live.on()
def say(message: Say) -> None:
    return None


@live.on()
def crash(message: Crash) -> Ok:
    raise RuntimeError("secret path")


ROUTERS = [live, close.live]


def notice(id: str | None, change: ResourceChange = "changed") -> ResourceNotice:
    return ResourceNotice(resource=Resource.VIRTUAL, id=id, change=change)


async def test_hello_comes_first_and_names_the_client() -> None:
    core = make_core()
    async with serve_live(core, ROUTERS) as server:
        first = LiveClient(await server.served.connect())
        second = LiveClient(await server.served.connect())
        hello, other = await first.receive(), await second.receive()

    assert hello["type"] == "hello"
    assert hello["api_version"] == "2.0.0"
    assert hello["client_id"] and hello["client_id"] != other["client_id"]


async def test_a_message_that_opens_something_is_answered_once() -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        assert await client.ask("listen", 7) == {"type": "ok", "id": 7, "fps": None}
        await client.expect_nothing_more()


async def test_a_handler_without_an_answer_says_nothing() -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        await client.send("say", 7)
        await client.expect_nothing_more()


@pytest.mark.parametrize(
    ("text", "id", "status"),
    [
        ("{", None, 400),
        ("[1]", None, 422),
        ('{"type": "listen"}', None, 422),
        ('{"type": "from_a_later_version", "id": 3}', 3, 422),
        ('{"type": "listen", "id": 3, "extra": 1}', 3, 422),
        ('{"type": "listen", "id": true}', None, 422),
        ('{"type": "listen", "id": 4294967296}', None, 422),
        ('{"type": "listen_to_nothing", "id": 3}', 3, 404),
        pytest.param("[" * 60_000, None, 400, id="nested too deep"),
        pytest.param("[" * 100_000, None, 413, id="nested too deep and too large"),
    ],
)
@pytest.mark.usefixtures("collects_no_garbage")
async def test_a_message_ledfx_refuses_leaves_the_connection_open(
    text: str, id: int | None, status: int
) -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        await client.socket.send_str(text)
        answer = await client.receive()
        assert (answer["type"], answer["id"]) == ("error", id)
        problem = answer["problem"]
        assert isinstance(problem, dict)
        assert problem["status"] == status
        assert await client.ask("listen", 9) == {"type": "ok", "id": 9, "fps": None}


async def test_a_binary_message_that_belongs_to_nothing_is_refused() -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        await client.socket.send_bytes(b"\x11\x00")
        answer = await client.receive()
        assert (answer["type"], answer["id"]) == ("error", None)
        assert await client.ask("listen", 9) == {"type": "ok", "id": 9, "fps": None}


async def test_an_id_with_half_an_emoji_is_sent() -> None:
    """v1 stores such an id, which UTF-8 can't hold."""
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        server.connections[0].send_changes(1, [notice("half \ud83d")])
        [change] = cast(list[Json], (await client.receive())["changes"])
        assert change["id"] == "half \ud83d"

        server.connections[0].send(Said(word="half \ud83d"))
        assert (await client.receive())["word"] == "half \ud83d"


async def test_an_error_of_ledfx_itself_closes_with_1011(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        server.connections[0].send_newest(1, cast(bytes, ["neither"]))
        await client.socket.receive(timeout=5)
        assert client.socket.close_code == WSCloseCode.INTERNAL_ERROR
    assert len(logged(caplog, "ledfx.api.v2.core.live_connection", logging.ERROR)) == 1


async def test_an_error_while_reading_closes_with_1011_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(live_connection, "_id_in", MagicMock(side_effect=TypeError))
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        await client.socket.send_str("not JSON")
        await client.socket.receive(timeout=5)
        assert client.socket.close_code == WSCloseCode.INTERNAL_ERROR


async def test_a_client_that_went_is_no_error_of_ledfx(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    gone = AsyncMock(side_effect=ConnectionResetError)
    monkeypatch.setattr(web.WebSocketResponse, "send_bytes", gone)
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        server.connections[0].send_newest(1, b"a frame")
        await client.socket.receive(timeout=5)
        assert client.socket.close_code == WSCloseCode.OK
    assert logged(caplog, "ledfx.api.v2.core.live_connection", logging.ERROR) == []


async def test_a_client_that_vanished_is_noticed(
    monkeypatch: pytest.MonkeyPatch, closed: list[int]
) -> None:
    monkeypatch.setattr(live_connection, "PING_SECONDS", 0.2)
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        await client.ask("listen", 1)
        # It answers a ping only while it receives.
        await until(lambda: closed == [1])


async def test_a_crash_is_logged_and_not_told(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        answer = await client.ask("crash", 1)
    problem = answer["problem"]
    assert isinstance(problem, dict)
    assert problem["status"] == 500
    assert "secret path" not in json.dumps(answer)
    assert "secret path" in caplog.text
    assert str(problem["instance"]) in caplog.text


async def test_close_ends_what_the_id_names(closed: list[int]) -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        await client.ask("listen", 1)
        await client.ask("listen", 2)
        assert await client.ask("close", 1) == {"type": "ok", "id": 1, "fps": None}
        assert closed == [1]
        # Nothing is open under it any more; closing it again is no error.
        assert await client.ask("close", 1) == {"type": "ok", "id": 1, "fps": None}
        assert closed == [1]


async def test_an_id_used_again_replaces_what_it_named(closed: list[int]) -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        await client.ask("listen", 1)
        assert await client.ask("listen", 1) == {"type": "ok", "id": 1, "fps": None}
        assert closed == [1]
        await client.ask("close", 1)
        assert closed == [1, 1]


async def test_a_refused_message_leaves_what_its_id_named(closed: list[int]) -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        await client.ask("listen", 1)
        assert (await client.ask("listen_to_nothing", 1))["type"] == "error"
        assert closed == [1]  # what the refused message had opened itself
        await client.ask("close", 1)
        assert closed == [1, 1]


async def test_a_connection_holds_at_most_256_ids(closed: list[int]) -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        for id in range(MAX_OPEN_IDS):
            assert (await client.ask("listen", id))["type"] == "ok"
        answer = await client.ask("listen", MAX_OPEN_IDS)
        problem = answer["problem"]
        assert isinstance(problem, dict)
        assert problem["status"] == 409
        assert closed == [MAX_OPEN_IDS]
        assert (await client.ask("listen", 0))["type"] == "ok"  # replaces
        assert (await client.ask("close", 1))["type"] == "ok"
        assert (await client.ask("listen", MAX_OPEN_IDS))["type"] == "ok"


async def test_a_burst_of_messages_is_answered_in_full() -> None:
    """More answers than may wait: LedFx reads on only as they are sent."""
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        for _ in range(4 * MAX_WAITING):
            await client.send("listen", 1)
        for _ in range(4 * MAX_WAITING):
            assert (await client.receive())["type"] == "ok"


async def test_a_client_that_goes_leaves_nothing_open(closed: list[int]) -> None:
    core = make_core()
    async with serve_live(core, ROUTERS) as server:
        client = await server.connect()
        await client.ask("listen", 1)
        await client.ask("listen", 2)
        transport = server.served.transport
        assert transport is not None
        transport.abort()  # it vanishes, with no close
        await asyncio.wait_for(server.served.finished.wait(), timeout=5)
    assert sorted(closed) == [1, 2]
    assert core.events._listeners == {}


async def stalled(server: LiveServer) -> LiveClient:
    """A client that takes nothing more, and LedFx's writer waiting for it."""
    client = await server.connect()
    transport = server.served.transport
    assert transport is not None
    await fill_send_buffer(transport)
    connection = server.connections[-1]
    connection.send_newest(0, b"x" * 100_000)
    await asyncio.sleep(0.1)
    return client


async def drained(client: LiveClient) -> list[str | bytes]:
    """What a stalled client finds once it reads on, without the filling."""
    received: list[str | bytes] = []
    while True:
        message = await client.socket.receive(timeout=5)
        if message.type is WSMsgType.TEXT and message.data.startswith("x"):
            continue
        assert message.type in (WSMsgType.TEXT, WSMsgType.BINARY), message
        received.append(message.data)
        if message.data == b"last":
            return received


async def test_a_slow_client_gets_each_change_once() -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await stalled(server)
        connection = server.connections[-1]
        for number in range(1000):
            connection.send_changes(7, [notice(f"light {number % 3}")])
        connection.send_changes(7, [notice("light 1", "removed"), notice(None)])
        connection.send_newest(1, b"last")
        texts = [m for m in await drained(client) if isinstance(m, str)]

    assert [json.loads(text) for text in texts] == [
        {
            "type": "changes",
            "id": 7,
            "changes": [
                {"resource": "virtual", "id": "light 0", "change": "changed"},
                {"resource": "virtual", "id": "light 1", "change": "removed"},
                {"resource": "virtual", "id": "light 2", "change": "changed"},
                {"resource": "virtual", "id": None, "change": "changed"},
            ],
        }
    ]


async def test_a_thing_that_changes_all_the_time_is_told_now_and_then(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Somebody drags a slider. Each notice has the client read the light again."""
    monkeypatch.setattr(live_connection, "SAME_CHANGE_AFTER_S", 0.2)

    def told(text: str) -> list[tuple[str, str]]:
        return [(one["id"], one["change"]) for one in json.loads(text)["changes"]]

    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        connection = server.connections[-1]
        connection.send_changes(7, [notice("dragged")])
        assert told(await client.socket.receive_str()) == [("dragged", "changed")]
        first = asyncio.get_running_loop().time()

        for _ in range(3):
            connection.send_changes(7, [notice("dragged")])
            await asyncio.sleep(0)
        connection.send_changes(7, [notice("another")])
        assert told(await client.socket.receive_str()) == [("another", "changed")]
        # The last one comes too, but later.
        assert told(await client.socket.receive_str(timeout=5)) == [
            ("dragged", "changed")
        ]
        assert asyncio.get_running_loop().time() - first > 0.15

        # That it is gone doesn't wait.
        connection.send_changes(7, [notice("dragged", "removed")])
        connection.send_newest(1, b"last")
        assert told(await client.socket.receive_str()) == [("dragged", "removed")]


@pytest.mark.parametrize("meanwhile", ["nothing", "frames", "answers", "other changes"])
async def test_a_second_change_is_told_soon(meanwhile: str) -> None:
    """Somebody changes a light in another window just after the first change."""
    loop = asyncio.get_running_loop()
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        connection = server.connections[-1]

        async def keep_busy() -> None:
            while True:
                if meanwhile == "frames":
                    connection.send_newest(1, b"x" * 10_000)
                elif meanwhile == "answers":
                    connection.send(Said(word="x"))
                elif meanwhile == "other changes":
                    connection.send_changes(7, [notice("other"), notice(None)])
                    connection.send_changes(8, [notice("light")])
                await asyncio.sleep(0.002)

        async def told() -> float:
            while True:
                message = await client.socket.receive(timeout=5)
                if message.type is WSMsgType.TEXT:
                    text = json.loads(message.data)
                    if text.get("id") == 7 and "light" in {
                        one["id"] for one in text["changes"]
                    }:
                        return loop.time()

        busy = asyncio.create_task(keep_busy())
        connection.send_changes(7, [notice("light")])
        first = await told()
        await asyncio.sleep(0.1)
        connection.send_changes(7, [notice("light")])
        waited = await told() - first
        busy.cancel()

    assert 0.2 < waited < 1  # no more than 0.25 on a computer that isn't busy


async def test_subscriptions_of_a_slow_client_take_turns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What one of them hears of changes again while each message goes out."""
    monkeypatch.setattr(live_connection, "SAME_CHANGE_AFTER_S", 0.0)
    send_str = web.WebSocketResponse.send_str

    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        connection = server.connections[-1]

        async def send_slowly(socket: web.WebSocketResponse, data: str) -> None:
            connection.send_changes(7, [notice("dragged")])
            await asyncio.sleep(0.01)
            await send_str(socket, data)

        monkeypatch.setattr(web.WebSocketResponse, "send_str", send_slowly)
        connection.send_changes(7, [notice("dragged")])
        connection.send_changes(8, [notice("another")])
        told = [json.loads(await client.socket.receive_str())["id"] for _ in range(3)]

    assert told == [7, 8, 7]


async def test_an_id_used_again_hears_of_a_change_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(live_connection, "SAME_CHANGE_AFTER_S", 60.0)
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        connection = server.connections[-1]
        for _ in range(2):
            await client.ask("listen", 7)
            connection.send_changes(7, [notice("light")])
            told = json.loads(await client.socket.receive_str(timeout=5))
            assert [one["id"] for one in told["changes"]] == ["light"]
        await client.ask("close", 7)
        assert connection._changes == {}


def test_a_notice_is_due_when_its_timer_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    """A timer ends up to one step of the clock early: 15.6 ms on Windows."""
    monkeypatch.setattr(live_connection, "CLOCK_STEP_S", 0.0156)
    waiting = live_connection.WaitingNotices()
    waiting.add([notice("light")])
    assert waiting.take(10.0) == [notice("light")]
    waiting.add([notice("light")])
    due = waiting.next_at()
    assert due == pytest.approx(10.25)
    assert waiting.take(due - 0.02) == []
    assert waiting.take(due - 0.015) == [notice("light")]
    assert waiting.next_at() is None


async def test_a_slow_client_gets_the_newest_of_each_stream() -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await stalled(server)
        connection = server.connections[-1]
        for number in range(100):
            connection.send_newest(1, b"one %d" % number)
            connection.send_newest(2, b"two %d" % number)
        connection.send_newest(3, b"last")
        received = await drained(client)

    assert received[1:] == [b"one 99", b"two 99", b"last"]


async def test_answers_go_before_changes_and_changes_before_frames() -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await stalled(server)
        connection = server.connections[-1]
        connection.send_newest(1, b"last")
        connection.send_changes(7, [notice("a")])
        connection.send(Said(word="first"))
        kinds = [
            json.loads(m)["type"] if isinstance(m, str) else m
            for m in await drained(client)
        ]

    assert kinds[1:] == ["said", "changes", b"last"]


async def test_what_waits_for_a_closed_id_is_not_sent(closed: list[int]) -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        await client.ask("listen", 7)
        transport = server.served.transport
        assert transport is not None
        await fill_send_buffer(transport)
        connection = server.connections[-1]
        connection.send_newest(0, b"x" * 100_000)
        await asyncio.sleep(0.1)
        connection.send_newest(7, b"stale")
        connection.send_changes(7, [notice("stale")])
        await client.send("close", 7)
        await until(lambda: closed == [7])
        connection.send_newest(1, b"last")
        received = await drained(client)

    assert received[1:] == ['{"type":"ok","id":7,"fps":null}', b"last"]


async def test_a_client_too_slow_for_its_messages_is_told_to_come_back() -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await stalled(server)
        connection = server.connections[-1]
        for number in range(MAX_WAITING + 1):
            connection.send(Said(word=str(number)))
        closed_with = await client.socket.receive(timeout=5)
        while closed_with.type in (WSMsgType.TEXT, WSMsgType.BINARY):
            closed_with = await client.socket.receive(timeout=5)
        await asyncio.wait_for(server.served.finished.wait(), timeout=5)

    assert closed_with.data == WSCloseCode.TRY_AGAIN_LATER


async def test_a_client_that_takes_not_even_the_close_is_dropped(
    monkeypatch: pytest.MonkeyPatch, closed: list[int]
) -> None:
    monkeypatch.setattr(live_connection, "CLOSE_SECONDS", 0.2)
    async with serve_live(make_core(), ROUTERS) as server:
        await stalled(server)
        connection = server.connections[-1]
        transport = server.served.transport
        assert transport is not None
        for number in range(MAX_WAITING + 1):
            connection.send(Said(word=str(number)))
        await asyncio.wait_for(server.served.finished.wait(), timeout=5)
        assert transport.get_write_buffer_size() == 0
    assert server.served.cancelled == 0


async def test_a_stop_drops_a_client_that_was_already_being_closed(
    closed: list[int],
) -> None:
    async with serve_live(core := make_core(), ROUTERS) as server:
        await stalled(server)
        connection = server.connections[-1]
        for number in range(MAX_WAITING + 1):
            connection.send(Said(word=str(number)))
        await asyncio.sleep(0.1)  # LedFx waits for it to take the close
        assert not server.served.finished.is_set()
        stop(core)
        # Not CLOSE_SECONDS, which holds while LedFx runs.
        await asyncio.wait_for(server.served.finished.wait(), timeout=4)
    assert core.events._listeners == {}


async def test_nothing_is_sent_after_the_end() -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        connection = server.connections[-1]
        await client.socket.close()
        await asyncio.wait_for(server.served.finished.wait(), timeout=5)
        for number in range(MAX_WAITING + 1):
            connection.send(Said(word=str(number)))
        connection.send_changes(1, [notice("a")])
        connection.send_newest(1, b"frame")


async def test_a_message_over_1_mb_ends_the_connection() -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        # Only the header, which says how long the message is: LedFx does not
        # wait for the rest.
        final_binary_frame, masked, eight_byte_length = 0x82, 0x80, 127
        header = struct.pack(
            "!BBQL", final_binary_frame, masked | eight_byte_length, 2**20 + 1, 0
        )
        with client.socket.get_extra_info("socket").dup() as below_the_websocket:
            below_the_websocket.sendall(header)
        ended = await client.socket.receive(timeout=5)
    assert ended.data == WSCloseCode.MESSAGE_TOO_BIG


async def test_ledfx_stops_and_its_clients_are_told_to_come_back(
    closed: list[int],
) -> None:
    core = make_core()
    async with serve_live(core, ROUTERS) as server:
        client = await server.connect()
        await client.ask("listen", 1)
        stop(core)
        ended = await client.socket.receive(timeout=5)
        await asyncio.wait_for(server.served.finished.wait(), timeout=5)
    assert ended.data == WSCloseCode.SERVICE_RESTART
    assert closed == [1]
    assert core.events._listeners == {}


async def test_after_a_restart_in_place_clients_come_back(closed: list[int]) -> None:
    before, after = make_core(), make_core()
    async with serve_live(before, ROUTERS) as server:
        client = await server.connect()
        await client.ask("listen", 1)
        stop(before)
        await client.socket.receive(timeout=5)
    async with serve_live(after, ROUTERS) as server:
        client = await server.connect()
        assert (await client.ask("listen", 1))["type"] == "ok"
        await client.expect_nothing_more()
        assert closed == [1]  # the old one's


async def test_a_stalled_client_does_not_hold_up_the_stop() -> None:
    core = make_core()
    async with serve_live(core, ROUTERS) as server:
        await stalled(server)
        stop(core)
        await asyncio.wait_for(server.served.finished.wait(), timeout=4)


async def test_a_handler_can_start_its_stream_at_once() -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        for _ in range(2):  # also in the place of another
            assert (await client.ask("listen_and_say", 7))["type"] == "ok"
            assert (await client.receive())["type"] == "changes"
            assert (await client.socket.receive(timeout=5)).data == b"first"


async def test_a_refused_message_leaves_what_waits_for_its_id() -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await stalled(server)
        connection = server.connections[-1]
        connection.send_changes(7, [notice("old")])
        connection.send_newest(7, b"old")
        await client.send("listen_and_say", 7, fail=True)
        await until(lambda: len(connection._ordered) > 0)
        connection.send_newest(1, b"last")
        received = await drained(client)

    assert json.loads(received[1])["type"] == "error"
    [change] = json.loads(received[2])["changes"]
    assert change["id"] == "old"
    assert received[3:] == [b"old", b"last"]


async def test_nothing_that_a_refused_message_began_is_sent() -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        answer = await client.ask("listen_and_say", 7, fail=True)
        assert answer["type"] == "error"
        await client.expect_nothing_more()


async def test_text_can_be_made_when_its_turn_comes() -> None:
    words: list[str] = []
    async with serve_live(make_core(), ROUTERS) as server:
        client = await stalled(server)
        connection = server.connections[-1]
        for word in ("one", "two"):
            words.append(word)
            connection.send_newest(7, lambda: " ".join(words))
        connection.send_newest(1, b"last")
        received = await drained(client)

    assert received[1:] == ["one two", b"last"]


async def test_the_rest_of_ledfx_has_its_turn_between_two_messages() -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        closed_at_each_turn: list[int] = []

        async def other_work() -> None:
            while len(CLOSED) < 50:
                await asyncio.sleep(0)
                closed_at_each_turn.append(len(CLOSED))

        work = asyncio.create_task(other_work())
        for _ in range(51):  # all with one id: each closes the one before
            await client.send("listen", 1)
        await asyncio.wait_for(work, timeout=5)
        steps = [b - a for a, b in pairwise([0, *closed_at_each_turn])]
        assert max(steps) == 1


def piece(id: int, data: bytes) -> bytes:
    return PIECE.pack(id, 1, len(data), data)


async def test_binary_messages_go_to_the_stream_with_their_id() -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        await client.ask("take", 1)
        await client.socket.send_bytes(piece(1, b"one"))
        await client.expect_nothing_more()
        await client.ask("listen", 2)  # which takes none
        for id in (2, 3):
            await client.socket.send_bytes(piece(id, b"other"))
        assert await refusal(client) == (2, "binary_message_not_expected")
        await client.expect_nothing_more()  # one a second
    assert TAKEN == [b"one"]


async def test_a_stream_takes_nothing_once_it_has_ended(closed: list[int]) -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        await client.ask("take", 1)
        await client.ask("close", 1)
        await client.socket.send_bytes(piece(1, b"late"))
        assert await refusal(client) == (1, "binary_message_not_expected")
    assert closed == [1]
    assert TAKEN == []


async def test_a_refused_message_leaves_the_stream_that_has_its_id() -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        await client.ask("take", 1)
        assert (await client.ask("take", 1, fail=True))["type"] == "error"
        await client.socket.send_bytes(piece(1, b"one"))
        await client.expect_nothing_more()
    assert TAKEN == [b"one"]


async def test_a_stream_of_good_and_bad_messages_is_no_stream_of_errors() -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        await client.ask("take", 1)
        await client.ask("take", 2)
        for _ in range(50):
            for id in (1, 2):
                await client.socket.send_bytes(piece(id, b"bad"))
                await client.socket.send_bytes(piece(id, b"good"))
        # Each stream has its own.
        assert await refusal(client) == (1, "thing_missing_no_key")
        assert await refusal(client) == (2, "thing_missing_no_key")
        await client.expect_nothing_more()
    assert TAKEN == [b"good"] * 100


async def test_a_binary_message_without_a_header_is_refused() -> None:
    async with serve_live(make_core(), ROUTERS) as server:
        client = await server.connect()
        await client.ask("take", 0)
        await client.socket.send_bytes(b"\xc8" + bytes(10))
        assert await refusal(client) == (None, "binary_message_not_expected")
    assert TAKEN == []


async def refusal(client: LiveClient) -> tuple[object, object]:
    """The id of the refusal that comes next, and the key of its sentence."""
    answer = await client.receive()
    assert answer["type"] == "error", answer
    problem = answer["problem"]
    assert isinstance(problem, dict)
    message = problem["message"]
    return answer["id"], message["key"] if message else "thing_missing_no_key"
