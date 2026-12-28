"""Two threads that draw the lights (ledfx/drawing.py): when there is a second one, and
that each light keeps its frames, whatever the others do.

Rates run on the clock of tests/test_drawing.py; hangs, removals and stopping run on
real threads."""

import itertools
import logging
import random
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from unittest.mock import MagicMock

import pytest

from ledfx import drawing
from ledfx.drawing import (
    HANG_AFTER_S,
    MAKE_ROOM_AFTER_S,
    QUICK_DRAW_S,
    WORTH_MOVING_S,
    Drawing,
    Drawn,
    _LaneName,
    most_threads,
)
from tests.test_drawing import (
    WAIT_S,
    DrawingOnTheClock,
    DueSoonerOnTheClock,
    FakeClock,
    Log,
    is_late,
)

FRAME_S = 0.008  # 125 a second


@pytest.fixture(autouse=True)
def on_any_system(monkeypatch: pytest.MonkeyPatch) -> None:
    """What two threads do is tested also where LedFx keeps to one."""
    monkeypatch.setattr(drawing, "A_SECOND_THREAD_HELPS", True)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def faked(clock: FakeClock) -> Iterator[Drawing]:
    on_its_clock = DrawingOnTheClock(clock, cores=4)
    yield on_its_clock
    clock.start()
    assert on_its_clock.stop(WAIT_S)


@pytest.fixture
def real() -> Iterator[Drawing]:
    in_real_time = Drawing(cores=4)
    yield in_real_time
    in_real_time.stop(WAIT_S)


def light(log: Log, name: str, takes: Callable[[], float]) -> Drawn:
    """A light at 125 frames a second. takes draws it, and returns how long it took."""

    def draw() -> float:
        log.note(name)
        return max(0.001, FRAME_S - takes())

    return Drawn(name, draw)


def computes(clock: FakeClock, seconds: float) -> Callable[[], float]:
    def takes() -> float:
        clock.work(seconds)
        return seconds

    return takes


def waits(clock: FakeClock, seconds: float, works: float = 0.0) -> Callable[[], float]:
    """Computes only for as long as works says."""

    def takes() -> float:
        clock.work(works)
        clock.move(seconds - works)
        return seconds

    return takes


def frames_since(log: Log, when: float) -> Counter[str]:
    return Counter(name for name, drawn_at in log.drawn if drawn_at >= when)


@pytest.mark.parametrize(
    ("cores", "threads"), [(1, 1), (2, 1), (3, 2), (4, 2), (24, 2)]
)
def test_a_small_computer_keeps_to_one_thread(cores: int, threads: int) -> None:
    assert most_threads(_LaneName.MAIN, True, cores) == threads
    assert most_threads(_LaneName.MAIN, False, cores) == 1
    assert most_threads(_LaneName.LATE, True, cores) == 1


