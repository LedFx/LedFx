"""Each reader of the log has an asyncio queue: only its loop touches it (#2183)."""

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
    async def read_one(
        log_queue: LogQueue, reading: threading.Event
    ) -> tuple[str, int]:
        with log_queue.reader() as records:
            put_nowait = records.put_nowait
            put_on_threads: list[int] = []

            def record_thread(item: logging.LogRecord) -> None:
                put_on_threads.append(threading.get_ident())
                put_nowait(item)

            monkeypatch.setattr(records, "put_nowait", record_thread)
            reading.set()
            record = await records.get()
        return record.getMessage(), put_on_threads[0]

    with loop_running_in_another_thread() as running:
        log_queue = LogQueue(running.loop)
        reading = threading.Event()
        read = asyncio.run_coroutine_threadsafe(
            read_one(log_queue, reading), running.loop
        )
        assert reading.wait(timeout=5)

        log_queue.handle(_record("from a render thread"))

        assert read.result(timeout=5) == (
            "from a render thread",
            running.thread.ident,
        )


def _waiting(records: asyncio.Queue[logging.LogRecord]) -> list[str]:
    return [records.get_nowait().getMessage() for _ in range(records.qsize())]


async def test_a_slow_reader_loses_only_its_own_oldest_records() -> None:
    log_queue = LogQueue(asyncio.get_running_loop(), maxsize=3)
    with log_queue.reader() as slow, log_queue.reader() as quick:
        read_in_time: list[str] = []
        for number in range(5):
            log_queue.handle(_record(f"record {number}"))
            read_in_time += _waiting(quick)

        assert _waiting(slow) == ["record 2", "record 3", "record 4"]
        assert read_in_time == [f"record {number}" for number in range(5)]


async def test_a_reader_starts_with_the_latest_records() -> None:
    log_queue = LogQueue(asyncio.get_running_loop(), maxsize=3)
    for number in range(4):
        log_queue.handle(_record(f"record {number}"))

    for _ in range(2):  # reading them takes them from nobody else
        with log_queue.reader() as records:
            assert _waiting(records) == ["record 1", "record 2", "record 3"]


async def test_a_reader_can_leave_while_it_waits_for_a_record() -> None:
    log_queue = LogQueue(asyncio.get_running_loop())

    async def read_one() -> None:
        with log_queue.reader() as records:
            await records.get()

    reading = asyncio.create_task(read_one())
    await asyncio.sleep(0)
    reading.cancel()
    await asyncio.gather(reading, return_exceptions=True)
    assert reading.cancelled()
    assert log_queue._readers == set(), "its queue would be filled for ever"

    log_queue.handle(_record("nobody reads"))
    with log_queue.reader() as records:
        assert _waiting(records) == ["nobody reads"]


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

    with log_queue.reader() as records:
        assert _waiting(records) == ["news"]


async def test_the_log_websockets_own_records_are_not_queued() -> None:
    log_queue = LogQueue(asyncio.get_running_loop())
    own_record = logging.LogRecord(
        "ledfx.api.log", logging.INFO, __file__, 1, "Starting log sender", None, None
    )
    log_queue.handle(own_record)

    with log_queue.reader() as records:
        assert records.empty()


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

    with log_queue.reader() as records:
        queued = records.get_nowait()
    sent = json.loads(json.dumps(queued.__dict__))
    assert sent["msg"].startswith("<unlocked _thread.lock object")
    assert "ValueError: bad value" in sent["msg"]


def test_a_record_logged_once_the_loop_has_closed_is_dropped() -> None:
    closed_loop = asyncio.new_event_loop()
    log_queue = LogQueue(closed_loop)
    closed_loop.close()

    log_queue.handle(_record("after shutdown"))

    with log_queue.reader() as records:
        assert records.empty()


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

    with log_queue.reader() as records:
        assert records.empty()


async def test_install_and_remove() -> None:
    log_queue = LogQueue(asyncio.get_running_loop())
    log_queue.install()
    assert log_queue in logging.getLogger().handlers
    log_queue.remove()
    assert log_queue not in logging.getLogger().handlers
