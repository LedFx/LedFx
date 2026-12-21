import asyncio
import contextvars
import gc
import inspect
import logging
import threading
from collections.abc import Awaitable, Callable
from typing import TypeVarTuple
from unittest.mock import MagicMock

import pytest
from typing_extensions import override

from ledfx.events import Event, Events, LedFxShutdownEvent
from ledfx.loop_thread import (
    Generation,
    GenerationTicket,
    _tasks_in_flight,
    apply_if_current,
    assert_loop_thread,
    call_on_loop,
    on_loop_thread,
    raise_off_the_loop,
    start_on_loop,
)
from tests.test_utilities.loop_in_thread import loop_running_in_another_thread

_Args = TypeVarTuple("_Args")


def test_assert_loop_thread_raises_off_the_running_loop() -> None:
    with (
        loop_running_in_another_thread() as running,
        pytest.raises(RuntimeError, match="event loop thread"),
    ):
        assert_loop_thread(running.loop)


async def test_assert_loop_thread_raises_on_another_running_loop() -> None:
    # The caller runs a loop of its own (as the Sendspin thread does).
    with (
        loop_running_in_another_thread() as running,
        pytest.raises(RuntimeError, match="event loop thread"),
    ):
        assert_loop_thread(running.loop)


def loop_only_method(loop: asyncio.AbstractEventLoop) -> str:
    assert_loop_thread(loop)
    return "done"


