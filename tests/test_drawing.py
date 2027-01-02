"""The drawing thread (ledfx/drawing.py): what is due when, what happens to a
draw that raises or hangs, and taking things off.

Timing and order run on a clock the test moves: the drawing thread's waits
move it, and a draw moves it to take time. Hangs run on real threads and
events."""

import logging
import sys
import threading
import time
import weakref
from collections.abc import Callable, Iterator, Sequence
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from typing_extensions import override

from ledfx import drawing
from ledfx.core import LedFxCore
from ledfx.drawing import (
    AFTER_AN_ERROR_S,
    BACK_APART_S,
    DRAWS_FOR_S,
    ENDED_LATE_S,
    ERROR_LOG_INTERVAL_S,
    HANG_AFTER_S,
    LOOK_AGAIN_AFTER_S,
    MAKE_ROOM_AFTER_S,
    ON_TIME,
    QUICK_DRAW_S,
    SWITCH_INTERVAL_S,
    WORKS_FOR_S,
    Draw,
    Drawing,
    Drawn,
    EndedThread,
    LeftOut,
    NothingDrawn,
    WhenItHangs,
    _Lane,
    _LaneName,
)
from ledfx.log_queue import LogQueue
from tests.test_utilities.clock import HandClock
from tests.test_utilities.logged import logged

# Seconds a test waits for a thread before it fails; one that works waits less.
WAIT_S = 10.0


class FakeClock:
    """A clock that only the drawing threads' waits, and draws, move. It stands
    until start: a test adds all that is drawn at the time 0.

    Each drawing thread has a time of its own, and only the one whose time is the
    earliest goes on. So they draw side by side as on a computer with enough CPUs,
    and in the same order however busy this one is."""

    def __init__(self) -> None:
        self._now = 0.0
        self._times: dict[threading.Thread, float] = {}
        self._worked: dict[threading.Thread, float] = {}
        self._changed = threading.Condition()
        self._started = threading.Event()

    def start(self) -> None:
        self._started.set()

    def begins(self, thread: threading.Thread, now: float) -> None:
        with self._changed:
            self._times[thread] = now

    def rests(self, thread: threading.Thread) -> None:
        """The others go on without it, until it begins again."""
        with self._changed:
            self._times.pop(thread, None)
            self._changed.notify_all()

    def __call__(self) -> float:
        with self._changed:
            return self._times.get(threading.current_thread(), self._now)

    def processor_time(self) -> float:
        return self._worked.get(threading.current_thread(), 0.0)

    def work(self, seconds: float) -> None:
        """Take so long, and compute all the time."""
        me = threading.current_thread()
        self._worked[me] = self._worked.get(me, 0.0) + seconds
        self.move(seconds)

    def wait(self, seconds: float, woken: list[float]) -> None:
        """Move on by seconds, or only until the time that comes into woken."""
        if self._started.is_set():
            self.move(seconds, woken)
        else:
            # Something due sooner may be added meanwhile: the thread looks again.
            self._started.wait(WAIT_S)

    def move(self, seconds: float, woken: Sequence[float] = ()) -> None:
        self._started.wait(WAIT_S)
        me = threading.current_thread()
        with self._changed:
            began = self._times.get(me, self._now)
            self._times[me] = began + seconds
            self._changed.notify_all()
            # A thread that ends tells nobody.
            while not woken and not self._is_first(me):
                self._changed.wait(0.001)
            if woken:
                self._times[me] = min(max(began, woken[0]), began + seconds)
            self._now = max(self._now, self._times[me])

    def wakes(self, thread: threading.Thread, woken: list[float]) -> None:
        """End its wait. Its time is this one's from now on, and not only once it runs:
        the others would go on without it meanwhile."""
        with self._changed:
            now = self._times.get(threading.current_thread(), self._now)
            woken.append(now)
            if thread in self._times:
                self._times[thread] = min(now, self._times[thread])
            self._changed.notify_all()

    def _is_first(self, me: threading.Thread) -> bool:
        for thread in [t for t in self._times if not t.is_alive()]:
            del self._times[thread]
        first = min(self._times, key=lambda thread: (self._times[thread], thread.name))
        return first is me


class WorkOnTheClock(threading.Condition):
    """What the threads of a lane wait for. Whom it wakes goes on from the time of
    the one that did."""

    def __init__(self, clock: FakeClock, lock: threading.Condition) -> None:
        super().__init__(lock)  # type: ignore[arg-type]
        self._clock = clock
        self._resting: list[threading.Thread] = []

    @override
    def wait(self, timeout: float | None = None) -> bool:
        me = threading.current_thread()
        self._resting.append(me)
        self._clock.rests(me)
        return super().wait(timeout)

    @override
    def notify(self, n: int = 1) -> None:
        now = self._clock()
        for thread in self._resting[:n]:
            self._clock.begins(thread, now)
        del self._resting[:n]
        super().notify(n)


class DueSoonerOnTheClock(threading.Condition):
    """What the thread of a lane waits for that waits until something is due."""

    def __init__(self, clock: FakeClock, lock: threading.Condition) -> None:
        super().__init__(lock)  # type: ignore[arg-type]
        self._clock = clock
        self._waiting: list[tuple[threading.Thread, list[float]]] = []
        self._inside = 0
        self.most_at_once = 0

    @override
    def wait(self, timeout: float | None = None) -> bool:
        assert timeout is not None
        woken: list[float] = []
        waits = threading.current_thread(), woken
        self._waiting.append(waits)
        self._inside += 1
        self.most_at_once = max(self.most_at_once, self._inside)
        self.release()
        try:
            self._clock.wait(timeout, woken)
        finally:
            self.acquire()
            self._inside -= 1  # one that is woken is still in it until now
        if woken:
            return True
        self._waiting.remove(waits)
        return False

    @override
    def notify(self, n: int = 1) -> None:
        for thread, woken in self._waiting[:n]:
            self._clock.wakes(thread, woken)
        del self._waiting[:n]

    @override
    def notify_all(self) -> None:
        self.notify(len(self._waiting))


class DrawingOnTheClock(Drawing):
    """Its threads go by a FakeClock."""

    def __init__(
        self,
        clock: FakeClock,
        cores: int = 1,
        gil_is_on: Callable[[], bool] = lambda: True,
    ) -> None:
        super().__init__(clock, clock.processor_time, gil_is_on, cores)
        self._fake_clock = clock
        for lane in self._lanes.values():
            lane.work = WorkOnTheClock(clock, self._changed)
            lane.due_sooner = DueSoonerOnTheClock(clock, self._changed)

    @override
    def _start_thread(
        self, lane: _Lane, in_place_of: threading.Thread | None = None
    ) -> threading.Thread:
        now = self._fake_clock()
        thread = super()._start_thread(lane, in_place_of)
        # It waits for the lock that this thread holds.
        self._fake_clock.begins(thread, now)
        return thread


