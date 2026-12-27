"""subscribe_log over the websocket."""

import json
import logging
from collections.abc import AsyncIterator

import pytest

from ledfx.api.v2.live.log import MAX_LINES, live
from ledfx.log_queue import LogQueue
from tests.api_v2.live_client import Json, LiveServer, serve_live
from tests.api_v2.test_live_connection import drained, stalled
from tests.test_utilities.waiting import until
from tests.test_utilities.websocket_server import make_core

ROUTERS = [live]


@pytest.fixture
async def server() -> AsyncIterator[LiveServer]:
    core = make_core()
    core.log_queue.install()
    try:
        async with serve_live(core, ROUTERS) as served:
            yield served
    finally:
        core.log_queue.remove()


@pytest.fixture
def logger(monkeypatch: pytest.MonkeyPatch) -> logging.Logger:
    logger = logging.getLogger("ledfx.test.log")
    monkeypatch.setattr(logger, "level", logging.DEBUG)
    return logger


def texts(message: Json) -> list[object]:
    lines = message["lines"]
    assert isinstance(lines, list)
    return [line["text"] for line in lines]


async def test_the_latest_lines_come_first_and_then_each_new_one(
    server: LiveServer, logger: logging.Logger
) -> None:
    logger.info("before")
    client = await server.connect()

    assert (await client.ask("subscribe_log", 7))["type"] == "ok"
    first = await client.receive()
    logger.warning("after %d", 1)
    then = await client.receive()

    assert first["type"] == "log" and first["id"] == 7
    assert texts(first)[-1] == "before"
    assert texts(then) == ["after 1"]


async def test_a_line_says_when_what_and_who(
    server: LiveServer, logger: logging.Logger
) -> None:
    client = await server.connect()
    await client.ask("subscribe_log", 7)
    levels = {
        logging.INFO: "info",
        25: "info",
        logging.WARNING: "warning",
        35: "warning",
        logging.ERROR: "error",
        logging.CRITICAL: "critical",
    }
    for number in levels:
        logger.log(number, "at %d", number)

    lines: list[Json] = []
    while len(lines) < len(levels):
        message = await client.receive()
        assert isinstance(message["lines"], list)
        lines += message["lines"]
    assert [(line["text"], line["level"]) for line in lines] == [
        (f"at {number}", name) for number, name in levels.items()
    ]
    assert {line["source"] for line in lines} == {"ledfx.test.log"}
    assert str(lines[0]["time"]).endswith("Z")


async def test_no_login_of_a_url_is_in_a_line(
    server: LiveServer, logger: logging.Logger
) -> None:
    client = await server.connect()
    await client.ask("subscribe_log", 7)
    try:
        raise ValueError("http://me:hunter2@host/path?token=hunter2")
    except ValueError:
        logger.exception("Could not read http://me:hunter2@host/a?key=hunter2")

    message = await client.receive()
    assert "hunter2" not in json.dumps(message)
    [text] = texts(message)
    assert "Could not read" in str(text) and "Traceback" in str(text)


async def test_a_slow_client_gets_the_newest_lines_together(
    server: LiveServer, logger: logging.Logger
) -> None:
    client = await stalled(server)
    connection = server.connections[-1]
    await client.send("subscribe_log", 7)
    await until(lambda: 7 in connection._open)
    for number in range(MAX_LINES + 3):
        logger.info("line %d", number)
    connection.send_newest(1, b"last")

    received = [json.loads(m) for m in await drained(client) if isinstance(m, str)]
    [log] = [message for message in received if message["type"] == "log"]
    assert texts(log) == [f"line {n}" for n in range(3, MAX_LINES + 3)]
    assert log["missed"] == 3

    logger.info("in time")
    later = await client.receive()
    assert (texts(later), later["missed"]) == (["in time"], 0)


async def test_sending_the_log_logs_nothing(server: LiveServer) -> None:
    """Else each line would make the next."""
    client = await server.connect()
    await client.ask("subscribe_log", 7)
    logging.getLogger("ledfx.test.log").warning("one")
    assert texts(await client.receive()) == ["one"]
    await client.expect_nothing_more()


async def test_a_closed_log_is_no_longer_followed(server: LiveServer) -> None:
    client = await server.connect()
    await client.ask("subscribe_log", 7)
    [connection] = server.connections
    log_queue = connection._ledfx.log_queue
    assert isinstance(log_queue, LogQueue)
    assert len(log_queue._followers) == 1
    await client.socket.close()
    await server.served.finished.wait()
    assert log_queue._followers == []
