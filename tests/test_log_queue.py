"""The log websocket's queue is an asyncio queue: only its loop touches it (#2183)."""

import asyncio
import logging
import threading
from unittest.mock import AsyncMock, MagicMock

import pytest

from ledfx.core import LedFxCore
from ledfx.utils import RollingQueueHandler
from tests.test_utilities.loop_in_thread import loop_running_in_another_thread


def _core_with_log_queue(loop: asyncio.AbstractEventLoop) -> LedFxCore:
    """A core with only what setup_logqueue and async_stop use."""
    core = object.__new__(LedFxCore)
    core.loop = loop
    core.setup_logqueue()
    return core


def _log_queue_handler() -> RollingQueueHandler:
    handlers = [
        h for h in logging.getLogger().handlers if isinstance(h, RollingQueueHandler)
    ]
    assert len(handlers) == 1
    return handlers[0]


def _info_record(message: str) -> logging.LogRecord:
    return logging.LogRecord(
        "ledfx.test", logging.INFO, __file__, 1, message, None, None
    )


def test_a_record_logged_off_the_loop_is_queued_on_the_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queued_on_threads: list[int | None] = []
    queued = threading.Event()

    with loop_running_in_another_thread() as running:
        core = _core_with_log_queue(running.loop)
        handler = _log_queue_handler()
        try:
            put_nowait = core.logqueue.put_nowait

            def record_thread(record: logging.LogRecord) -> None:
                queued_on_threads.append(threading.get_ident())
                put_nowait(record)
                queued.set()

            monkeypatch.setattr(core.logqueue, "put_nowait", record_thread)

            handler.handle(_info_record("from a render thread"))

            assert queued.wait(timeout=5)
            loop_thread_id = running.thread.ident
        finally:
            logging.getLogger().removeHandler(handler)
    assert queued_on_threads == [loop_thread_id]
    assert core.logqueue.get_nowait().getMessage() == "from a render thread"


async def test_a_full_queue_drops_its_oldest_record() -> None:
    core = _core_with_log_queue(asyncio.get_running_loop())
    handler = _log_queue_handler()
    try:
        for number in range(core.logqueue.maxsize + 1):
            handler.handle(_info_record(f"record {number}"))
    finally:
        logging.getLogger().removeHandler(handler)

    assert core.logqueue.qsize() == core.logqueue.maxsize
    assert core.logqueue.get_nowait().getMessage() == "record 1"


def test_a_record_logged_once_the_loop_has_closed_is_dropped() -> None:
    closed_loop = asyncio.new_event_loop()
    core = _core_with_log_queue(closed_loop)
    handler = _log_queue_handler()
    closed_loop.close()
    try:
        handler.handle(_info_record("after shutdown"))
    finally:
        logging.getLogger().removeHandler(handler)

    assert core.logqueue.empty()


def test_logging_inside_the_hand_off_does_not_recurse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The loop closes while a record is handed to it: call_on_loop logs
    that it dropped the call. With no filter on the handler, that record
    comes back to the handler, which must drop it rather than recurse."""
    loop = asyncio.new_event_loop()
    queue: asyncio.Queue[logging.LogRecord] = asyncio.Queue()
    handler = RollingQueueHandler(queue, loop)

    def close_meanwhile(*args: object) -> None:
        loop.close()
        raise RuntimeError("Event loop is closed")

    monkeypatch.setattr(loop, "call_soon_threadsafe", close_meanwhile)
    root_logger = logging.getLogger()
    root_logger.addHandler(handler)
    hand_off_logger = logging.getLogger("ledfx.loop_thread")
    previous_level = hand_off_logger.level
    hand_off_logger.setLevel(logging.DEBUG)
    try:
        handler.handle(_info_record("while the loop closes"))
    finally:
        hand_off_logger.setLevel(previous_level)
        root_logger.removeHandler(handler)

    assert queue.empty()


async def test_stopping_removes_the_log_handler() -> None:
    core = _core_with_log_queue(MagicMock())
    handler = _log_queue_handler()
    core.events = MagicMock()
    core.preview_sampler = MagicMock()
    core.audio_device_monitor = None
    core._smtc_now_playing = None
    core._mpris_now_playing = None
    core.http = MagicMock(stop=AsyncMock())
    core.devices = MagicMock(async_shutdown_devices=AsyncMock())
    core.thread_executor = MagicMock()
    core.exit_code = None
    core.config_store = MagicMock()
    try:
        await core.async_stop(4)

        assert handler not in logging.getLogger().handlers
    finally:
        logging.getLogger().removeHandler(handler)