class Log:
    """What was drawn, and when, in order; and a way to wait for it."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self.clock = clock
        self.drawn: list[tuple[str, float]] = []
        self.threads: list[str] = []
        self._changed = threading.Condition()

    def note(self, name: str) -> None:
        with self._changed:
            self.drawn.append((name, round(self.clock(), 6)))
            self.threads.append(threading.current_thread().name)
            self._changed.notify_all()

    def wait_for(self, done: Callable[[], bool]) -> None:
        """However long a busy computer takes for it. It fails when nothing at all is
        drawn for WAIT_S."""
        with self._changed:
            while not done():
                assert self._changed.wait(WAIT_S) or done(), self.drawn

    def times(self, name: str) -> list[float]:
        return [when for who, when in self.drawn if who == name]


def scripted(
    log: Log, name: str, script: list[float | None], clock: FakeClock | None = None
) -> Drawn:
    """A Drawn whose draws return script's values in turn. A value below
    zero is a draw that takes that long (on the fake clock), then returns
    the next value."""
    steps = iter(script)

    def draw() -> float | None:
        log.note(name)
        due_in = next(steps, None)
        if due_in is not None and due_in < 0:
            assert clock is not None
            clock.move(-due_in)
            due_in = next(steps, None)
        return due_in

    return Drawn(name, draw)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def faked(clock: FakeClock) -> Iterator[Drawing]:
    on_its_clock = DrawingOnTheClock(clock)
    yield on_its_clock
    clock.start()
    on_its_clock.stop(WAIT_S)


@pytest.fixture
def real() -> Iterator[Drawing]:
    in_real_time = Drawing()
    yield in_real_time
    in_real_time.stop(WAIT_S)


def test_each_is_due_at_its_own_rate(clock: FakeClock, faked: Drawing) -> None:
    log = Log(clock)
    faked.add(scripted(log, "fast", [0.01] * 4))
    faked.add(scripted(log, "slow", [0.025] * 2))
    clock.start()

    log.wait_for(lambda: len(log.drawn) == 8)

    assert log.times("fast") == pytest.approx([0, 0.01, 0.02, 0.03, 0.04])
    assert log.times("slow") == pytest.approx([0, 0.025, 0.05])


def test_the_most_overdue_goes_first(clock: FakeClock, faked: Drawing) -> None:
    log = Log(clock)
    faked.add(scripted(log, "a", [0.01]))
    faked.add(scripted(log, "b", [0.005]))
    # A draw that takes 30 ms: a and b are both overdue when it ends.
    faked.add(scripted(log, "long", [-0.03, None], clock))
    clock.start()

    log.wait_for(lambda: len(log.drawn) == 5)

    assert [who for who, _ in log.drawn] == ["a", "b", "long", "b", "a"]


def test_late_frames_are_not_made_up_for(clock: FakeClock, faked: Drawing) -> None:
    log = Log(clock)
    faked.add(scripted(log, "light", [0.01, -0.035, 0.01, None], clock))
    clock.start()

    log.wait_for(lambda: len(log.drawn) == 3)

    # Due again 10 ms after the 35 ms frame ended, not three times at once.
    assert log.times("light") == pytest.approx([0, 0.01, 0.055])


def test_who_records_is_told_of_each_draw_until_it_stops(
    clock: FakeClock, faked: Drawing
) -> None:
    log = Log(clock)
    draws: list[Draw] = []
    stop = faked.record(draws.append)
    light = scripted(log, "light", [0.01, -0.035, 0.01, 0.01], clock)
    faked.add(light)
    # It is due at 10 ms, when the other one takes until 15.
    faked.add(scripted(log, "other", [-0.015, None], clock))
    clock.start()
    log.wait_for(lambda: log.times("light")[2:] != [])
    stop()

    told = [draw for draw in draws if draw.drawn is light][:2]
    assert [draw.late for draw in told] == pytest.approx([0, 0.005])
    assert [draw.took for draw in told] == pytest.approx([0, 0.035])


def wait_until(done: Callable[[], bool]) -> None:
    gives_up_at = time.monotonic() + WAIT_S
    while not done():
        assert time.monotonic() < gives_up_at
        time.sleep(0.01)


def test_nothing_is_kept_of_a_recording_that_is_over(real: Drawing) -> None:
    """Also while the thread that told of the draws waits for the next one."""

    class Kept(list[Draw]):  # a list itself can't be referred to weakly
        pass

    def record_one() -> weakref.ref[Kept]:
        kept = Kept()
        stop = real.record(kept.append)
        real.add(Drawn("light", lambda: 60))
        wait_until(lambda: len(kept) == 1)
        stop()
        return weakref.ref(kept)

    kept = record_one()
    wait_until(lambda: kept() is None)


def test_who_records_is_told_what_a_thread_that_ends_had_used(real: Drawing) -> None:
    ended: list[EndedThread] = []
    numbers: list[int] = []

    def computes() -> None:
        numbers.append(threading.get_native_id())
        since = time.thread_time()
        while time.thread_time() - since < 0.05:
            pass

    real.record(lambda _draw: None, on_thread_end=ended.append)
    real.add(Drawn("light", computes))
    wait_until(lambda: "Drawing 1" in [one.name for one in ended])
    [drew] = [one for one in ended if one.number in numbers]
    assert drew.worked >= 0.05


def test_who_records_is_told_which_draws_drew_nothing(
    clock: FakeClock, faked: Drawing
) -> None:
    log = Log(clock)
    draws: list[Draw] = []
    faked.record(draws.append)
    faked.add(scripted(log, "light", [NothingDrawn(0.001), 0.001, 0.001]))
    clock.start()
    log.wait_for(lambda: len(log.drawn) == 4)
    assert [draw.drew for draw in draws][:3] == [False, True, True]


def test_a_draw_that_raises_stays_and_so_do_the_others(
    clock: FakeClock, faked: Drawing, caplog: pytest.LogCaptureFixture
) -> None:
    log = Log(clock)
    raised: list[bool] = []

    def failing() -> float | None:
        log.note("failing")
        if not raised:
            raised.append(True)
            raise RuntimeError("an effect's bug")
        return None

    faked.add(Drawn("failing", failing))
    faked.add(scripted(log, "light", [0.05] * 3))

    with caplog.at_level(logging.ERROR, logger="ledfx.drawing"):
        clock.start()
        # Both are due at 0.1 s, in no order.
        log.wait_for(lambda: len(log.drawn) == 6)

    assert log.times("failing") == pytest.approx([0, AFTER_AN_ERROR_S])
    assert log.times("light") == pytest.approx([0, 0.05, 0.1, 0.15])
    (error,) = logged(caplog, "ledfx.drawing", logging.ERROR)
    assert "failing" in error.getMessage()


def test_one_that_keeps_raising_is_logged_now_and_then(
    clock: FakeClock, faked: Drawing, caplog: pytest.LogCaptureFixture
) -> None:
    over = threading.Event()

    def failing() -> float | None:
        if clock() > ERROR_LOG_INTERVAL_S * 1.5:
            over.set()
            return None
        raise RuntimeError("an effect's bug")

    with caplog.at_level(logging.ERROR, logger="ledfx.drawing"):
        faked.add(Drawn("failing", failing))
        clock.start()
        assert over.wait(WAIT_S)

    assert len(logged(caplog, "ledfx.drawing", logging.ERROR)) == 2


def is_late(thread: str) -> bool:
    return thread.startswith("Drawing slow lights")


@pytest.mark.parametrize(
    ("at_most", "expected"), [(600.0, [2, 4, 8]), (4.0, [2, 4, 4])]
)
def test_a_slow_light_is_late_work_and_tried_again_less_and_less_often(
    clock: FakeClock,
    faked: Drawing,
    monkeypatch: pytest.MonkeyPatch,
    at_most: float,
    expected: list[int],
) -> None:
    """The others needn't wait for it, though it is no hang."""
    monkeypatch.setattr(drawing, "LATE_FOR_AT_MOST_S", at_most)
    log = Log(clock)

    def draw() -> float:
        log.note("light")
        clock.move(QUICK_DRAW_S * 3)
        return 0.1

    light = Drawn("light", draw)
    faked.add(light)
    clock.start()
    log.wait_for(lambda: clock() > 16)

    tried = [
        when
        for (_, when), thread in zip(log.drawn, log.threads, strict=False)
        if not is_late(thread)
    ][3:7]
    waits = [after - before for before, after in pairwise(tried)]
    # Its fourth slow draw makes it late work, and from then on the first does.
    # A frame or two more: it goes back once a draw has ended.
    assert waits == pytest.approx(expected, abs=0.4)
    assert light.hang_logged_at == float("-inf")