def test_for_users_a_call_off_the_loop_is_logged_once_and_goes_on(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("ledfx.loop_thread._raises", False)
    monkeypatch.setattr("ledfx.loop_thread._places_reported", set())
    with loop_running_in_another_thread() as running:
        answers = [loop_only_method(running.loop) for _ in range(3)]
        first_place = [record.message for record in caplog.records]
        answers.append(loop_only_method(running.loop))

    assert answers == ["done"] * 4
    assert len(first_place) == 1
    assert "loop_only_method" in first_place[0]
    assert threading.current_thread().name in first_place[0]
    assert len(caplog.records) == 2, "another place is logged too"
    stack = caplog.records[0].stack_info
    assert stack is not None
    assert "test_for_users_a_call_off_the_loop" in stack


def other_loop_only_method(loop: asyncio.AbstractEventLoop) -> None:
    assert_loop_thread(loop)


def test_each_method_called_from_one_line_is_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """All that an executor or a Thread runs is called from the same line."""
    monkeypatch.setattr("ledfx.loop_thread._raises", False)
    monkeypatch.setattr("ledfx.loop_thread._places_reported", set())
    with loop_running_in_another_thread() as running:
        for method in (loop_only_method, other_loop_only_method):
            method(running.loop)

    named = [record.message.split()[0] for record in caplog.records]
    assert named == ["loop_only_method", "other_loop_only_method"]


class FirstManager:
    def create_from_config(self, loop: asyncio.AbstractEventLoop) -> None:
        assert_loop_thread(loop)


class SecondManager:
    def create_from_config(self, loop: asyncio.AbstractEventLoop) -> None:
        assert_loop_thread(loop)


def test_methods_of_the_same_name_are_logged_apart(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("ledfx.loop_thread._raises", False)
    monkeypatch.setattr("ledfx.loop_thread._places_reported", set())
    with loop_running_in_another_thread() as running:
        for manager in (FirstManager(), SecondManager(), FirstManager()):
            manager.create_from_config(running.loop)

    named = [record.message.split()[0] for record in caplog.records]
    assert named == [
        "FirstManager.create_from_config",
        "SecondManager.create_from_config",
    ]


def test_raise_off_the_loop_makes_it_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ledfx.loop_thread._raises", False)
    with loop_running_in_another_thread() as running:
        raise_off_the_loop()
        with pytest.raises(RuntimeError, match="loop_only_method"):
            loop_only_method(running.loop)


async def test_assert_loop_thread_passes_on_the_loop() -> None:
    assert_loop_thread(asyncio.get_running_loop())


def test_assert_loop_thread_does_nothing_without_a_running_loop() -> None:
    loop_not_started = asyncio.new_event_loop()
    try:
        assert_loop_thread(loop_not_started)
    finally:
        loop_not_started.close()
    assert_loop_thread(loop_not_started)  # closed
    assert_loop_thread(None)  # no loop attached yet


async def test_on_loop_thread_tells_the_loop_thread_apart() -> None:
    assert on_loop_thread(asyncio.get_running_loop())
    with loop_running_in_another_thread() as running:
        assert not on_loop_thread(running.loop)


def test_call_on_loop_runs_the_call_on_the_loop_thread() -> None:
    called_on_threads: list[int | None] = []
    delivered = threading.Event()

    def record_thread(label: str) -> None:
        assert label == "hello"
        called_on_threads.append(threading.get_ident())
        delivered.set()

    with loop_running_in_another_thread() as running:
        call_on_loop(running.loop, record_thread, "hello")
        assert delivered.wait(timeout=5)
        loop_thread_id = running.thread.ident
    assert called_on_threads == [loop_thread_id]


async def test_call_on_loop_from_the_loop_runs_later_not_inline() -> None:
    calls: list[str] = []
    call_on_loop(asyncio.get_running_loop(), calls.append, "ran")
    assert calls == []  # never inside the caller
    await asyncio.sleep(0)
    assert calls == ["ran"]


def test_call_on_loop_drops_the_call_when_the_loop_is_closed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    closed_loop = asyncio.new_event_loop()
    closed_loop.close()
    calls: list[str] = []
    with caplog.at_level("DEBUG", logger="ledfx.loop_thread"):
        queued = call_on_loop(closed_loop, calls.append, "ran")
    assert queued is False
    assert calls == []
    assert any("Event loop closed" in record.getMessage() for record in caplog.records)


async def test_call_on_loop_says_it_queued_the_call() -> None:
    assert call_on_loop(asyncio.get_running_loop(), print) is True


def test_a_new_generation_makes_earlier_tickets_stale() -> None:
    sessions = Generation()
    first = sessions.next()
    assert first.is_current()
    second = sessions.next()
    assert second.is_current()
    assert not first.is_current()


def test_current_reads_the_latest_ticket_without_advancing() -> None:
    sessions = Generation()
    ticket = sessions.current()
    assert ticket.is_current()
    assert sessions.current() is ticket
    assert sessions.next() is not ticket
    assert not ticket.is_current()


class GenerationWithASecondCaller(Generation):
    """A Generation where, once armed, another caller's next() runs right
    after the next ticket is installed: what a second thread could do
    between next()'s assignment and its return."""

    def __init__(self) -> None:
        super().__init__()
        self.second_callers_ticket: GenerationTicket | None = None
        self._second_caller_waiting = False

    def let_a_second_caller_interleave(self) -> None:
        self._second_caller_waiting = True

    def __setattr__(self, name: str, value: object) -> None:
        super().__setattr__(name, value)
        if name == "_latest" and getattr(self, "_second_caller_waiting", False):
            self._second_caller_waiting = False
            self.second_callers_ticket = self.next()


def test_next_returns_its_own_ticket_when_another_caller_interleaves() -> None:
    sessions = GenerationWithASecondCaller()
    sessions.let_a_second_caller_interleave()
    mine = sessions.next()
    theirs = sessions.second_callers_ticket
    assert theirs is not None
    assert mine is not theirs
    assert theirs.is_current()
    assert not mine.is_current(), "superseded work must not pass is_current()"


def test_generations_are_independent() -> None:
    sessions, lookups = Generation(), Generation()
    lookup = lookups.current()
    sessions.next()
    assert lookup.is_current()


class SupersedableState:
    """A minimal owner of state that background work updates, kept as the
    devices keep theirs: a Generation and a lock over the state."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.generation = Generation()
        self.applied: list[str] = []
        self.reported_failures: list[ValueError] = []

    def supersede(self) -> None:
        """A change (a new config, a deactivation) that makes earlier work stale."""
        with self.lock:
            self.generation.next()

    def record(self, result: str) -> None:
        assert self.lock.locked(), "a result is applied under the owner's lock"
        self.applied.append(result)

    def report_failure(self, error: ValueError) -> None:
        assert self.lock.locked(), "a failure is reported under the owner's lock"
        self.reported_failures.append(error)

    async def apply_when_done(self, work: Awaitable[str]) -> bool:
        started_in = self.generation.current()
        return await apply_if_current(
            work,
            lock=self.lock,
            is_current=started_in.is_current,
            apply=self.record,
            failure=ValueError,
            on_failure=self.report_failure,
        )


async def test_apply_if_current_applies_a_result_still_current() -> None:
    state = SupersedableState()
    loop_thread = threading.current_thread()

    def blocking_lookup() -> str:
        assert threading.current_thread() is not loop_thread
        assert not state.lock.locked(), "the work runs without the owner's lock"
        return "10.0.0.1"

    work = asyncio.get_running_loop().run_in_executor(None, blocking_lookup)
    assert await state.apply_when_done(work) is True
    assert state.applied == ["10.0.0.1"]
    assert state.reported_failures == []


async def test_apply_if_current_drops_a_result_superseded_meanwhile() -> None:
    state = SupersedableState()

    async def lookup_overtaken_by_a_config_change() -> str:
        state.supersede()
        return "10.0.0.1"

    assert await state.apply_when_done(lookup_overtaken_by_a_config_change()) is False
    assert state.applied == []


async def test_apply_if_current_reports_a_current_failure() -> None:
    state = SupersedableState()
    failure = ValueError("DNS failed")

    async def failing_lookup() -> str:
        raise failure

    assert await state.apply_when_done(failing_lookup()) is False
    assert state.reported_failures == [failure]
    assert state.applied == []


async def test_apply_if_current_drops_a_failure_superseded_meanwhile() -> None:
    state = SupersedableState()

    async def lookup_failing_after_a_config_change() -> str:
        state.supersede()
        raise ValueError("DNS failed")

    assert await state.apply_when_done(lookup_failing_after_a_config_change()) is False
    assert state.reported_failures == []


async def test_apply_if_current_raises_an_unexpected_work_error() -> None:
    state = SupersedableState()

    async def broken_lookup() -> str:
        raise OSError("network unreachable")

    with pytest.raises(OSError, match="network unreachable"):
        await state.apply_when_done(broken_lookup())
    assert state.applied == []
    assert state.reported_failures == []


async def test_apply_if_current_raises_an_apply_error_without_reporting_it() -> None:
    # A ValueError from apply is a bug in applying, not a failed lookup.
    state = SupersedableState()

    def apply_that_fails(result: str) -> None:
        raise ValueError(f"cannot use {result}")

    async def lookup() -> str:
        return "10.0.0.1"

    with pytest.raises(ValueError, match="cannot use 10.0.0.1"):
        await apply_if_current(
            lookup(),
            lock=state.lock,
            is_current=lambda: True,
            apply=apply_that_fails,
            failure=ValueError,
            on_failure=state.report_failure,
        )
    assert state.reported_failures == []


async def test_apply_if_current_discards_a_stale_result_after_the_lock() -> None:
    # A stale result may hold a resource (an open socket or sender): the
    # caller gets it back to close it, outside the owner's lock.
    state = SupersedableState()
    discarded: list[str] = []

    def close_stale(result: str) -> None:
        assert not state.lock.locked(), "a stale result is discarded after the lock"
        discarded.append(result)

    async def lookup_overtaken_by_a_config_change() -> str:
        state.supersede()
        return "stale sender"

    started_in = state.generation.current()
    applied = await apply_if_current(
        lookup_overtaken_by_a_config_change(),
        lock=state.lock,
        is_current=started_in.is_current,
        apply=state.record,
        failure=ValueError,
        on_failure=state.report_failure,
        discard=close_stale,
    )
    assert applied is False
    assert discarded == ["stale sender"]
    assert state.applied == []


async def test_apply_if_current_does_not_discard_a_current_result() -> None:
    state = SupersedableState()
    discarded: list[str] = []

    async def lookup() -> str:
        return "live sender"

    started_in = state.generation.current()
    applied = await apply_if_current(
        lookup(),
        lock=state.lock,
        is_current=started_in.is_current,
        apply=state.record,
        failure=ValueError,
        on_failure=state.report_failure,
        discard=discarded.append,
    )
    assert applied is True
    assert state.applied == ["live sender"]
    assert discarded == []


async def test_apply_if_current_does_not_discard_on_a_failure() -> None:
    state = SupersedableState()
    discarded: list[str] = []

    async def lookup_failing_after_a_config_change() -> str:
        state.supersede()
        raise ValueError("DNS failed")

    started_in = state.generation.current()
    applied = await apply_if_current(
        lookup_failing_after_a_config_change(),
        lock=state.lock,
        is_current=started_in.is_current,
        apply=state.record,
        failure=ValueError,
        on_failure=state.report_failure,
        discard=discarded.append,
    )
    assert applied is False
    assert discarded == []
    assert state.reported_failures == []


def test_start_on_loop_runs_the_coroutine_on_the_loop_thread() -> None:
    ran_on_threads: list[int | None] = []
    finished = threading.Event()

    async def record_thread() -> None:
        ran_on_threads.append(threading.get_ident())
        finished.set()

    with loop_running_in_another_thread() as running:
        start_on_loop(running.loop, record_thread())
        assert finished.wait(timeout=5)
        loop_thread_id = running.thread.ident
    assert ran_on_threads == [loop_thread_id]


def test_start_on_loop_keeps_the_task_until_it_finishes() -> None:
    """asyncio keeps only a weak reference to a task. A task that waits on
    a future nothing else references is garbage, unless someone holds it."""
    waiting = threading.Event()

    async def wait_on_a_future_of_its_own() -> None:
        never_set = asyncio.get_running_loop().create_future()
        waiting.set()
        await never_set

    with loop_running_in_another_thread() as running:
        start_on_loop(running.loop, wait_on_a_future_of_its_own())
        assert waiting.wait(timeout=5)
        gc.collect()

        still_running = asyncio.run_coroutine_threadsafe(
            _tasks_other_than_this_one(), running.loop
        ).result(timeout=5)

        assert len(still_running) == 1
        asyncio.run_coroutine_threadsafe(
            _cancel_and_wait(still_running), running.loop
        ).result(timeout=5)


async def _tasks_other_than_this_one() -> set[asyncio.Task[object]]:
    return asyncio.all_tasks() - {asyncio.current_task()}


async def _cancel_and_wait(tasks: set[asyncio.Task[object]]) -> None:
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def test_start_on_loop_logs_what_the_task_raised(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def fail() -> None:
        raise LookupError("resolver broke")

    start_on_loop(asyncio.get_running_loop(), fail())
    for _ in range(3):  # hand-off, task step, done callback
        await asyncio.sleep(0)

    failures = [r for r in caplog.records if r.name == "ledfx.loop_thread"]
    assert [r.levelno for r in failures] == [logging.ERROR]
    assert "fail" in failures[0].getMessage()
    assert failures[0].exc_info is not None
    assert isinstance(failures[0].exc_info[1], LookupError)


async def test_start_on_loop_does_not_log_a_cancelled_task(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def cancelled() -> None:
        raise asyncio.CancelledError

    start_on_loop(asyncio.get_running_loop(), cancelled())
    for _ in range(3):
        await asyncio.sleep(0)

    assert not [r for r in caplog.records if r.name == "ledfx.loop_thread"]


def test_start_on_loop_closes_the_coroutine_when_the_loop_is_closed() -> None:
    async def never_runs() -> None:
        raise AssertionError("ran on a closed loop")

    closed_loop = asyncio.new_event_loop()
    closed_loop.close()
    coroutine = never_runs()

    start_on_loop(closed_loop, coroutine)

    # Closed, so Python does not warn that it was never awaited.
    assert inspect.getcoroutinestate(coroutine) == inspect.CORO_CLOSED


class LoopThatClosesAfterTheCheck(asyncio.SelectorEventLoop):
    """Says it is open when first asked, then refuses the hand-off as
    closed: the loop closed between start_on_loop's check and its hand-off.
    """

    asked_whether_closed = False

    @override
    def is_closed(self) -> bool:
        if not self.asked_whether_closed:
            self.asked_whether_closed = True
            return False
        return super().is_closed()

    @override
    def call_soon_threadsafe(
        self,
        callback: Callable[[*_Args], object],
        *args: *_Args,
        context: contextvars.Context | None = None,
    ) -> asyncio.Handle:
        raise RuntimeError("Event loop is closed")


def test_start_on_loop_closes_the_coroutine_when_the_loop_closes_meanwhile() -> None:
    async def never_runs() -> None:
        raise AssertionError("ran on a closed loop")

    closing_loop = LoopThatClosesAfterTheCheck()
    coroutine = never_runs()
    try:
        start_on_loop(closing_loop, coroutine)
    finally:
        closing_loop.close()

    assert inspect.getcoroutinestate(coroutine) == inspect.CORO_CLOSED


def test_a_task_that_stops_its_own_loop_is_not_kept() -> None:
    """As LedFxCore.async_stop does: the loop stops before a done callback
    could run, so the task must let go of itself."""
    loop = asyncio.new_event_loop()

    async def stop_own_loop() -> None:
        loop.stop()

    start_on_loop(loop, stop_own_loop())
    loop.run_forever()
    loop.close()

    assert [task for task in _tasks_in_flight if task.get_loop() is loop] == []


async def test_a_task_cancelled_before_its_first_step_is_let_go() -> None:
    """Cancelled before it ran, a task never enters its own body, so it
    must still be let go of, and the coroutine it never started closed."""
    loop = asyncio.get_running_loop()
    never_started = asyncio.sleep(10)
    start_on_loop(loop, never_started)
    await asyncio.sleep(0)  # the hand-off has created the task
    started = [task for task in _tasks_in_flight if task.get_loop() is loop]
    assert len(started) == 1
    task = started[0]
    assert inspect.getcoroutinestate(never_started) == inspect.CORO_CREATED

    task.cancel()
    await asyncio.sleep(0)  # the cancelled task ends
    await asyncio.sleep(0)  # its done callbacks run

    assert task.cancelled()
    assert [task for task in _tasks_in_flight if task.get_loop() is loop] == []
    assert inspect.getcoroutinestate(never_started) == inspect.CORO_CLOSED


def test_an_event_from_a_thread_that_outlived_ledfx_is_dropped() -> None:
    """The entry point closes the loop once LedFx has stopped. A hung driver's
    thread may still be there."""
    core = MagicMock(loop=asyncio.new_event_loop())
    events = Events(core)
    heard: list[Event] = []
    events.add_listener(heard.append, Event.LEDFX_SHUTDOWN)
    core.loop.close()

    events.fire_event(LedFxShutdownEvent())

    assert heard == []
