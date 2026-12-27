"""LedFxCore.async_stop keeps the event loop responsive (#2032)."""

import asyncio
import gc
import threading
import time
import weakref
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock, MagicMock

import pytest
from typing_extensions import override

from ledfx.assets import AssetWork
from ledfx.audio_service import AudioService
from ledfx.core import LedFxCore
from ledfx.drawing import Drawing, Drawn
from ledfx.http_manager import HttpServer
from ledfx.log_queue import LogQueue
from ledfx.loop_thread import _tasks_in_flight
from ledfx.power import UPDATE_EXIT_CODE


def _core() -> LedFxCore:
    core = object.__new__(LedFxCore)
    core.loop = MagicMock()
    core.events = MagicMock()
    core.preview_sampler = MagicMock()
    core.drawing = Drawing()
    core._local_players = []
    core.audio_service = MagicMock(spec=AudioService)
    core.http = MagicMock(stop=AsyncMock())
    core.devices = MagicMock(async_shutdown_devices=AsyncMock())
    core.thread_executor = MagicMock()
    core.asset_work = MagicMock(spec=AssetWork)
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


async def test_nothing_is_drawn_once_the_core_has_stopped() -> None:
    """A restart in place makes a new core: the old one draws no more."""
    core = _core()
    core.audio_device_monitor = None
    drew = threading.Event()

    def draw() -> float:
        drew.set()
        return 0.01

    light = Drawn("light", draw)
    core.drawing.add(light)
    assert drew.wait(timeout=10)

    await core.async_stop(4)

    assert not core.drawing.is_drawn(light)
    core.drawing.add(light)
    assert not core.drawing.is_drawn(light)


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


@pytest.mark.parametrize(
    ("exit_code", "is_for_good"),
    [
        pytest.param(2, True, id="ctrl-c"),
        pytest.param(3, True, id="quit"),
        pytest.param(4, False, id="restart"),
        pytest.param(6, False, id="sigterm"),
        pytest.param(UPDATE_EXIT_CODE, False, id="update"),
    ],
)
async def test_the_audio_stream_closes_knowing_whether_ledfx_quits(
    exit_code: int, is_for_good: bool
) -> None:
    """A Sendspin server keeps LedFx's place in its group if not (#3253)."""
    core = _core()
    core.audio_device_monitor = None
    quitting: list[bool] = []
    close = AsyncMock(side_effect=lambda: quitting.append(core.quitting))
    core.audio_service = MagicMock(spec=AudioService, close=close)
    assert not core.quitting

    await core.async_stop(exit_code)

    assert quitting == [is_for_good]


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
    # As the end of a real core does with its own: a thread lets go of its work, and
    # so of the core, a moment after that is done.
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()

    assert [task for task in _tasks_in_flight if task.get_loop() is loop] == []
    stopped_core = weakref.ref(core)
    del core
    gc.collect()
    assert stopped_core() is None


class _ExecutorThatAsksTheLoop(ThreadPoolExecutor):
    """Its work waits for the loop to run a callback, which its shutdown
    queues: the work can finish only if the loop keeps running while the
    executor shuts down."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        super().__init__(max_workers=1)
        self._loop = loop
        self.loop_ran = threading.Event()
        self.saw_loop_run: bool | None = None

    def wait_for_the_loop(self) -> None:
        self.saw_loop_run = self.loop_ran.wait(timeout=2)

    @override
    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        self._loop.call_soon_threadsafe(self.loop_ran.set)
        super().shutdown(wait, cancel_futures=cancel_futures)


async def test_a_cancelled_shutdown_waits_for_the_executor_off_the_loop() -> None:
    """Cancelled while the executor's work is still running, async_stop
    still waits for it without joining on the loop: that work may need the
    loop to finish."""
    core = _core()
    core.audio_device_monitor = None
    loop = MagicMock()
    core.loop = loop
    executor = ThreadPoolExecutor(max_workers=1)
    core.thread_executor = executor
    released_by_the_loop = threading.Event()
    work = executor.submit(released_by_the_loop.wait, 2)
    stopping = asyncio.current_task()
    assert stopping is not None
    running_loop = asyncio.get_running_loop()
    # By then async_stop waits for the executor to shut down.
    running_loop.call_later(0.05, stopping.cancel)
    running_loop.call_later(0.1, released_by_the_loop.set)

    assert await core.async_stop(0) == 0

    assert work.result() is True
    loop.stop.assert_called_once_with()
    stopping.uncancel()


async def test_a_stop_waits_for_the_picture_threads() -> None:
    """A picture still being decoded belongs to a request of this core."""
    core = _core()
    core.audio_device_monitor = None
    loop = MagicMock()
    core.loop = loop
    core.asset_work = AssetWork()
    decoding, decoded = threading.Event(), threading.Event()

    def decode_slowly() -> None:
        decoding.set()
        time.sleep(0.1)
        decoded.set()

    async def ask() -> None:
        await core.asset_work.decode(decode_slowly)

    request = asyncio.create_task(ask())
    # Work that no thread has begun is cancelled with its request.
    async with asyncio.timeout(5):
        while not decoding.is_set():
            await asyncio.sleep(0.01)

    assert await core.async_stop(0) == 0

    assert decoded.is_set()
    # The stop cancels the request, but its thread's work can't be cut short.
    await asyncio.gather(request, return_exceptions=True)


async def test_shutting_down_the_executor_does_not_block_the_loop() -> None:
    core = _core()
    core.audio_device_monitor = None
    loop = MagicMock()
    core.loop = loop
    executor = _ExecutorThatAsksTheLoop(asyncio.get_running_loop())
    core.thread_executor = executor
    executor.submit(executor.wait_for_the_loop)

    assert await core.async_stop(0) == 0

    assert executor.saw_loop_run is True
    loop.stop.assert_called_once_with()  # shutdown order kept: after the executor


async def test_a_stop_before_the_http_server_started_keeps_its_exit_code() -> None:
    # Ctrl-C or SIGTERM during device setup stops LedFx before async_start
    # reaches http.start(); that stop is not an error (#2260).
    core = _core()
    core.audio_device_monitor = None
    core.http = HttpServer(MagicMock(loop=None), "127.0.0.1", 0, 0)

    await core.async_stop(2)

    assert core.exit_code == 2