@pytest.mark.parametrize(
    ("seconds", "slow_every", "moves"),
    [
        (QUICK_DRAW_S * 3, 3, True),
        (QUICK_DRAW_S * 3, 5, False),
        (HANG_AFTER_S * 5, 10, False),
    ],
)
def test_the_average_makes_a_light_late_work(
    clock: FakeClock, faked: Drawing, seconds: float, slow_every: int, moves: bool
) -> None:
    """A computer has something else to do at times: a slow draw now and then is
    no reason, not even one that hangs."""
    log = Log(clock)

    def draw() -> float:
        log.note("light")
        if len(log.drawn) % slow_every == 0:
            clock.move(seconds)
        return 0.1

    faked.add(Drawn("light", draw))
    clock.start()
    log.wait_for(lambda: clock() > 30)

    assert any(is_late(thread) for thread in log.threads) is moves


def test_how_late_a_draw_began(clock: FakeClock, faked: Drawing) -> None:
    """Two are due at the same time, and the first takes 10 ms."""
    log = Log(clock)
    both_added = threading.Event()
    late_by: list[float] = []

    def draw_first() -> None:
        assert both_added.wait(WAIT_S)
        clock.move(0.01)
        late_by.append(faked.standing(first).late_by_s)

    def draw_second() -> None:
        late_by.append(faked.standing(second).late_by_s)
        log.note("second")

    first, second = Drawn("first", draw_first), Drawn("second", draw_second)
    faked.add(first)
    faked.add(second)
    both_added.set()
    clock.start()
    log.wait_for(lambda: bool(log.drawn))

    assert late_by == pytest.approx([0, 0.01])


def test_whether_a_light_is_late_work(clock: FakeClock, faked: Drawing) -> None:
    log = Log(clock)
    said: list[tuple[bool, bool]] = []

    def draw() -> float:
        on_late_lane = is_late(threading.current_thread().name)
        said.append((faked.standing(light).is_late_work, on_late_lane))
        log.note("light")
        clock.move(QUICK_DRAW_S * 3)
        return 0.1

    light = Drawn("light", draw)
    faked.add(light)
    clock.start()
    log.wait_for(lambda: clock() > 4)

    assert set(said) == {(False, False), (True, True)}


def test_one_that_is_not_drawn_is_neither_late_nor_late_work(faked: Drawing) -> None:
    assert faked.standing(Drawn("light", lambda: None)) == ON_TIME


OVER = "over"


def lights_of(
    clock: FakeClock,
    log: Log,
    all_seconds: dict[str, float],
    *,
    until: float,
    fps: float = 60,
) -> list[Drawn]:
    """Lights, by name, each of whose frames takes that many seconds. Each notes
    OVER when it is done, once the clock shows until."""

    def light(name: str, seconds: float) -> Drawn:
        def draw() -> float | None:
            log.note(name)
            clock.move(seconds)
            if clock() >= until:
                log.note(OVER)
                return None
            return max(0.001, 1 / fps - seconds)

        return Drawn(name, draw)

    return [light(name, seconds) for name, seconds in all_seconds.items()]


def test_the_costliest_makes_room_when_all_are_behind(
    clock: FakeClock, faked: Drawing
) -> None:
    """Each is quick enough to stay, but the small ones would wait for both."""
    log = Log(clock)
    seconds = {"small": 0.0001, "large": 0.012, "largest": 0.018}
    assert max(seconds.values()) < QUICK_DRAW_S
    for light in lights_of(clock, log, seconds, until=2.0):
        faked.add(light)
    clock.start()
    log.wait_for(lambda: bool(log.times(OVER)))
    log.wait_for(lambda: any(is_late(thread) for thread in log.threads))

    drawn = list(zip(log.drawn, log.threads, strict=False))
    first_late = next(name for (name, _), thread in drawn if is_late(thread))
    assert first_late == "largest"
    last_on_main = max(
        when
        for (name, when), thread in drawn
        if name == "largest" and not is_late(thread)
    )
    assert last_on_main == pytest.approx(MAKE_ROOM_AFTER_S, abs=0.1)


@pytest.mark.parametrize(
    "seconds",
    [
        pytest.param({"large": 0.02}, id="nobody waits for it"),
        # 20 ms of work every 17 ms.
        pytest.param({f"small {i}": 0.002 for i in range(10)}, id="all are small"),
        # 18 ms of work every 17 ms: each frame is about 1 ms late.
        pytest.param({"small": 0.0001, "one": 0.008, "two": 0.0095}, id="nearly"),
    ],
)
def test_nothing_makes_room_when_that_would_not_help(
    clock: FakeClock, faked: Drawing, seconds: dict[str, float]
) -> None:
    log = Log(clock)
    for light in lights_of(clock, log, seconds, until=5.0):
        faked.add(light)
    clock.start()
    log.wait_for(lambda: bool(log.times(OVER)))

    assert not any(is_late(thread) for thread in log.threads)


def every_second_frame(
    clock: FakeClock, log: Log, name: str, seconds: float, *, until: float
) -> Drawn:
    """A light whose frames take longer than one lasts, so that it leaves every second
    one out, as an effect that people built does."""
    drew_last = False

    def draw() -> float | None:
        nonlocal drew_last
        if clock() >= until:
            return None
        drew_last = not drew_last
        if not drew_last:
            return LeftOut(1 / 60)
        log.note(name)
        clock.move(seconds)
        return max(0.001, 1 / 60 - seconds)

    return Drawn(name, draw)