def test_a_system_where_it_doesnt_help_keeps_to_one_thread(
    clock: FakeClock, faked: Drawing, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(drawing, "A_SECOND_THREAD_HELPS", False)
    log = Log(clock)
    for number in range(10):
        faked.add(light(log, str(number), computes(clock, 0.0012)))
    clock.start()
    log.wait_for(lambda: clock() > 3)
    assert set(log.threads) == {"Drawing 1"}


def test_there_is_a_second_thread_only_with_the_interpreter_lock(
    clock: FakeClock,
) -> None:
    """A free-threaded Python switches it on while LedFx runs, and nothing tells."""
    log = Log(clock)
    gil_is_on = False
    shared = DrawingOnTheClock(clock, cores=4, gil_is_on=lambda: gil_is_on)
    for number in range(10):
        shared.add(light(log, str(number), computes(clock, 0.0012)))
    clock.start()
    log.wait_for(lambda: clock() > 2)
    assert set(log.threads) == {"Drawing 1"}

    gil_is_on = True
    switched_on = clock()  # it runs on while this thread waits for its turn
    log.wait_for(lambda: clock() > switched_on + 2)
    assert set(log.threads) == {"Drawing 1", "Drawing 2"}

    gil_is_on = False
    switched_off = clock()
    log.wait_for(lambda: clock() > switched_off + 0.1)
    before = len(log.threads)
    log.wait_for(lambda: clock() > switched_off + 2)
    assert len(set(log.threads[before:])) == 1
    assert shared.stop(WAIT_S)


def test_there_is_one_thread_while_that_is_enough(
    clock: FakeClock, faked: Drawing
) -> None:
    log = Log(clock)
    for number in range(10):
        faked.add(light(log, str(number), computes(clock, 0.0006)))
    clock.start()
    log.wait_for(lambda: clock() > 3)

    assert set(log.threads) == {"Drawing 1"}


def test_a_second_thread_comes_when_one_cant_keep_up(
    clock: FakeClock, faked: Drawing
) -> None:
    """Ten lights take 12 ms for a round of frames, and have 8."""
    log = Log(clock)
    for number in range(10):
        faked.add(light(log, str(number), computes(clock, 0.0012)))
    clock.start()
    log.wait_for(lambda: clock() > 3)

    first = log.threads.index("Drawing 2")
    assert log.drawn[first][1] == pytest.approx(MAKE_ROOM_AFTER_S, abs=0.1)
    assert not any(is_late(thread) for thread in log.threads)
    frames = frames_since(log, 1)
    assert min(frames.values()) >= 2 / FRAME_S * 0.95, frames


def test_without_a_second_thread_all_get_slower_together(clock: FakeClock) -> None:
    log = Log(clock)
    alone = DrawingOnTheClock(clock, cores=2)
    for number in range(10):
        alone.add(light(log, str(number), computes(clock, 0.0012)))
    clock.start()
    log.wait_for(lambda: clock() > 3)
    assert alone.stop(WAIT_S)

    assert set(log.threads) == {"Drawing 1"}
    frames = frames_since(log, 1)
    assert max(frames.values()) - min(frames.values()) <= 2, frames


def test_the_second_thread_goes_when_one_is_enough_again(
    clock: FakeClock, faked: Drawing
) -> None:
    log = Log(clock)
    lights = [light(log, str(number), computes(clock, 0.0012)) for number in range(10)]
    for each in lights:
        faked.add(each)
    clock.start()
    log.wait_for(lambda: clock() > 2)
    assert "Drawing 2" in log.threads
    for each in lights[3:]:
        faked.remove(each, WAIT_S)
    since = clock()
    log.wait_for(lambda: clock() > since + 6)

    last = [
        thread
        for (_, when), thread in zip(log.drawn, log.threads, strict=False)
        if when > since + 5
    ]
    assert len(set(last)) == 1
    assert faked.thread_count() == 1


def ends_at(drawn: Drawn, clock: FakeClock, end: float) -> Drawn:
    """It takes itself off the list then."""
    return Drawn(drawn.name, lambda: drawn.draw() if clock() < end else None)


def threads_since(log: Log, when: float) -> set[str]:
    return {
        thread
        for (_, drawn_at), thread in zip(log.drawn, log.threads, strict=False)
        if drawn_at >= when
    }


def longest_pause(log: Log, name: str, since: float) -> float:
    times = [when for when in log.times(name) if when >= since]
    return max(b - a for a, b in itertools.pairwise(times))


def test_the_second_thread_stays_while_one_would_be_nearly_full(
    clock: FakeClock, faked: Drawing
) -> None:
    """Five lights keep one thread busy for 75% of the time. Without the second, one
    more light would make it late again."""
    log = Log(clock)
    for number in range(10):
        each = light(log, str(number), computes(clock, 0.0012))
        faked.add(each if number < 5 else ends_at(each, clock, 1.5))
    clock.start()
    log.wait_for(lambda: clock() > 9)
    assert threads_since(log, 8) == {"Drawing 1", "Drawing 2"}


def test_one_goes_on_when_the_other_goes(clock: FakeClock) -> None:
    """It waits for the one that sleeps until the next frame. If that goes instead of
    drawing it, somebody has to say so."""
    log = Log(clock)
    shared = DrawingOnTheClock(clock, cores=4, gil_is_on=lambda: clock() < 2)
    shared.add(light(log, "stays", computes(clock, 0.0012)))
    for number in range(9):
        each = light(log, str(number), computes(clock, 0.0012))
        shared.add(ends_at(each, clock, 1.5))
    clock.start()
    log.wait_for(lambda: clock() > 3)
    assert shared.stop(WAIT_S)

    assert "Drawing 2" in log.threads
    assert len(threads_since(log, 2.1)) == 1
    assert longest_pause(log, "stays", since=1.6) <= FRAME_S * 1.1


def test_a_quick_light_doesnt_wait_for_the_other_thread_to_wake_up(
    clock: FakeClock, faked: Drawing
) -> None:
    """That sleeps until the next frame of a light with a low rate."""
    log = Log(clock)

    def seldom() -> float:
        log.note("seldom")
        return 0.018

    def often() -> float:
        log.note("often")
        clock.work(0.0001)
        return 0.002

    faked.add(Drawn("seldom", seldom))
    faked.add(Drawn("often", often))
    for number in range(10):
        each = light(log, str(number), computes(clock, 0.0012))
        faked.add(ends_at(each, clock, 1.5))
    clock.start()
    log.wait_for(lambda: clock() > 2.4)

    assert threads_since(log, 1.6) == {"Drawing 1", "Drawing 2"}
    assert longest_pause(log, "often", since=1.6) <= 0.003


def test_a_second_thread_that_had_nothing_to_do_comes_back_at_once(
    clock: FakeClock, faked: Drawing
) -> None:
    log = Log(clock)
    lights = [light(log, str(number), computes(clock, 0.0012)) for number in range(10)]
    threads_before: list[int] = []

    def stays() -> float:
        """Longer once, while the others go: the second thread finds nothing to do."""
        log.note("stays")
        clock.work(0.02 if 1.5 <= clock() < 1.52 else 0.006)
        if clock() > 1.7 and not threads_before:
            threads_before.append(faked.thread_count())
            for each in lights:
                faked.add(each)
        return 0.002

    faked.add(Drawn("stays", stays))
    for each in lights:
        faked.add(ends_at(each, clock, 1.5))
    clock.start()
    log.wait_for(lambda: clock() > 1.8)

    assert threads_before == [1]
    assert threads_since(log, 1.71) == {"Drawing 1", "Drawing 2"}


def test_two_threads_with_time_to_spare_make_no_light_late_work(
    clock: FakeClock, faked: Drawing
) -> None:
    """All lights are due together. Two take 4.5 ms, and the others wait for both; then
    both threads have nothing to do for 1.4 ms. Each works for 76% of the time."""
    log = Log(clock)
    period = 0.0059

    def next_round(after: float) -> float:
        return period - clock() % period + after

    def dear(name: str) -> Drawn:
        def draw() -> float:
            log.note(name)
            clock.work(0.0045)
            return next_round(after=0)

        return Drawn(name, draw)

    def quick(name: str) -> Drawn:
        def draw() -> float:
            log.note(name)
            return next_round(after=0.00001)

        return Drawn(name, draw)

    for number in range(2):
        faked.add(dear(f"dear {number}"))
    for number in range(20):
        faked.add(quick(f"quick {number}"))
    clock.start()
    log.wait_for(lambda: clock() > 4)

    assert set(log.threads) == {"Drawing 1", "Drawing 2"}


def test_waiting_for_the_other_thread_makes_no_light_late_work(
    clock: FakeClock, faked: Drawing
) -> None:
    """Python's interpreter lock goes from one thread to the other. By the clock, each of
    these lights would look dear in turn, and one would be drawn beside the others all
    the time, with many times their frames."""
    log = Log(clock)
    works = WORTH_MOVING_S * 0.75

    def takes() -> float:
        beside_another = faked.thread_count() > 1
        return waits(clock, works * 2.3 if beside_another else works, works)()

    for number in range(12):
        faked.add(light(log, str(number), takes))
    clock.start()
    log.wait_for(lambda: clock() > 10)

    assert set(log.threads) == {"Drawing 1", "Drawing 2"}
    frames = frames_since(log, 1)
    assert max(frames.values()) - min(frames.values()) <= 3, frames


def test_one_that_waits_for_something_else_is_late_work(
    clock: FakeClock, faked: Drawing
) -> None:
    """It computes nothing, but its thread draws no other light meanwhile."""
    log = Log(clock)
    for number in range(12):
        faked.add(light(log, str(number), computes(clock, 0.001)))
    clock.start()
    log.wait_for(lambda: clock() > 1)
    faked.add(light(log, "waits", waits(clock, QUICK_DRAW_S * 3)))
    since = clock()
    log.wait_for(lambda: clock() > since + 6)

    on = {
        thread
        for (name, when), thread in zip(log.drawn, log.threads, strict=False)
        if name == "waits" and when > since + 1
    }
    assert any(is_late(thread) for thread in on)
    frames = frames_since(log, since)
    del frames["waits"]
    assert min(frames.values()) >= 6 / FRAME_S * 0.85, frames


def test_a_dear_light_leaves_the_quick_ones_their_frames(
    clock: FakeClock, faked: Drawing
) -> None:
    log = Log(clock)
    faked.add(light(log, "dear", computes(clock, 0.02)))
    for number in range(12):
        faked.add(light(log, str(number), computes(clock, 0.0005)))
    clock.start()
    log.wait_for(lambda: clock() > 4)

    frames = frames_since(log, 1)
    assert frames["dear"] >= 3 / 0.021 * 0.8
    del frames["dear"]
    assert min(frames.values()) >= 3 / FRAME_S * 0.9, frames


def test_it_comes_as_soon_after_a_quiet_time(clock: FakeClock, faked: Drawing) -> None:
    """The pauses before don't count."""
    log = Log(clock)

    def takes() -> float:
        cost = 0.0003 if clock() < 20 else 0.0015
        clock.work(cost)
        return cost

    for number in range(10):
        faked.add(light(log, str(number), takes))
    clock.start()
    log.wait_for(lambda: clock() > 22)

    second = log.threads.index(next(t for t in log.threads if t != log.threads[0]))
    assert 20.5 <= log.drawn[second][1] < 21.5


def test_one_due_soon_doesnt_wait_for_the_thread_that_sleeps(
    clock: FakeClock, faked: Drawing
) -> None:
    """One thread sleeps until the next light is due, while the other ends a draw whose
    light is due before that."""
    log = Log(clock)
    late_by: list[float] = []
    for number in range(8):
        faked.add(light(log, str(number), computes(clock, 0.0015)))
    due = 0.0

    def draw() -> float:
        nonlocal due
        now = clock()
        late_by.append(now - due if due else 0.0)
        clock.work(0.002)
        due = clock() + 0.002
        return 0.002

    faked.add(Drawn("often", draw))
    clock.start()
    log.wait_for(lambda: clock() > 3)

    after_the_second_came = late_by[len(late_by) // 2 :]
    assert max(after_the_second_came) < 0.004


def test_only_one_thread_waits_for_the_time(clock: FakeClock, faked: Drawing) -> None:
    """What Windows waits for lets one thread go on, and the other would wait forever."""

    def draw() -> float:
        clock.work(0.0015)
        return FRAME_S - 0.0015 if clock() < 1 else 60.0

    for number in range(8):
        faked.add(Drawn(str(number), draw))
    log = Log(clock)
    faked.add(light(log, "often", computes(clock, 0.002)))
    clock.start()
    # One waits for those that are far off, while the other draws what is due before.
    log.wait_for(lambda: clock() > 1.5)

    assert set(log.threads) == {"Drawing 1", "Drawing 2"}
    waits_for_the_time = faked._lanes[_LaneName.MAIN].due_sooner
    assert isinstance(waits_for_the_time, DueSoonerOnTheClock)
    assert waits_for_the_time.most_at_once == 1


def test_a_light_that_is_added_is_drawn_at_once_beside_a_long_draw(
    clock: FakeClock, faked: Drawing
) -> None:
    """The other thread waits for work, as nothing else was on the list."""
    log = Log(clock)

    def ends() -> float | None:
        clock.work(0.0015)
        return FRAME_S - 0.0015 if clock() < 2 else None

    for number in range(8):
        faked.add(Drawn(str(number), ends))

    def draw_long() -> float | None:
        if clock() < 2.2:
            return 2.2
        assert faked.thread_count() == 2
        log.note("long")
        faked.add(Drawn("added", lambda: log.note("added")))
        clock.work(0.02)
        return None

    faked.add(Drawn("long", draw_long))
    clock.start()
    log.wait_for(lambda: len(log.drawn) == 2)
    assert log.times("added") == log.times("long")


def test_no_second_thread_can_be_started(
    clock: FakeClock,
    faked: Drawing,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    log = Log(clock)
    for number in range(10):
        faked.add(light(log, str(number), computes(clock, 0.0012)))
    monkeypatch.setattr(
        threading.Thread, "start", MagicMock(side_effect=RuntimeError("no more"))
    )
    with caplog.at_level(logging.WARNING, logger="ledfx.drawing"):
        clock.start()
        log.wait_for(lambda: clock() > 3)
    monkeypatch.undo()

    assert set(log.threads) == {"Drawing 1"}
    assert caplog.text.count("could not start one more thread") == 1
    assert "it goes on" not in caplog.text
    frames = frames_since(log, 1)
    assert max(frames.values()) - min(frames.values()) <= 2, frames


# On real threads.


class Watched:
    """Lights that keep both threads busy, and what goes wrong with them."""

    def __init__(self, drawing: Drawing, lights: int) -> None:
        self.frames: Counter[str] = Counter()
        self.threads: set[str] = set()
        self.wrong: list[str] = []
        self._drawing_now: set[str] = set()
        self._removed: set[str] = set()
        self._drawing = drawing
        self.lights = [Drawn(str(n), self._draws(str(n))) for n in range(lights)]
        for each in self.lights:
            drawing.add(each)

    def _draws(self, name: str) -> Callable[[], float]:
        def draw() -> float:
            if name in self._drawing_now:
                self.wrong.append(f"{name} is drawn twice at a time")
            if name in self._removed:
                self.wrong.append(f"{name} is drawn though it was taken off")
            self._drawing_now.add(name)
            time.sleep(0.002)
            self._drawing_now.discard(name)
            self.frames[name] += 1
            self.threads.add(threading.current_thread().name)
            return 0.001

        return draw

    def remove(self, drawn: Drawn) -> None:
        assert self._drawing.remove(drawn, WAIT_S)
        self._removed.add(drawn.name)

    def add(self, drawn: Drawn) -> None:
        self._removed.discard(drawn.name)
        self._drawing.add(drawn)

    def wait_for_two_threads(self) -> None:
        until = time.monotonic() + WAIT_S
        while len(self.threads) < 2 and time.monotonic() < until:
            time.sleep(0.01)
        assert len(self.threads) >= 2

    def all_go_on(self) -> None:
        """Each light gets five more frames."""
        before = self.frames.copy()
        names = [each.name for each in self.lights if each.name not in self._removed]
        until = time.monotonic() + WAIT_S
        while time.monotonic() < until:
            if all(self.frames[name] >= before[name] + 5 for name in names):
                return
            time.sleep(0.005)
        raise AssertionError(self.frames - before)


def test_lights_come_and_go_while_two_threads_draw(real: Drawing) -> None:
    watched = Watched(real, lights=12)
    watched.wait_for_two_threads()
    chance = random.Random(1)
    for _ in range(150):
        some = chance.sample(watched.lights, 4)
        for each in some:
            watched.remove(each)
        time.sleep(chance.random() * 0.003)
        for each in some:
            watched.add(each)
    watched.all_go_on()
    assert not watched.wrong


@pytest.mark.parametrize("hanging", [1, 2, 4])
def test_the_others_go_on_when_some_hang(real: Drawing, hanging: int) -> None:
    """Both threads can hang at the same time."""
    watched = Watched(real, lights=12)
    watched.wait_for_two_threads()
    begun = threading.Semaphore(0)
    ends = threading.Event()

    def hang() -> float | None:
        begun.release()
        ends.wait(WAIT_S)
        return None

    all_hanging = [Drawn(f"hangs {number}", hang) for number in range(hanging)]
    for each in all_hanging:
        real.add(each)
    for _ in range(hanging):
        assert begun.acquire(timeout=WAIT_S)
    time.sleep(HANG_AFTER_S * 2)
    watched.all_go_on()
    assert real.thread_count() <= 3 + hanging
    # Nobody waits for one that has hung for that long.
    assert real.remove_all(all_hanging, HANG_AFTER_S) == all_hanging
    ends.set()
    watched.all_go_on()
    assert not watched.wrong
    until = time.monotonic() + WAIT_S
    while real.thread_count() > 3 and time.monotonic() < until:
        time.sleep(0.01)
    assert real.thread_count() <= 3


def test_a_thread_in_place_of_one_that_hangs_says_so(real: Drawing) -> None:
    watched = Watched(real, lights=12)
    watched.wait_for_two_threads()
    assert watched.threads >= {"Drawing 1", "Drawing 2"}
    hung_on: list[str] = []
    ends = threading.Event()

    def hang() -> float | None:
        hung_on.append(threading.current_thread().name)
        ends.wait(WAIT_S)
        return None

    def in_its_place() -> set[str]:
        # On a slow computer one of the lights may have hung there before.
        place = hung_on[0].partition(" after hang")[0]
        threads = watched.threads.copy()
        return {t for t in threads if t.startswith(f"{place} after hang")} - {*hung_on}

    real.add(Drawn("hangs", hang))
    until = time.monotonic() + WAIT_S
    while not (hung_on and in_its_place()) and time.monotonic() < until:
        time.sleep(0.01)
    ends.set()
    assert in_its_place()


def test_both_threads_end(real: Drawing) -> None:
    watched = Watched(real, lights=12)
    watched.wait_for_two_threads()
    before = {t for t in threading.enumerate() if t.name.startswith("Drawing")}
    assert real.stop(WAIT_S)
    frames = watched.frames.copy()
    for thread in before:
        thread.join(WAIT_S)
        assert not thread.is_alive(), thread.name
    assert watched.frames == frames


def test_both_threads_end_when_the_last_light_goes(real: Drawing) -> None:
    watched = Watched(real, lights=12)
    watched.wait_for_two_threads()
    threads = {t for t in threading.enumerate() if t.name.startswith("Drawing")}
    for each in watched.lights:
        watched.remove(each)
    for thread in threads:
        thread.join(WAIT_S)
        assert not thread.is_alive(), thread.name
    assert real.thread_count() == 0
    watched.add(watched.lights[0])
    until = time.monotonic() + WAIT_S
    drawn = watched.frames["0"]
    while watched.frames["0"] < drawn + 3 and time.monotonic() < until:
        time.sleep(0.005)
    assert watched.frames["0"] >= drawn + 3
