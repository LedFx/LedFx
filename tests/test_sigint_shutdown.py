"""SIGINT (Ctrl-C) shuts LedFx down cleanly (#2033)."""

import asyncio
import os
import signal
import subprocess
import sys
import time
from collections.abc import Coroutine, Iterator
from pathlib import Path
from types import FrameType
from typing import TypeVar
from unittest.mock import AsyncMock, MagicMock

import pytest
import requests

from ledfx.core import LedFxCore
from ledfx.log_queue import LogQueue
from ledfx.signal_handlers import InstalledSignalHandler, SignalHandler, restore_all
from tests.test_utilities.consts import PortPicker

# A task or coroutine a test leaves behind is reported as it is freed, in
# whichever test is running then: fail it here instead.
pytestmark = pytest.mark.filterwarnings(
    "error::RuntimeWarning", "error::pytest.PytestUnraisableExceptionWarning"
)

posix_only = pytest.mark.skipif(
    sys.platform == "win32", reason="os.kill(SIGINT) needs a console on Windows"
)


def bare_core() -> LedFxCore:
    core = object.__new__(LedFxCore)
    core.loop = asyncio.new_event_loop()
    core.exit_code = None
    core._stopping = False
    core._sigint_received = False
    return core


def close_loop(loop: asyncio.AbstractEventLoop) -> None:
    """Close a loop a test has run, after finishing what it left behind: a
    task still pending, or one cancelled before its first step, holds a
    coroutine that would be reported as never awaited."""
    # start() stops its loop once more as it returns, which leaves a stop
    # pending that would cut the next run short: use it up first, with a
    # turn that also runs what was queued before the loop stopped.
    loop.call_soon(loop.stop)
    loop.run_forever()
    loop.run_until_complete(cancel_all_tasks())
    loop.close()


async def cancel_all_tasks() -> None:
    leftovers = asyncio.all_tasks() - {asyncio.current_task()}
    for task in leftovers:
        task.cancel()
    await asyncio.gather(*leftovers, return_exceptions=True)


class StopRecorder:
    """Stands in for LedFxCore.async_stop: records each exit code and ends
    the loop, as the real stop does. A stop while one has begun does nothing,
    also as the real one."""

    def __init__(self, core: LedFxCore) -> None:
        self.core = core
        self.exit_codes: list[int] = []

    async def stop(self, exit_code: int) -> None:
        if self.core.stopping:
            return
        self.exit_codes.append(exit_code)
        self.core._stopping = True
        self.core.exit_code = exit_code
        self.core.loop.stop()


@pytest.fixture
def python_ctrl_c() -> Iterator[SignalHandler]:
    """Python's own SIGINT handler (KeyboardInterrupt), whatever the test
    runner set, restored afterwards. Returns it."""
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    yield signal.default_int_handler
    signal.signal(signal.SIGINT, previous)


@posix_only
def test_sigint_stops_the_core_when_a_task_swallows_keyboard_interrupt(
    monkeypatch: pytest.MonkeyPatch, python_ctrl_c: SignalHandler
) -> None:
    # The KeyboardInterrupt from Ctrl-C was raised in whatever code was
    # running, so a task that caught it kept LedFx running.
    core = bare_core()
    recorder = StopRecorder(core)
    swallowed: list[BaseException] = []

    async def start(open_ui: bool, pause_all: bool) -> None:
        try:
            os.kill(os.getpid(), signal.SIGINT)
            await asyncio.sleep(0.1)
        except KeyboardInterrupt as error:  # code that swallows it
            swallowed.append(error)

    monkeypatch.setattr(core, "async_start", start)
    monkeypatch.setattr(core, "async_stop", recorder.stop)
    watchdog = core.loop.call_later(2, core.loop.stop)
    try:
        assert core.start() == 2
        # The handler is LedFx's only while it runs.
        assert signal.getsignal(signal.SIGINT) is python_ctrl_c
    finally:
        watchdog.cancel()
        close_loop(core.loop)
    assert recorder.exit_codes == [2]
    assert swallowed == []