@pytest.mark.parametrize("seconds", [0.017, 0.02, 0.035])
def test_a_light_that_leaves_out_frames_takes_none_from_the_others(
    clock: FakeClock, faked: Drawing, seconds: float
) -> None:
    log = Log(clock)
    strips = {f"strip {i}": 0.0005 for i in range(6)}
    for light in lights_of(clock, log, strips, until=8.0):
        faked.add(light)
    faked.add(every_second_frame(clock, log, "large", seconds, until=8.0))
    clock.start()
    log.wait_for(lambda: bool(log.times(OVER)))

    # It is tried beside the others again at times, for a frame or so.
    for name in strips:
        drawn = [when for when in log.times(name) if 1 <= when < 7]
        assert len(drawn) / 6 > 59, name


def test_one_that_leaves_out_no_frame_any_more_is_measured_as_before(
    clock: FakeClock, faked: Drawing
) -> None:
    """A frame of 20 ms may stay when nobody has to wait for it."""
    log = Log(clock)
    left_out = 0

    def draw() -> float | None:
        nonlocal left_out
        if left_out < 5:
            left_out += 1
            return LeftOut(1 / 60)
        log.note("large")
        clock.move(0.02)
        if clock() >= 4:
            log.note(OVER)
            return None
        return 0.001

    faked.add(Drawn("large", draw))
    clock.start()
    log.wait_for(lambda: bool(log.times(OVER)))
    assert not any(is_late(thread) for thread in log.threads)


def late_since(log: Log, name: str, when: float) -> set[bool]:
    """Whether name was drawn on the late lane after when."""
    return {
        is_late(thread)
        for (who, at), thread in zip(log.drawn, log.threads, strict=False)
        if who == name and at > when
    }


def test_a_light_makes_room_beside_a_slow_one_too(
    clock: FakeClock, faked: Drawing
) -> None:
    """It waits for the slow one there, but the others are quicker without it."""
    log = Log(clock)
    seconds = {"slow": QUICK_DRAW_S * 3, "small": 0.0001, "one": 0.012, "two": 0.013}
    for light in lights_of(clock, log, seconds, until=10.0):
        faked.add(light)
    clock.start()
    log.wait_for(lambda: bool(log.times(OVER)))

    # By then the averages have settled.
    assert True in late_since(log, "two", 3.0)
    assert late_since(log, "small", 0) == {False}


def test_a_light_that_is_quick_as_late_work_stays_when_it_is_back(
    clock: FakeClock, faked: Drawing
) -> None:
    """One frame that takes long, right then, doesn't make it slow again."""
    log = Log(clock)
    came_back = False

    def draw() -> float:
        nonlocal came_back
        log.note("light")
        on_main = not is_late(threading.current_thread().name)
        if clock() < 0.8 or (on_main and not came_back and clock() > 1.5):
            came_back = clock() > 1.5
            clock.move(QUICK_DRAW_S * 3)
        return 0.1

    faked.add(Drawn("light", draw))
    clock.start()
    log.wait_for(lambda: clock() > 10)

    assert True in late_since(log, "light", 0.5)
    assert came_back
    assert late_since(log, "light", 3.5) == {False}


def test_one_that_draws_something_else_is_tried_again_at_once(
    clock: FakeClock, faked: Drawing
) -> None:
    """It was slow until then, and its wait has grown to 32 s, from 30 s on."""
    log = Log(clock)

    def draw() -> float:
        log.note("light")
        clock.move(QUICK_DRAW_S * 3 if clock() < 40 else 0.001)
        return 0.1

    light = Drawn("light", draw)
    faked.add(light)

    def change() -> float | None:
        if clock() < 40:
            return 40 - clock()
        faked.draws_something_else(light)
        return None

    faked.add(Drawn("change", change))
    clock.start()
    log.wait_for(lambda: clock() > 45)

    assert late_since(log, "light", 35.0) == {True, False}
    assert late_since(log, "light", 41.0) == {False}


def test_one_that_is_slow_only_as_late_work_comes_back(
    clock: FakeClock, faked: Drawing
) -> None:
    """Beside the other drawing thread, each of its frames is slow."""
    log = Log(clock)

    def draw() -> float:
        log.note("light")
        if (
            clock() < 0.8
            or 10 <= clock() < 10.8
            or is_late(threading.current_thread().name)
        ):
            clock.move(QUICK_DRAW_S * 3)
        return 0.1

    faked.add(Drawn("light", draw))
    clock.start()
    log.wait_for(lambda: clock() > 20)

    late = [
        when
        for (_, when), thread in zip(log.drawn, log.threads, strict=False)
        if is_late(thread)
    ]
    # Two spells of 2 s: the first is not held against it in the second.
    assert all(when < 3.2 or 10 < when < 13.6 for when in late)
    assert any(when > 10 for when in late)


