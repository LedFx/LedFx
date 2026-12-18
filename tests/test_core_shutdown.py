"""LedFxCore.async_stop keeps the event loop responsive (#2032)."""

import asyncio
import gc
import threading
import weakref
from unittest.mock import AsyncMock, MagicMock

from ledfx.core import LedFxCore
from ledfx.log_queue import LogQueue
from ledfx.loop_thread import _tasks_in_flight


def _core() -> LedFxCore:
    core = object.__new__(LedFxCore)
    core.loop = MagicMock()
    core.events = MagicMock()
    core.preview_sampler = MagicMock()
    core._smtc_now_playing = None
    core._mpris_now_playing = None
    core.http = MagicMock(stop=AsyncMock())
    core.devices = MagicMock(async_shutdown_devices=AsyncMock())
    core.thread_executor = MagicMock()
    core.exit_code = None
    core.config_store = MagicMock()
    core.log_queue = MagicMock(spec=LogQueue)
    return core


async def test_stopping_removes_the_log_queue_handler() -> None:
    core = _core()
    core.audio_device_monitor = None
    log_queue = MagicMock(spec=LogQueue)
    core.log_queue = log_queue

    await core.async_stop(4)

    log_queue.remove.assert_called_once_with()


class _SlowMonitor:
    """Blocks in stop() until the event loop runs a callback, or 2 s pass."""

    def __init__(self) -> None:
        self.loop_ran = threading.Event()
        self.saw_loop_run: bool | None = None

    def stop(self) -> None:
        self.saw_loop_run = self.loop_ran.wait(timeout=2)


async def test_stopping_the_audio_monitor_does_not_block_the_loop() -> None:
    core = _core()
    http_stop = AsyncMock()
    core.http = MagicMock(stop=http_stop)
    monitor = _SlowMonitor()
    core.audio_device_monitor = monitor
    # Run on the loop while stop() is waiting: only possible off the loop.
    asyncio.get_running_loop().call_later(0.05, monitor.loop_ran.set)

    await core.async_stop(0)

    assert monitor.saw_loop_run is True
    http_stop.assert_awaited_once_with()


async def test_a_failing_audio_monitor_stop_is_a_warning() -> None:
    core = _core()
    http_stop = AsyncMock()
    core.http = MagicMock(stop=http_stop)
    monitor = MagicMock()
    monitor.stop.side_effect = RuntimeError("boom")
    core.audio_device_monitor = monitor

    await core.async_stop(0)

    monitor.stop.assert_called_once_with()
    http_stop.assert_awaited_once_with()
    assert core.exit_code == 0


async def test_a_cancelled_shutdown_still_finishes_and_returns_the_exit_code() -> None:
    """A BaseException such as CancelledError must not cut shutdown short."""
    core = _core()
    core.audio_device_monitor = None
    events = MagicMock()
    events.fire_event.side_effect = asyncio.CancelledError()
    core.events = events
    config_store = MagicMock()
    core.config_store = config_store
    thread_executor = MagicMock()
    core.thread_executor = thread_executor
    loop = MagicMock()
    core.loop = loop

    assert await core.async_stop(3) == 3

    config_store.flush_sync.assert_called_once_with()
    thread_executor.shutdown.assert_called_once_with()
    loop.stop.assert_called_once_with()
    assert core.exit_code == 3


def test_a_stopped_core_is_not_kept_alive_by_its_shutdown_task() -> None:
    """An in-process restart stops the old core's loop and builds a new
    core. async_stop stops the loop that runs it, so nothing may hold its
    finished task, and with it the old core, after the loop has stopped."""
    core = _core()
    core.audio_device_monitor = None
    loop = asyncio.new_event_loop()
    core.loop = loop

    core.stop(4)
    loop.run_forever()
    loop.close()

    assert [task for task in _tasks_in_flight if task.get_loop() is loop] == []
    stopped_core = weakref.ref(core)
    del core
    gc.collect()
    assert stopped_core() is None