@posix_only
def test_a_second_sigint_while_stopping_exits_at_once(
    monkeypatch: pytest.MonkeyPatch, python_ctrl_c: SignalHandler
) -> None:
    # A shutdown that hangs can still be left with another Ctrl-C.
    core = bare_core()
    stops: list[int] = []

    async def start(open_ui: bool, pause_all: bool) -> None:
        os.kill(os.getpid(), signal.SIGINT)

    async def hanging_stop(exit_code: int) -> None:
        stops.append(exit_code)
        core._stopping = True
        os.kill(os.getpid(), signal.SIGINT)
        await asyncio.sleep(5)

    monkeypatch.setattr(core, "async_start", start)
    monkeypatch.setattr(core, "async_stop", hanging_stop)
    watchdog = core.loop.call_later(2, core.loop.stop)
    try:
        with pytest.raises(KeyboardInterrupt):
            core.start()
        assert signal.getsignal(signal.SIGINT) is python_ctrl_c
    finally:
        watchdog.cancel()
        close_loop(core.loop)
    assert stops == [2]


def stoppable_core() -> LedFxCore:
    """A bare core whose real async_stop runs, against mocks."""
    core = bare_core()
    core.events = MagicMock()
    core.preview_sampler = MagicMock()
    core.audio_device_monitor = None
    core._smtc_now_playing = None
    core._mpris_now_playing = None
    core.http = MagicMock(stop=AsyncMock())
    core.devices = MagicMock(async_shutdown_devices=AsyncMock())
    core.thread_executor = MagicMock()
    core.config_store = MagicMock()
    core.log_queue = MagicMock(spec=LogQueue)
    return core


@posix_only
def test_sigint_interrupts_stop_work_that_blocks_the_loop(
    monkeypatch: pytest.MonkeyPatch, python_ctrl_c: SignalHandler
) -> None:
    # A stop that hangs in blocking work (here the config flush; the
    # executor shutdown waits on running work too) never gives the loop a
    # turn, so a Ctrl-C handled on the loop would wait for it.
    core = stoppable_core()
    flushed: list[str] = []

    def blocking_flush() -> None:
        os.kill(os.getpid(), signal.SIGINT)
        time.sleep(0.5)
        flushed.append("flushed")

    async def start(open_ui: bool, pause_all: bool) -> None:
        core.stop(6)

    core.config_store.flush_sync = blocking_flush
    monkeypatch.setattr(core, "async_start", start)
    watchdog = core.loop.call_later(2, core.loop.stop)
    try:
        with pytest.raises(KeyboardInterrupt):
            core.start()
        assert signal.getsignal(signal.SIGINT) is python_ctrl_c
    finally:
        watchdog.cancel()
        close_loop(core.loop)
    assert flushed == []


_Result = TypeVar("_Result")


class TaskRecorder:
    """A task factory that records how each task the loop creates ends:
    the exception it finished with, or None."""

    def __init__(self) -> None:
        self.exceptions: list[BaseException | None] = []

    def create(
        self,
        loop: asyncio.AbstractEventLoop,
        coroutine: Coroutine[object, object, _Result],
        /,
    ) -> asyncio.Future[_Result]:
        task = asyncio.Task(coroutine, loop=loop)
        task.add_done_callback(self.record)
        return task

    def record(self, task: asyncio.Task[_Result]) -> None:
        self.exceptions.append(None if task.cancelled() else task.exception())


@posix_only
def test_an_interrupted_stop_does_not_end_as_a_task_exception(
    monkeypatch: pytest.MonkeyPatch, python_ctrl_c: SignalHandler
) -> None:
    # The second Ctrl-C interrupts the stop. The interrupt ends the loop's
    # run, and must not stay on the stop's task as an exception nothing
    # retrieves (asyncio logs "Task exception was never retrieved").
    core = stoppable_core()
    recorder = TaskRecorder()
    core.loop.set_task_factory(recorder.create)

    def blocking_flush() -> None:
        os.kill(os.getpid(), signal.SIGINT)

    async def start(open_ui: bool, pause_all: bool) -> None:
        core.stop(6)

    core.config_store.flush_sync = blocking_flush
    monkeypatch.setattr(core, "async_start", start)
    watchdog = core.loop.call_later(2, core.loop.stop)
    try:
        with pytest.raises(KeyboardInterrupt):
            core.start()
        # Done callbacks run on a turn of the loop, which has ended: give it one.
        core.loop.call_soon(core.loop.stop)
        core.loop.run_forever()
        assert recorder.exceptions
        assert [e for e in recorder.exceptions if e is not None] == []
    finally:
        watchdog.cancel()
        close_loop(core.loop)


def hang_the_loop(seconds: float) -> None:
    """What a device read that hangs does on the loop: never yield to it."""
    time.sleep(seconds)