def test_slow_ones_are_not_tried_again_at_the_same_time(
    real: Drawing, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The others would wait for all of them in a row."""
    monkeypatch.setattr(drawing, "LATE_FOR_S", 0.1)
    log = Log(lambda: 0.0)
    went_back = {real._last_back}

    def slow(name: str) -> Drawn:
        def draw() -> float:
            went_back.add(real._last_back)
            log.note(name)
            time.sleep(QUICK_DRAW_S * 3)
            return 0.0

        return Drawn(name, draw)

    names = ["one", "two", "three"]
    lights = [slow(name) for name in names]
    for light in lights:
        real.add(light)

    log.wait_for(lambda: len(went_back) == 4)

    _, *times = sorted(went_back)
    assert min(after - before for before, after in pairwise(times)) >= BACK_APART_S


def light_that_takes(
    clock: FakeClock, seconds: float, *, due_in: float, until: float
) -> tuple[Drawn, threading.Event]:
    """A light whose every frame takes seconds and is due again due_in after
    it, drawn until the clock shows until; the event says that it is over."""
    over = threading.Event()

    def draw() -> float | None:
        clock.move(seconds)
        if clock() >= until:
            over.set()
            return None
        return due_in

    return Drawn("light", draw), over


@pytest.mark.parametrize(
    ("seconds", "due_in", "until", "warnings"),
    [
        # A frame of 20 ms at 60 fps: due again after the shortest pause.
        pytest.param(0.02, 0.001, 30.0, 1, id="too slow for its frame rate"),
        pytest.param(0.02, 0.001, 620.0, 2, id="again after ten minutes"),
        pytest.param(0.02, 0.001, 9.0, 0, id="not for long"),
        pytest.param(0.01, 0.006, 30.0, 0, id="on time"),
        # An effect may ask for a step every ms.
        pytest.param(0.0001, 0.001, 30.0, 0, id="quick steps"),
    ],
)
def test_lights_that_are_behind_for_long_are_warned_about(
    clock: FakeClock,
    faked: Drawing,
    caplog: pytest.LogCaptureFixture,
    seconds: float,
    due_in: float,
    until: float,
    warnings: int,
) -> None:
    light, over = light_that_takes(clock, seconds, due_in=due_in, until=until)
    with caplog.at_level(logging.WARNING, logger="ledfx.drawing"):
        faked.add(light)
        clock.start()
        assert over.wait(WAIT_S)
        assert faked.remove(light, WAIT_S)

    assert len(logged(caplog, "ledfx.drawing")) == warnings


def test_one_light_that_is_too_slow_is_named(
    clock: FakeClock, faked: Drawing, caplog: pytest.LogCaptureFixture
) -> None:
    """The others go on without it, so it is not all of them that are behind."""
    slow, over = light_that_takes(clock, 0.06, due_in=0.001, until=30.0)
    slow.name = "porch"
    with caplog.at_level(logging.WARNING, logger="ledfx.drawing"):
        faked.add(slow)
        clock.start()
        assert over.wait(WAIT_S)
        assert faked.remove(slow, WAIT_S)

    (warning,) = logged(caplog, "ledfx.drawing")
    assert "porch" in warning.getMessage()


def test_lights_that_catch_up_in_between_are_not_warned_about(
    clock: FakeClock, faked: Drawing, caplog: pytest.LogCaptureFixture
) -> None:
    """Behind for 8 s, on time for a moment, and behind for 8 s again."""
    light, over = light_that_takes(clock, 0.02, due_in=0.001, until=16.0)
    behind = light.draw
    pauses = iter([0.05])

    def draw() -> float | None:
        due_in = behind()
        return due_in if due_in is None or clock() < 8.0 else next(pauses, due_in)

    light.draw = draw
    with caplog.at_level(logging.WARNING, logger="ledfx.drawing"):
        faked.add(light)
        clock.start()
        assert over.wait(WAIT_S)
        assert faked.remove(light, WAIT_S)

    assert not logged(caplog, "ledfx.drawing")


def test_quick_steps_after_a_busy_time_are_not_warned_about(
    clock: FakeClock, faked: Drawing, caplog: pytest.LogCaptureFixture
) -> None:
    """The time that went into drawing counts from the last pause on."""
    over = threading.Event()
    paused = False

    def draw() -> float | None:
        nonlocal paused
        if clock() < 9.0:
            clock.move(0.02)
            return 0.001
        if not paused:
            paused = True
            return 0.05
        clock.move(0.0001)
        if clock() >= 21.0:
            over.set()
            return None
        return 0.001

    light = Drawn("light", draw)
    with caplog.at_level(logging.WARNING, logger="ledfx.drawing"):
        faked.add(light)
        clock.start()
        assert over.wait(WAIT_S)
        assert faked.remove(light, WAIT_S)

    assert not logged(caplog, "ledfx.drawing")


def test_many_lights_that_leave_no_pause_are_warned_about(
    clock: FakeClock, faked: Drawing, caplog: pytest.LogCaptureFixture
) -> None:
    # Ten lights of 2 ms each at 60 fps: 20 ms of work every 17 ms.
    lights = [
        light_that_takes(clock, 0.002, due_in=0.015, until=12.0) for _ in range(10)
    ]
    with caplog.at_level(logging.WARNING, logger="ledfx.drawing"):
        for light, _ in lights:
            faked.add(light)
        clock.start()
        for light, over in lights:
            assert over.wait(WAIT_S)
            assert faked.remove(light, WAIT_S)

    assert len(logged(caplog, "ledfx.drawing")) == 1


@pytest.mark.parametrize(
    ("lights", "seconds", "steps", "warnings"),
    [
        # At 125 fps a frame has 8 ms, and the lights take...
        pytest.param(20, 0.00033, False, 0, id="6.6 ms, all at their rate"),
        pytest.param(20, 0.00033, True, 0, id="6.6 ms, and quick steps"),
        pytest.param(20, 0.00039, False, 0, id="7.8 ms, all at their rate"),
        pytest.param(20, 0.00042, False, 1, id="8.4 ms, together too much"),
        pytest.param(20, 0.00042, True, 1, id="8.4 ms, and quick steps"),
        pytest.param(1, 0.0068, False, 0, id="one, at its rate"),
        pytest.param(1, 0.0068, True, 0, id="one, at its rate, and quick steps"),
        pytest.param(1, 0.009, False, 1, id="one, too slow"),
        pytest.param(1, 0.009, True, 1, id="one, too slow, and quick steps"),
        # One of all of them, and one that names the slowest.
        pytest.param(3, 0.009, False, 2, id="each too slow by itself"),
    ],
)
def test_a_warning_comes_only_when_lights_miss_their_rate(
    clock: FakeClock,
    faked: Drawing,
    caplog: pytest.LogCaptureFixture,
    lights: int,
    seconds: float,
    steps: bool,
    warnings: int,
) -> None:
    """At 125 fps. A computer may be busy for nearly all of the time and keep up."""
    log = Log(clock)
    all_seconds = {f"light {i}": seconds for i in range(lights)}
    until = 20.0
    all_drawn = lights_of(clock, log, all_seconds, until=until, fps=125)
    if steps:
        # An effect may ask for a step every ms.
        all_drawn.append(light_that_takes(clock, 0.00001, due_in=0.001, until=until)[0])
    with caplog.at_level(logging.WARNING, logger="ledfx.drawing"):
        for drawn in all_drawn:
            faked.add(drawn)
        clock.start()
        log.wait_for(lambda: len(log.times(OVER)) == lights)

    fps = len(log.times("light 0")) / until
    assert (fps < 124) is bool(warnings)
    assert len(logged(caplog, "ledfx.drawing")) == warnings


@pytest.mark.parametrize(
    ("seconds", "due_in"), [(0.01, 0.006), (0.02, 0.001)], ids=["on time", "too slow"]
)
@pytest.mark.parametrize("while_it_draws", [False, True])
def test_a_computer_that_slept_is_not_warned_about(
    clock: FakeClock,
    faked: Drawing,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    seconds: float,
    due_in: float,
    while_it_draws: bool,
) -> None:
    """The clock goes on in some systems, and the next frame is an hour late."""
    slept: list[float] = []

    def sleep() -> None:
        if clock() > 1.0 and not slept:
            slept.append(clock())
            clock.move(3600.0)

    due_sooner = faked._lanes[_LaneName.MAIN].due_sooner
    wait = due_sooner.wait

    def wait_and_sleep(seconds: float) -> bool:
        was_woken = wait(seconds)
        if not while_it_draws:
            sleep()
        return was_woken

    monkeypatch.setattr(due_sooner, "wait", wait_and_sleep)
    awake, over = light_that_takes(clock, seconds, due_in=due_in, until=3603.0)

    def draw() -> float | None:
        if while_it_draws:
            sleep()
        return awake.draw()

    light = Drawn("light", draw)
    with caplog.at_level(logging.WARNING, logger="ledfx.drawing"):
        faked.add(light)
        clock.start()
        assert over.wait(WAIT_S)
        assert faked.remove(light, WAIT_S)

    assert slept
    assert not logged(caplog, "ledfx.drawing")


class Hang:
    """A draw that hangs until it is let go, the first time, and is slow the
    next four times."""

    def __init__(self, log: Log, name: str) -> None:
        self.log = log
        self.name = name
        self.let_go = threading.Event()
        self.hangs = threading.Event()
        self.on: threading.Thread | None = None

    def draw(self) -> float | None:
        self.log.note(self.name)
        if not self.hangs.is_set():
            self.on = threading.current_thread()
            self.hangs.set()
            self.let_go.wait(WAIT_S)
        elif len(self.log.times(self.name)) <= 5:
            time.sleep(QUICK_DRAW_S * 3)
        return 0.01


@pytest.fixture
def quickly_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """Late work goes back after 0.2 s, not after 2 s."""
    monkeypatch.setattr(drawing, "LATE_FOR_S", 0.2)


def test_a_draw_that_hangs_holds_up_no_other(
    real: Drawing, quickly_back: None, caplog: pytest.LogCaptureFixture
) -> None:
    log = Log(lambda: 0.0)
    hang = Hang(log, "hangs")
    real.add(Drawn("hangs", hang.draw))
    real.add(scripted(log, "light", [0.01] * 10_000))

    with caplog.at_level(logging.WARNING, logger="ledfx.drawing"):
        assert hang.hangs.wait(WAIT_S)
        before = len(log.times("light"))
        log.wait_for(lambda: len(log.times("light")) >= before + 20)
        hang.let_go.set()
        # The thread that hung has a successor, and ends.
        assert hang.on is not None
        hang.on.join(WAIT_S)
        assert not hang.on.is_alive()
        # Drawn again, on the thread for late work...
        log.wait_for(lambda: "Drawing slow lights" in log.threads)
        late = log.threads.index("Drawing slow lights")
        # ...for a while.
        log.wait_for(
            lambda: any(
                who == "hangs" and not thread.startswith("Drawing slow lights")
                for (who, _), thread in list(
                    zip(log.drawn[late:], log.threads[late:], strict=True)
                )
            )
        )

    (warning,) = logged(caplog, "ledfx.drawing")
    assert "hangs" in warning.getMessage()
    assert "in draw" in caplog.text, "the log shows the hanging draw's stack"
    assert real.thread_count() <= 3


def test_one_that_hangs_with_every_draw_is_logged_once(
    real: Drawing, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(drawing, "HANG_AFTER_S", 0.02)
    log = Log(lambda: 0.0)
    threads: set[threading.Thread] = set()

    def draw() -> float:
        threads.add(threading.current_thread())
        log.note("light")
        time.sleep(0.15)
        return 0.0

    with caplog.at_level(logging.WARNING, logger="ledfx.drawing"):
        real.add(Drawn("light", draw))
        log.wait_for(lambda: len(log.drawn) == 5)

    assert len(threads) > 2, "each hang gave its lane a new thread"
    assert len(logged(caplog, "ledfx.drawing")) == 1


def test_a_draw_that_ends_before_the_second_look_did_not_hang(
    clock: FakeClock,
    faked: Drawing,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The whole process may have stood still, not the draw."""
    log = Log(clock)
    looks_again = threading.Event()

    def draw() -> float | None:
        log.note("light")
        if len(log.drawn) > 1:
            return None
        clock.move(HANG_AFTER_S * 1.5)
        looks_again.wait(WAIT_S)
        return 0.0

    def wait(seconds: float) -> None:
        """The watch's: the draw ends during the one before its second look."""
        if seconds != LOOK_AGAIN_AFTER_S:
            time.sleep(seconds)
            return
        looks_again.set()
        log.wait_for(lambda: len(log.drawn) == 2)

    monkeypatch.setattr(faked, "_never", SimpleNamespace(wait=wait))
    with caplog.at_level(logging.WARNING, logger="ledfx.drawing"):
        faked.add(Drawn("light", draw))
        clock.start()
        assert looks_again.wait(WAIT_S)
        log.wait_for(lambda: len(log.drawn) == 2)

    assert not logged(caplog, "ledfx.drawing")


def test_one_that_is_dropped_when_it_hangs_is_dropped(
    real: Drawing, caplog: pytest.LogCaptureFixture
) -> None:
    log = Log(lambda: 0.0)
    hang = Hang(log, "draft")
    dropped = threading.Event()
    draft = Drawn("draft", hang.draw, WhenItHangs.IS_DROPPED, dropped.set)
    real.add(draft)
    real.add(scripted(log, "light", [0.01] * 10_000))

    with caplog.at_level(logging.WARNING, logger="ledfx.drawing"):
        assert dropped.wait(WAIT_S)
        before = len(log.times("light"))
        log.wait_for(lambda: len(log.times("light")) >= before + 10)
        hang.let_go.set()
        # Off the list by itself, once the draw that hung has ended.
        log.wait_for(lambda: not real.is_drawn(draft))

    assert log.times("draft") == [0.0]
    (warning,) = logged(caplog, "ledfx.drawing")
    assert "draft" in warning.getMessage()


def test_remove_waits_for_the_draw_that_runs(real: Drawing) -> None:
    log = Log(lambda: 0.0)
    hang = Hang(log, "light")
    light = Drawn("light", hang.draw)
    real.add(light)
    assert hang.hangs.wait(WAIT_S)

    # It gives up after its timeout...
    assert not real.remove(light, 0.05)
    # ...and returns once the draw ends.
    threading.Timer(0.05, hang.let_go.set).start()
    assert real.remove(light, WAIT_S)
    assert not real.is_drawn(light)


def test_a_draw_is_waited_for_from_when_it_began(real: Drawing) -> None:
    hang = Hang(Log(lambda: 0.0), "light")
    light = Drawn("light", hang.draw)
    assert real.has_run_for(light) == 0
    real.add(light)
    assert hang.hangs.wait(WAIT_S)
    time.sleep(0.5)
    assert real.has_run_for(light) >= 0.5

    asked_at = time.perf_counter()
    assert not real.remove(light, 0.5)
    assert time.perf_counter() - asked_at < 0.25

    hang.let_go.set()
    assert real.remove(light, WAIT_S)
    assert real.has_run_for(light) == 0


def test_one_that_hangs_is_not_waited_for_beside_one_that_has_just_begun(
    real: Drawing,
) -> None:
    log = Log(lambda: 0.0)
    hanging, quick = Hang(log, "hanging"), Hang(log, "quick")
    lights = [Drawn("hanging", hanging.draw), Drawn("quick", quick.draw)]
    real.add(lights[0])
    assert hanging.hangs.wait(WAIT_S)
    time.sleep(1)
    real.add(lights[1])
    assert quick.hangs.wait(WAIT_S)
    threading.Timer(0.05, quick.let_go.set).start()

    asked_at = time.perf_counter()
    assert real.remove_all(lights, 1) == [lights[0]]
    assert time.perf_counter() - asked_at < 0.6
    hanging.let_go.set()


def test_one_added_again_while_its_draw_hangs_comes_back_after_it(
    real: Drawing,
) -> None:
    log = Log(lambda: 0.0)
    hang = Hang(log, "light")
    light = Drawn("light", hang.draw)
    real.add(light)
    assert hang.hangs.wait(WAIT_S)
    assert not real.remove(light, 0.01)

    real.add(light)  # returns at once
    hang.let_go.set()

    log.wait_for(lambda: len(log.times("light")) >= 3)
    assert real.is_drawn(light)


def test_one_that_was_done_when_it_was_added_again_is_drawn_again(
    real: Drawing,
) -> None:
    log = Log(lambda: 0.0)
    began, let_go = threading.Event(), threading.Event()

    def draw() -> None:
        log.note("light")
        began.set()
        let_go.wait(WAIT_S)

    light = Drawn("light", draw)
    real.add(light)
    assert began.wait(WAIT_S)
    assert not real.remove(light, 0.01)
    real.add(light)
    let_go.set()

    log.wait_for(lambda: len(log.drawn) == 2)
    assert real.remove(light, WAIT_S)
    # Drawn once more, and not again after that.
    assert len(log.drawn) == 2


def test_one_that_finds_that_it_is_done_while_it_is_added_is_drawn_again(
    real: Drawing,
) -> None:
    """It was never taken off: its draw ends it."""
    log = Log(lambda: 0.0)
    began, let_go = threading.Event(), threading.Event()

    def draw() -> None:
        log.note("draft")
        began.set()
        let_go.wait(WAIT_S)

    draft = Drawn("draft", draw)
    real.add(draft)
    assert began.wait(WAIT_S)
    real.add(draft)
    let_go.set()

    log.wait_for(lambda: len(log.drawn) == 2)
    log.wait_for(lambda: not real.is_drawn(draft))
    assert len(log.drawn) == 2


def test_one_that_takes_itself_off_does_not_wait_for_its_own_draw(
    real: Drawing,
) -> None:
    log = Log(lambda: 0.0)
    removed: list[bool] = []

    def draw() -> float:
        removed.append(real.remove(light, 0.2))
        log.note("light")
        return 0.0

    light = Drawn("light", draw)
    real.add(light)
    log.wait_for(lambda: len(log.drawn) == 1)

    assert real.remove(light, WAIT_S)
    assert removed == [True]


def test_several_are_taken_off_together(real: Drawing) -> None:
    """Both draws hang, so each has a thread. The wait is for the last to end."""
    began = {name: threading.Event() for name in ("first", "last")}
    let_go = {name: threading.Event() for name in ("first", "last")}

    def light(name: str) -> Drawn:
        def draw() -> float:
            began[name].set()
            let_go[name].wait(WAIT_S)
            return 0.0

        return Drawn(name, draw)

    first, last = lights = [light("first"), light("last")]
    for one in lights:
        real.add(one)
    assert all(event.wait(WAIT_S) for event in began.values())

    assert real.remove_all(lights, 0.01) == [first, last]
    threading.Timer(0.1, let_go["first"].set).start()
    threading.Timer(0.3, let_go["last"].set).start()
    assert real.remove_all(lights, WAIT_S) == []
    assert let_go["last"].is_set()


def wait_for_the_threads_to_end(real: Drawing) -> None:
    """A thread that ends tells nobody."""
    give_up_at = time.perf_counter() + WAIT_S
    while real.thread_count():
        assert time.perf_counter() < give_up_at, "a drawing thread goes on"
        time.sleep(0.005)


def test_a_stop_draws_nothing_more_and_does_not_wait_for_a_hang(
    real: Drawing,
) -> None:
    log = Log(lambda: 0.0)
    hang = Hang(log, "stuck")
    real.add(Drawn("stuck", hang.draw))
    light = scripted(log, "light", [0.01] * 10_000)
    real.add(light)
    assert hang.hangs.wait(WAIT_S)

    assert not real.stop(0.05)
    drawn = len(log.times("light"))
    real.add(light)
    hang.let_go.set()
    assert real.stop(WAIT_S)

    assert len(log.times("light")) <= drawn + 1
    wait_for_the_threads_to_end(real)


def test_a_core_has_threads_give_way_to_each_other_sooner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Beside late work that computes, each frame waits for the interpreter lock."""
    set_interval = MagicMock()
    monkeypatch.setattr(sys, "setswitchinterval", set_interval)
    monkeypatch.setattr(LogQueue, "install", MagicMock())

    LedFxCore(str(tmp_path), offline_mode=True).loop.close()

    set_interval.assert_called_once_with(SWITCH_INTERVAL_S)


@pytest.mark.parametrize("has_lights", [True, False])
def test_the_lights_are_drawn_during_a_change_of_many(
    real: Drawing, monkeypatch: pytest.MonkeyPatch, has_lights: bool
) -> None:
    if has_lights:
        real.add(Drawn("light", lambda: WAIT_S))
    clock = HandClock()
    slept: list[float] = []
    monkeypatch.setattr(
        drawing, "time", SimpleNamespace(perf_counter=clock, sleep=slept.append)
    )
    changed = []
    for light in real.in_turns(range(6)):
        clock.now += 0.6 * WORKS_FOR_S
        changed.append(light)
    assert changed == [0, 1, 2, 3, 4, 5]
    assert slept == ([DRAWS_FOR_S] * 2 if has_lights else [])


def test_a_change_of_many_sleeps_no_longer_than_it_works(
    real: Drawing, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A sleep ends late while the drawing has no time to spare."""
    real.add(Drawn("light", lambda: WAIT_S))
    clock = HandClock()
    began, slept = clock.now, 0

    def sleep(_seconds: float) -> None:
        nonlocal slept
        slept += 1
        clock.now += 4 * WORKS_FOR_S

    monkeypatch.setattr(
        drawing, "time", SimpleNamespace(perf_counter=clock, sleep=sleep)
    )
    for _ in real.in_turns(range(20)):
        clock.now += WORKS_FOR_S
    worked = 20 * WORKS_FOR_S
    assert slept > 1
    assert clock.now - began <= 2 * worked + 5 * WORKS_FOR_S


def test_a_change_of_many_sleeps_no_more_after_one_that_ended_late(
    real: Drawing, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Then the lights have no time to spare, and sleeps would only hold LedFx up."""
    real.add(Drawn("light", lambda: WAIT_S))
    clock = HandClock()
    slept_for = [DRAWS_FOR_S, 2 * ENDED_LATE_S]

    def sleep(_seconds: float) -> None:
        clock.now += slept_for.pop(0)

    monkeypatch.setattr(
        drawing, "time", SimpleNamespace(perf_counter=clock, sleep=sleep)
    )
    for _ in real.in_turns(range(100)):
        clock.now += WORKS_FOR_S
    assert slept_for == []


# ---- a computer that has run out of resources


class Refusing:
    """Refuses the first calls with error, and passes on the others."""

    def __init__(self, error: Exception, times: int = 1) -> None:
        self.error = error
        self.times = times
        self.asked = 0
        self.has_refused = threading.Event()

    def __call__(self) -> None:
        self.asked += 1
        if self.asked <= self.times:
            self.has_refused.set()
            raise self.error


def test_a_hang_is_noticed_after_an_error_on_the_watch(
    real: Drawing, monkeypatch: pytest.MonkeyPatch
) -> None:
    refuse = Refusing(RuntimeError("a bug"))

    def wait(seconds: float) -> None:
        refuse()
        time.sleep(seconds)

    monkeypatch.setattr(real, "_never", SimpleNamespace(wait=wait))
    log = Log(lambda: 0.0)
    real.add(scripted(log, "light", [0.01] * 10_000))
    assert refuse.has_refused.wait(WAIT_S)

    hang = Hang(log, "hangs")
    real.add(Drawn("hangs", hang.draw))
    assert hang.hangs.wait(WAIT_S)
    before = len(log.times("light"))
    log.wait_for(lambda: len(log.times("light")) >= before + 20)
    hang.let_go.set()


def test_no_error_ends_a_drawing_thread(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    refuse = Refusing(RuntimeError("a bug"), 3)
    lights = Drawing()
    due_sooner = lights._lanes[_LaneName.MAIN].due_sooner
    wait = due_sooner.wait

    def refuse_or_wait(seconds: float) -> bool:
        refuse()
        return wait(seconds)

    monkeypatch.setattr(due_sooner, "wait", refuse_or_wait)
    log = Log(lambda: 0.0)
    with caplog.at_level(logging.WARNING, logger="ledfx.drawing"):
        lights.add(scripted(log, "light", [0.01] * 10_000))
        log.wait_for(lambda: len(log.drawn) >= 20)
    lights.stop(WAIT_S)

    assert len(caplog.records) == 1


def test_a_draw_that_would_end_its_thread_does_not(real: Drawing) -> None:
    """As a library's panic, which is no Exception."""
    log = Log(lambda: 0.0)

    def draw() -> float:
        log.note("light")
        if len(log.times("light")) == 1:
            raise SystemExit
        return 0.01

    real.add(Drawn("light", draw))
    real.add(scripted(log, "other", [0.01] * 10_000))

    log.wait_for(lambda: min(len(log.times(n)) for n in ("light", "other")) >= 5)


@pytest.fixture
def refused_threads(monkeypatch: pytest.MonkeyPatch) -> dict[str, Refusing]:
    """What refuses to start a thread, by the name of the thread."""
    refused: dict[str, Refusing] = {}
    start = threading.Thread.start

    def start_or_refuse(thread: threading.Thread) -> None:
        if thread.name in refused:
            refused[thread.name]()
        start(thread)

    monkeypatch.setattr(threading.Thread, "start", start_or_refuse)
    return refused


@pytest.mark.parametrize("name", ["Drawing 1", "Drawing watch"])
def test_a_light_can_be_added_again_when_no_thread_would_start(
    real: Drawing, refused_threads: dict[str, Refusing], name: str
) -> None:
    refused_threads[name] = Refusing(RuntimeError("can't start new thread"))
    log = Log(lambda: 0.0)
    light = scripted(log, "light", [0.01] * 10_000)
    with pytest.raises(RuntimeError, match="can't start"):
        real.add(light)

    real.add(light)

    log.wait_for(lambda: len(log.drawn) >= 5)


def test_late_work_gets_its_thread_later_when_it_would_not_start(
    real: Drawing, refused_threads: dict[str, Refusing]
) -> None:
    refused_threads["Drawing slow lights"] = Refusing(RuntimeError("no thread"), 2)
    log = Log(lambda: 0.0)

    def slow() -> float:
        log.note("slow")
        time.sleep(QUICK_DRAW_S * 3)
        return 0.01

    real.add(Drawn("slow", slow))
    real.add(scripted(log, "light", [0.01] * 10_000))

    log.wait_for(lambda: any(is_late(thread) for thread in log.threads))
    before = len(log.times("light"))
    log.wait_for(lambda: len(log.times("light")) >= before + 20)


def test_the_others_go_on_when_the_thread_after_a_hang_starts_later(
    real: Drawing, refused_threads: dict[str, Refusing]
) -> None:
    refused_threads["Drawing 1 after hang"] = Refusing(RuntimeError("no thread"), 2)
    log = Log(lambda: 0.0)
    hang = Hang(log, "hangs")
    real.add(Drawn("hangs", hang.draw))
    real.add(scripted(log, "light", [0.01] * 10_000))

    assert hang.hangs.wait(WAIT_S)
    before = len(log.times("light"))
    log.wait_for(lambda: len(log.times("light")) >= before + 20)
    hang.let_go.set()


# ---- a wait that ends early


def test_one_due_sooner_ends_the_wait(real: Drawing) -> None:
    """However the thread that draws and the one that adds meet."""
    log = Log(time.perf_counter)
    real.add(scripted(log, "waits", [60.0]))
    log.wait_for(lambda: len(log.drawn) == 1)
    for number in range(200):
        real.add(scripted(log, str(number), [None]))
        if number % 2:  # it may not wait yet, or do so for a while
            time.sleep(0.001)
        log.wait_for(lambda n=str(number): len(log.times(n)) == 1)


def test_the_threads_end_though_the_next_draw_is_far_off(real: Drawing) -> None:
    log = Log(lambda: 0.0)
    light = scripted(log, "light", [60.0])
    real.add(light)
    log.wait_for(lambda: len(log.drawn) == 1)
    assert real.remove(light, WAIT_S)
    wait_for_the_threads_to_end(real)


def test_a_thread_ends_with_its_last_light_while_another_draws_on(
    real: Drawing,
) -> None:
    log = Log(lambda: 0.0)
    hang = Hang(log, "hangs")
    hangs, light = Drawn("hangs", hang.draw), scripted(log, "light", [60.0])
    real.add(hangs)
    assert hang.hangs.wait(WAIT_S)
    real.add(light)
    log.wait_for(lambda: len(log.times("light")) == 1)
    ends = time.monotonic() + WAIT_S / 5  # before the hang ends by itself
    while real._lanes[_LaneName.MAIN].sleeper is None and time.monotonic() < ends:
        time.sleep(0.001)
    assert real.remove(light, WAIT_S)
    try:
        while real.thread_count() > 1 and time.monotonic() < ends:
            time.sleep(0.001)
        assert real.thread_count() == 1  # the one that hangs
    finally:
        hang.let_go.set()


def test_the_threads_end_with_the_last_draw(real: Drawing) -> None:
    """One of them still waits for a light that was taken off before that."""
    log = Log(lambda: 0.0)
    hang = Hang(log, "hangs")
    hangs, light = Drawn("hangs", hang.draw), scripted(log, "light", [60.0])
    real.add(hangs)
    assert hang.hangs.wait(WAIT_S)
    real.add(light)  # drawn on a new thread, once the first one hangs
    log.wait_for(lambda: len(log.times("light")) == 1)
    assert real.remove(light, WAIT_S)
    assert not real.remove(hangs, 0)

    hang.let_go.set()
    wait_for_the_threads_to_end(real)


def test_the_threads_end_when_nothing_is_left(real: Drawing) -> None:
    log = Log(lambda: 0.0)
    real.add(scripted(log, "once", [None]))
    log.wait_for(lambda: len(log.drawn) == 1)
    wait_for_the_threads_to_end(real)
