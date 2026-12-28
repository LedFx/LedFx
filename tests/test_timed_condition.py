"""The wait between two frames. The same tests on each system; those for what only
Windows does are at the end."""

import gc
import sys
import threading
import time
from statistics import median

import psutil
import pytest

from ledfx import timed_condition
from ledfx.drawing import Drawing, Drawn
from ledfx.timed_condition import TimedCondition

# Seconds a test waits before it fails; one that works waits less.
WAIT_S = 10.0

only_windows = pytest.mark.skipif(sys.platform != "win32", reason="only Windows has it")


def ends_by_a_wake(condition: threading.Condition) -> bool:
    """Whether a wait ends when another thread notifies. That one tries it from before
    the wait on, while this one holds the lock."""

    def wake() -> None:
        with condition:
            condition.notify_all()

    with condition:
        waker = threading.Thread(target=wake)
        waker.start()
        was_woken = condition.wait(WAIT_S)
    waker.join()
    return was_woken


def test_a_wait_ends_on_time() -> None:
    """With Windows' own clock each of these takes a whole tick, 15.6 ms."""
    condition = TimedCondition(threading.RLock())
    took = []
    with condition:
        for _ in range(31):
            began = time.perf_counter()
            assert not condition.wait(0.003)
            took.append(time.perf_counter() - began)

    assert 0.0025 < median(took) < 0.01


def test_a_wake_from_another_thread_ends_the_wait_and_is_never_lost() -> None:
    condition = TimedCondition(threading.RLock())
    assert all(ends_by_a_wake(condition) for _ in range(300))


def test_a_wake_that_nobody_waited_for_ends_no_later_wait() -> None:
    condition = TimedCondition(threading.RLock())
    with condition:
        condition.notify()
        assert not condition.wait(0.01)


def test_others_get_the_lock_meanwhile() -> None:
    lock = threading.RLock()
    condition = TimedCondition(lock)
    got_it = []

    def take() -> None:
        got_it.append(lock.acquire(timeout=WAIT_S))
        lock.release()

    with condition:
        other = threading.Thread(target=take)
        other.start()
        ends = time.monotonic() + WAIT_S
        while not got_it and time.monotonic() < ends:
            condition.wait(0.05)
    other.join(WAIT_S)
    assert got_it == [True]


@only_windows
def test_it_works_on_a_windows_without_the_timer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Before Windows 10 1803: that doesn't know the flag, and refuses it."""
    monkeypatch.setattr(timed_condition, "_HIGH_RESOLUTION", 0x80)
    condition = TimedCondition(threading.RLock())
    assert not vars(condition)["_timer"]

    assert ends_by_a_wake(condition)
    with condition:
        assert not condition.wait(0.01)


@only_windows
@pytest.mark.parametrize("handle", ["_timer", "_event"])
def test_it_works_if_windows_refuses_the_wait(handle: str) -> None:
    condition = TimedCondition(threading.RLock())
    vars(condition)[handle] = 0x7FFFFFF0  # nothing has it

    with condition:
        began = time.perf_counter()
        assert not condition.wait(0.05)
        assert time.perf_counter() - began > 0.04


@only_windows
def test_a_wake_isnt_lost_if_windows_refuses_the_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It comes before the wait without Windows' timer begins."""
    condition = TimedCondition(threading.RLock())

    class Refuses:
        def __getattr__(self, name: str) -> object:
            return getattr(kernel32, name)

        def WaitForMultipleObjects(self, *_: object) -> int:
            waker = threading.Thread(target=wake)
            waker.start()
            waker.join()
            return 0xFFFFFFFF

    def wake() -> None:
        with condition:
            condition.notify()

    kernel32 = vars(timed_condition)["_kernel32"]
    monkeypatch.setattr(timed_condition, "_kernel32", Refuses())
    with condition:
        assert condition.wait(WAIT_S)


@only_windows
def test_its_handles_are_closed() -> None:
    """Also those of a drawing that ran and was stopped."""

    def draw_and_stop() -> None:
        drawing = Drawing()
        drawn = threading.Event()

        def draw() -> float:
            drawn.set()
            return 0.001

        drawing.add(Drawn("light", draw))
        assert drawn.wait(WAIT_S)
        assert drawing.stop(WAIT_S)

    def handles() -> int:
        gc.collect()
        # Only on Windows, as this test.
        # pyrefly: ignore[missing-attribute]
        return psutil.Process().num_handles()

    draw_and_stop()
    before = handles()
    for _ in range(100):
        TimedCondition(threading.RLock())
    for _ in range(30):
        draw_and_stop()
    give_up_at = time.monotonic() + WAIT_S
    while handles() > before + 20 and time.monotonic() < give_up_at:
        time.sleep(0.05)  # the last threads end

    assert handles() <= before + 20