@posix_only
def test_a_second_sigint_interrupts_a_loop_too_blocked_to_stop(
    monkeypatch: pytest.MonkeyPatch, python_ctrl_c: SignalHandler
) -> None:
    # The first Ctrl-C's stop waits for the loop; code that blocks the loop
    # (a device read that hangs) would hold it there for good. The second
    # Ctrl-C interrupts that code, and LedFx stops.
    core = bare_core()
    recorder = StopRecorder(core)
    finished: list[str] = []

    async def blocking_start(open_ui: bool, pause_all: bool) -> None:
        os.kill(os.getpid(), signal.SIGINT)
        os.kill(os.getpid(), signal.SIGINT)
        hang_the_loop(0.5)
        finished.append("finished")

    monkeypatch.setattr(core, "async_start", blocking_start)
    monkeypatch.setattr(core, "async_stop", recorder.stop)
    watchdog = core.loop.call_later(2, core.loop.stop)
    try:
        assert core.start() == 2
    finally:
        watchdog.cancel()
        close_loop(core.loop)
    assert finished == []
    assert set(recorder.exit_codes) == {2}


def test_keyboard_interrupt_without_a_sigint_handler_still_stops(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # No handler could be installed (LedFx runs off the main thread, as
    # under the tray): a KeyboardInterrupt out of the loop still stops it.
    core = bare_core()
    recorder = StopRecorder(core)

    async def start(open_ui: bool, pause_all: bool) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(core, "async_start", start)
    monkeypatch.setattr(core, "async_stop", recorder.stop)
    monkeypatch.setattr(core, "_install_stop_signal_handlers", no_handlers)
    watchdog = core.loop.call_later(2, core.loop.stop)
    try:
        assert core.start() == 2
    finally:
        watchdog.cancel()
        close_loop(core.loop)
    assert recorder.exit_codes == [2]


def no_handlers() -> list[InstalledSignalHandler]:
    """_install_stop_signal_handlers off the main thread."""
    return []


@pytest.mark.parametrize(
    ("signum", "exit_code"), [(signal.SIGTERM, 6), (signal.SIGINT, 2)]
)
def test_without_loop_signal_support_the_signal_module_stops_on_the_loop(
    monkeypatch: pytest.MonkeyPatch, signum: signal.Signals, exit_code: int
) -> None:
    # Windows event loops (ProactorEventLoop) have no add_signal_handler.
    core = object.__new__(LedFxCore)
    core.loop = MagicMock()
    core.loop.add_signal_handler.side_effect = NotImplementedError
    core._stopping = False
    core._sigint_received = False
    installed: dict[int, list[SignalHandler]] = {}

    def previous(signum: int, frame: FrameType | None) -> None:
        pass

    def set_handler(signum: int, handler: SignalHandler) -> SignalHandler:
        installed.setdefault(signum, []).append(handler)
        return signal.SIG_DFL

    def get_handler(signum: int) -> SignalHandler:
        return previous

    monkeypatch.setattr("ledfx.core.signal.signal", set_handler)
    monkeypatch.setattr("ledfx.core.signal.getsignal", get_handler)
    stop = MagicMock()
    monkeypatch.setattr(core, "stop", stop)

    handlers = core._install_stop_signal_handlers()
    handler = installed[signum][0]
    assert callable(handler)
    handler(signum, None)
    # The handler runs on the main thread; the stop runs on the loop.
    (callback,) = core.loop.call_soon_threadsafe.call_args.args
    callback()
    stop.assert_called_once_with(exit_code)

    restore_all(handlers)
    assert installed[signal.SIGTERM][-1] is previous
    assert installed[signal.SIGINT][-1] is previous


@posix_only
@pytest.mark.timeout(120)
def test_sigint_stops_a_running_ledfx(tmp_path: Path) -> None:
    port, port_s = PortPicker.pick_port(), PortPicker.pick_port()
    log_path = tmp_path / "ledfx.log"
    with open(log_path, "wb") as log:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "ledfx",
                "--offline",
                "-p",
                str(port),
                "--port_secure",
                str(port_s),
                "-c",
                str(tmp_path / "config"),
                "-v",
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    try:
        deadline = time.monotonic() + 60
        while True:
            assert proc.poll() is None, log_path.read_text(errors="replace")
            try:
                if requests.get(f"http://127.0.0.1:{port}/api/info", timeout=2).ok:
                    break
            except requests.RequestException:
                pass
            assert time.monotonic() < deadline, "LedFx did not start"
            time.sleep(0.2)

        proc.send_signal(signal.SIGINT)
        returncode = proc.wait(15)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    log_text = log_path.read_text(errors="replace")
    assert "Received SIGINT" in log_text, log_text[-3000:]
    assert "Stopping LedFx" in log_text, log_text[-3000:]
    assert returncode == 0, log_text[-3000:]
