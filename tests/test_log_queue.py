"""The log websocket's queue is an asyncio queue: only its loop touches it (#2183)."""

import asyncio
import json
import logging
import sys
import threading

import pytest

from ledfx.log_queue import LogQueue
from tests.test_utilities.loop_in_thread import loop_running_in_another_thread


def _record(message: str, level: int = logging.INFO) -> logging.LogRecord:
    return logging.LogRecord("ledfx.test", level, __file__, 1, message, None, None)


def test_a_record_logged_off_the_loop_is_queued_on_the_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queued_on_threads: list[int | None] = []
    queued = threading.Event()

    with loop_running_in_another_thread() as running:
        log_queue = LogQueue(running.loop)
        put_nowait = log_queue.queue.put_nowait

        def record_thread(record: logging.LogRecord) -> None:
            queued_on_threads.append(threading.get_ident())
            put_nowait(record)
            queued.set()

        monkeypatch.setattr(log_queue.queue, "put_nowait", record_thread)

        log_queue.handle(_record("from a render thread"))

        assert queued.wait(timeout=5)
        loop_thread_id = running.thread.ident
    assert queued_on_threads == [loop_thread_id]
    assert log_queue.queue.get_nowait().getMessage() == "from a render thread"


async def test_a_full_queue_drops_its_oldest_record() -> None:
    log_queue = LogQueue(asyncio.get_running_loop(), maxsize=3)
    for number in range(4):
        log_queue.handle(_record(f"record {number}"))

    assert log_queue.queue.qsize() == 3
    assert log_queue.queue.get_nowait().getMessage() == "record 1"


async def test_only_info_and_higher_is_queued() -> None:
    log_queue = LogQueue(asyncio.get_running_loop())
    logger = logging.getLogger("ledfx.test.log_queue")
    logger.setLevel(logging.DEBUG)
    logger.addHandler(log_queue)
    try:
        logger.debug("detail")
        logger.info("news")
    finally:
        logger.removeHandler(log_queue)

    assert log_queue.queue.get_nowait().getMessage() == "news"
    assert log_queue.queue.empty()


async def test_the_log_websockets_own_records_are_not_queued() -> None:
    log_queue = LogQueue(asyncio.get_running_loop())
    own_record = logging.LogRecord(
        "ledfx.api.log", logging.INFO, __file__, 1, "Starting log sender", None, None
    )
    log_queue.handle(own_record)

    assert log_queue.queue.empty()


async def test_a_queued_record_can_be_sent_as_json() -> None:
    log_queue = LogQueue(asyncio.get_running_loop())
    try:
        raise ValueError("bad value")
    except ValueError:
        # An argument and an exception json.dumps cannot send.
        failing = logging.LogRecord(
            "ledfx.test",
            logging.ERROR,
            __file__,
            1,
            "%s failed",
            (threading.Lock(),),
            sys.exc_info(),
        )
    log_queue.handle(failing)

    queued = log_queue.queue.get_nowait()
    sent = json.loads(json.dumps(queued.__dict__))
    assert sent["msg"].startswith("<unlocked _thread.lock object")
    assert "ValueError: bad value" in sent["msg"]


def test_a_record_logged_once_the_loop_has_closed_is_dropped() -> None:
    closed_loop = asyncio.new_event_loop()
    log_queue = LogQueue(closed_loop)
    closed_loop.close()

    log_queue.handle(_record("after shutdown"))

    assert log_queue.queue.empty()


def test_a_dropped_hand_off_does_not_log_back_into_the_queue() -> None:
    """call_on_loop logs that it dropped the call to the closed loop. That
    record reaches the root logger's handlers, this one included, and must
    not be handed off in turn."""
    closed_loop = asyncio.new_event_loop()
    log_queue = LogQueue(closed_loop)
    closed_loop.close()
    hand_off_logger = logging.getLogger("ledfx.loop_thread")
    previous_level = hand_off_logger.level
    hand_off_logger.setLevel(logging.DEBUG)
    log_queue.install()
    try:
        log_queue.handle(_record("while the loop closes"))
    finally:
        log_queue.remove()
        hand_off_logger.setLevel(previous_level)

    assert log_queue.queue.empty()


async def test_install_and_remove() -> None:
    log_queue = LogQueue(asyncio.get_running_loop())
    log_queue.install()
    assert log_queue in logging.getLogger().handlers
    log_queue.remove()
    assert log_queue not in logging.getLogger().handlers
