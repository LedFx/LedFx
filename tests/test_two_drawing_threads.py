"""Two threads that draw the lights (ledfx/drawing.py): when there is a second one, and
that each light keeps its frames, whatever the others do.

Rates run on the clock of tests/test_drawing.py; hangs, removals and stopping run on
real threads."""

import itertools
import logging
import math
import random
import threading
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from unittest.mock import MagicMock

import pytest

from ledfx import drawing
from ledfx.drawing import (
    COMPARE_FOR_S,
    COUNT_ANEW_AFTER_S,
    COUNT_WORK_FOR_S,
    HANG_AFTER_S,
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
# From the start: one thread is full for this long, then two draw for as long, and stay.
SETTLED_S = 2 * COMPARE_FOR_S + 0.1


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
    try:
        log.wait_for(lambda: clock() > 2)
        assert set(log.threads) == {"Drawing 1"}

        gil_is_on = True
        switched_on = clock()  # it runs on while this thread waits for its turn
        log.wait_for(lambda: clock() > switched_on + 2)
        assert set(log.threads) == {"Drawing 1", "Drawing 2"}

        gil_is_on = False
        switched_off = clock()
        log.wait_for(lambda: clock() > switched_off + 2)
        assert len(threads_since(log, switched_off + 0.1)) == 1
    finally:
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
    log = drawn_until(log, 4)

    first = log.threads.index("Drawing 2")
    assert log.drawn[first][1] == pytest.approx(COMPARE_FOR_S, abs=0.1)
    assert not any(is_late(thread) for thread in log.threads)
    assert seconds_with_two(log) == [1, 2, 3]
    frames = frames_since(log, 1.1)
    assert min(frames.values()) >= 2.9 / FRAME_S * 0.95, frames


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
    log.wait_for(lambda: clock() > SETTLED_S)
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


def seconds_with_two(log: Log) -> list[int]:
    """The whole seconds in which two threads drew."""
    drew: defaultdict[int, set[str]] = defaultdict(set)
    for (_, when), thread in zip(log.drawn, log.threads, strict=False):
        if not is_late(thread):
            drew[int(when)].add(thread)
    return [second for second, threads in sorted(drew.items()) if len(threads) > 1]


def threads_since(log: Log, when: float) -> set[str]:
    return {
        thread
        for (_, drawn_at), thread in zip(log.drawn, log.threads, strict=False)
        if drawn_at >= when
    }


def longest_pause(log: Log, name: str, since: float) -> float:
    times = [when for when in log.times(name) if when >= since]
    return max(b - a for a, b in itertools.pairwise(times))


@pytest.mark.parametrize("step", [None, 1 / 64], ids=["exact", "as Windows counts"])
def test_the_second_thread_stays_while_one_would_be_nearly_full(
    clock: FakeClock,
    faked: Drawing,
    monkeypatch: pytest.MonkeyPatch,
    step: float | None,
) -> None:
    """Five lights keep one thread busy for 75% of the time. Without the second, one
    more light would make it late again. Windows counts processor time in steps."""
    if step is not None:
        exact = clock.processor_time
        monkeypatch.setattr(faked, "_processor_time", lambda: exact() // step * step)
    log = Log(clock)
    for number in range(10):
        each = light(log, str(number), computes(clock, 0.0012))
        faked.add(each if number < 5 else ends_at(each, clock, SETTLED_S))
    clock.start()
    log.wait_for(lambda: clock() > 9)
    assert threads_since(log, 8) == {"Drawing 1", "Drawing 2"}


def test_one_goes_on_when_the_other_goes(clock: FakeClock) -> None:
    """It waits for the one that sleeps until the next frame. If that goes instead of
    drawing it, somebody has to say so."""
    log = Log(clock)
    shared = DrawingOnTheClock(clock, cores=4, gil_is_on=lambda: clock() < 3)
    shared.add(light(log, "stays", computes(clock, 0.0012)))
    for number in range(9):
        each = light(log, str(number), computes(clock, 0.0012))
        shared.add(ends_at(each, clock, SETTLED_S))
    clock.start()
    log.wait_for(lambda: clock() > 4)
    assert shared.stop(WAIT_S)

    assert "Drawing 2" in log.threads
    assert len(threads_since(log, 3.1)) == 1
    assert longest_pause(log, "stays", since=SETTLED_S + 0.1) <= FRAME_S * 1.1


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
        faked.add(ends_at(each, clock, SETTLED_S))
    clock.start()
    log.wait_for(lambda: clock() > 3)

    assert threads_since(log, SETTLED_S + 0.1) == {"Drawing 1", "Drawing 2"}
    assert longest_pause(log, "often", since=SETTLED_S + 0.1) <= 0.003


def test_a_second_thread_that_had_nothing_to_do_comes_back_at_once(
    clock: FakeClock, faked: Drawing
) -> None:
    log = Log(clock)
    lights = [light(log, str(number), computes(clock, 0.0012)) for number in range(10)]
    threads_before: list[int] = []

    def stays() -> float:
        """Longer once, while the others go: the second thread finds nothing to do."""
        log.note("stays")
        has_just_settled = SETTLED_S <= clock() < SETTLED_S + 0.02
        clock.work(0.02 if has_just_settled else 0.006)
        if clock() > SETTLED_S + 0.2 and not threads_before:
            threads_before.append(faked.thread_count())
            for each in lights:
                faked.add(each)
        return 0.002

    faked.add(Drawn("stays", stays))
    for each in lights:
        faked.add(ends_at(each, clock, SETTLED_S))
    clock.start()
    log.wait_for(lambda: clock() > SETTLED_S + 0.3)

    assert threads_before == [1]
    assert threads_since(log, SETTLED_S + 0.21) == {"Drawing 1", "Drawing 2"}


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
            clock.work(0.0038)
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
    log.wait_for(lambda: clock() > SETTLED_S)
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
    log.wait_for(lambda: clock() > 23)

    second = log.threads.index(next(t for t in log.threads if t != log.threads[0]))
    assert 21 <= log.drawn[second][1] <= 22.1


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
        return FRAME_S - 0.0015 if clock() < SETTLED_S else 60.0

    for number in range(8):
        faked.add(Drawn(str(number), draw))
    log = Log(clock)
    faked.add(light(log, "often", computes(clock, 0.002)))
    clock.start()
    # One waits for those that are far off, while the other draws what is due before.
    log.wait_for(lambda: clock() > SETTLED_S + 0.5)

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
        return FRAME_S - 0.0015 if clock() < SETTLED_S else None

    for number in range(8):
        faked.add(Drawn(str(number), ends))

    def draw_long() -> float | None:
        if clock() < SETTLED_S + 0.2:
            return SETTLED_S + 0.2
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


# Whether two draw more is tried out.


def at_rate(
    log: Log, clock: FakeClock, name: str, rate: int, takes: Callable[[], float]
) -> Drawn:
    """As Virtual.draw_frame counts: the next frame is due from when this one was, and
    what a frame is late beyond 1 ms is lost."""
    due = 0.0

    def draw() -> float:
        nonlocal due
        log.note(name)
        frame_at = max(min(clock(), due), clock() - 0.001)
        takes()
        due_in = max(0.001, frame_at + 1 / rate - clock())
        due = clock() + due_in
        return due_in

    return Drawn(name, draw)


def in_python(clock: FakeClock, faked: Drawing, seconds: float) -> Callable[[], float]:
    """As the draws of small lights: only one thread at a time gets on, and handing over
    to the other costs time too. Two threads draw a sixth less than one."""

    def takes() -> float:
        beside_another = len(faked._lanes[_LaneName.MAIN].threads) > 1
        return waits(clock, seconds * (2.4 if beside_another else 1), seconds)()

    return takes


def drawn_until(log: Log, end: float) -> Log:
    """What was drawn by then. The drawing goes on meanwhile."""
    log.wait_for(lambda: log.clock() > end, within=25)  # a busy computer needs longer
    drawn = zip(list(log.drawn), log.threads, strict=False)
    until_then = Log(log.clock)
    for (name, when), thread in drawn:
        if when < end:
            until_then.drawn.append((name, when))
            until_then.threads.append(thread)
    return until_then


def starts_of_two(log: Log) -> list[int]:
    """The seconds in which a second thread came."""
    seconds = seconds_with_two(log)
    return [second for second in seconds if second - 1 not in seconds]


def test_four_large_matrices_get_all_their_frames(
    clock: FakeClock, faked: Drawing
) -> None:
    """With Smoke, one thread draws 114 of their 120 frames a second. Two draw only 5%
    more, but that is all of them."""
    log = Log(clock)
    for number in range(4):
        smoke = computes(clock, 1 / 114 / 4)
        faked.add(at_rate(log, clock, str(number), 120, smoke))
    clock.start()
    log = drawn_until(log, 20)

    assert sum(when < 1 for _, when in log.drawn) <= 4 * 115
    assert seconds_with_two(log) == list(range(1, 20))
    frames = frames_since(log, 1.1)
    assert min(frames.values()) >= 18.9 * 119, frames


def test_one_thread_goes_on_where_two_draw_less(
    clock: FakeClock, faked: Drawing
) -> None:
    """The second one is tried again 16 s later, then 64, and so on."""
    log = Log(clock)
    for number in range(10):
        takes = in_python(clock, faked, 0.002)
        faked.add(at_rate(log, clock, str(number), 60, takes))
    clock.start()
    log = drawn_until(log, 40)

    assert starts_of_two(log) == pytest.approx([1, 17], abs=1)
    assert len(seconds_with_two(log)) <= 2 * 2


def test_two_that_draw_hardly_more_go(clock: FakeClock, faked: Drawing) -> None:
    """The lights lose frames with both, and the second one costs a processor."""
    log = Log(clock)

    def takes() -> float:
        two_draw = len(faked._lanes[_LaneName.MAIN].threads) > 1
        return waits(clock, 0.0038 if two_draw else 0.002, 0.002)()

    for number in range(10):
        faked.add(at_rate(log, clock, str(number), 60, takes))
    clock.start()
    log = drawn_until(log, 9)

    drawn_in = Counter(int(when) for _, when in log.drawn)
    assert drawn_in[0] < drawn_in[1] < 1.1 * drawn_in[0]
    assert set(seconds_with_two(log)) <= {1, 2}


@pytest.mark.parametrize(
    ("lights", "rate", "takes"),
    [pytest.param(10, 20, 0.003, id="time"), pytest.param(2, 100, 0.0042, id="frames")],
)
def test_no_second_one_is_tried_while_one_has_enough(
    clock: FakeClock, faked: Drawing, lights: int, rate: int, takes: float
) -> None:
    """Enough time, though the lights all want their frame at once and wait for each
    other. Or enough frames, though it is busy nearly all the time."""
    log = Log(clock)
    for number in range(lights):

        def draw(name: str = str(number)) -> float:
            log.note(name)
            due = (int(clock() * rate + 1e-6) + 1) / rate
            computes(clock, takes)()
            return max(0.001, due - clock())

        each = Drawn(str(number), draw)
        if rate == 100:
            each = at_rate(log, clock, str(number), rate, computes(clock, takes))
        faked.add(each)
    clock.start()
    log = drawn_until(log, 10)

    assert not seconds_with_two(log)


def test_two_that_share_the_time_of_one_processor_go(
    clock: FakeClock, faked: Drawing
) -> None:
    """In such a container, they use up its time, and stand still until the next tenth
    of a second begins. Most frames begin on time, but there are fewer than with one."""
    log = Log(clock)

    def takes() -> float:
        two_draw = len(faked._lanes[_LaneName.MAIN].threads) > 1
        since_a_tenth = clock() % 0.1
        if two_draw and since_a_tenth < 0.017:
            clock.move(0.017 - since_a_tenth)
        return computes(clock, 1 / 110 / 4)()

    for number in range(4):
        faked.add(at_rate(log, clock, str(number), 120, takes))
    clock.start()
    log = drawn_until(log, 3.9)

    assert 1 in seconds_with_two(log)
    assert 3 not in seconds_with_two(log)


def test_two_that_help_no_more_go(clock: FakeClock, faked: Drawing) -> None:
    """They draw less than one thread did, so that is tried again."""
    log = Log(clock)
    helps, doesnt_help = computes(clock, 0.002), in_python(clock, faked, 0.002)
    for number in range(10):
        each = at_rate(
            log,
            clock,
            str(number),
            60,
            lambda: helps() if clock() < 10 else doesnt_help(),
        )
        faked.add(each)
    clock.start()
    log = drawn_until(log, 14.9)

    assert seconds_with_two(log)[:9] == list(range(1, 10))
    assert len(threads_since(log, 13.2)) == 1


def test_two_stay_when_each_frame_takes_longer(
    clock: FakeClock, faked: Drawing
) -> None:
    """They draw less than one did before, but one would draw still less now."""
    log = Log(clock)
    for number in range(10):

        def takes() -> float:
            return computes(clock, 0.002 if clock() < 10 else 0.0035)()

        faked.add(at_rate(log, clock, str(number), 60, takes))
    clock.start()
    log = drawn_until(log, 30)

    with_one = set(range(1, 30)) - {*seconds_with_two(log)}
    assert len(with_one) <= 1
    assert threads_since(log, 15) == {"Drawing 1", "Drawing 2"}


def test_two_that_have_just_won_are_soon_compared_again(
    clock: FakeClock, faked: Drawing
) -> None:
    """One thread drew less only as the lights were still being set up."""
    log = Log(clock)

    def takes() -> float:
        if clock() < 3:
            return computes(clock, 0.004)()
        return in_python(clock, faked, 0.002)()

    for number in range(10):
        faked.add(at_rate(log, clock, str(number), 60, takes))
    clock.start()
    log = drawn_until(log, 8.9)

    assert seconds_with_two(log)[:4] == [1, 2, 3, 4]
    assert not {7, 8} & {*seconds_with_two(log)}


def test_they_come_and_go_with_the_music(clock: FakeClock, faked: Drawing) -> None:
    """Two help in the loud half of each 20 s, and need no time to show it again."""
    log = Log(clock)

    def takes() -> float:
        return computes(clock, 0.0026 if clock() % 20 < 10 else 0.0006)()

    for number in range(10):
        faked.add(at_rate(log, clock, str(number), 60, takes))
    clock.start()
    log = drawn_until(log, 59)

    with_two = seconds_with_two(log)
    assert starts_of_two(log) == pytest.approx([1, 21, 41], abs=1)
    assert {8, 9, 28, 29, 48, 49} <= {*with_two}
    assert not {14, 15, 34, 35, 54, 55} & {*with_two}


@pytest.mark.parametrize("added_at", [16.5, 17.5, 18.5])
def test_lights_that_are_added_meanwhile_dont_count_for_two(
    clock: FakeClock, faked: Drawing, added_at: float
) -> None:
    """They are quick, so there are many more frames than before. The second thread is
    tried again at 17 s."""
    log = Log(clock)
    for number in range(10):
        takes = in_python(clock, faked, 0.002)
        faked.add(at_rate(log, clock, str(number), 60, takes))
    quick = [
        at_rate(log, clock, f"quick {number}", 120, in_python(clock, faked, 0.00001))
        for number in range(20)
    ]

    def adds() -> float | None:
        if clock() < added_at:
            return added_at - clock()
        for each in quick:
            faked.add(each)
        return 60.0

    faked.add(Drawn("adds", adds))
    clock.start()
    log = drawn_until(log, added_at + 4)

    assert starts_of_two(log)[1] >= 17
    assert len(threads_since(log, added_at + 2.2)) == 1


@pytest.mark.parametrize("changed_at", [10.5, 11.5, 12.5])
def test_other_settings_meanwhile_dont_count_for_two(
    clock: FakeClock, faked: Drawing, changed_at: float
) -> None:
    """From then on, each frame takes half as long. The second thread is tried again at
    11 s. At 12.5 s one has just won, and then the change brings no try at once."""
    log = Log(clock)

    def takes() -> float:
        return in_python(clock, faked, 0.0036 if clock() < changed_at else 0.0018)()

    lights = [at_rate(log, clock, str(number), 60, takes) for number in range(12)]
    for each in lights:
        faked.add(each)

    def changes() -> float:
        if clock() < changed_at:
            return changed_at - clock()
        faked.has_changed(lights[0])
        return 60.0

    faked.add(Drawn("changes", changes))
    clock.start()
    try_ends_at = 12.1 if changed_at == 12.5 else changed_at + 2.1
    log = drawn_until(log, try_ends_at + 1.7)

    assert starts_of_two(log)[1] >= 11
    since_then = threads_since(log, try_ends_at)
    assert len([thread for thread in since_then if not is_late(thread)]) == 1


@pytest.mark.parametrize(
    ("change", "changed_at"),
    [("effect", 28), ("rate", 28), ("goes", 28), ("ends", 28), ("rate", 17.5)],
)
def test_after_a_change_two_are_tried_again_at_once(
    clock: FakeClock, faked: Drawing, change: str, changed_at: float
) -> None:
    """Not only when the wait is over, which would be at 81 s. At 17.5 s a try runs."""
    log = Log(clock)

    def takes() -> float:
        python = in_python(clock, faked, 0.002)
        return python() if clock() < changed_at else computes(clock, 0.002)()

    lights = [at_rate(log, clock, str(number), 60, takes) for number in range(10)]
    for each in lights:
        faked.add(each)

    def changes() -> float | None:
        if clock() < changed_at:
            return changed_at - clock()
        if change == "ends":
            return None
        if change == "effect":
            faked.draws_something_else(lights[0])
        elif change == "rate":
            faked.has_changed(lights[0])
        else:
            faked.remove(another, 0)
        return 60.0  # it stays, as one that ends is a change too

    another = Drawn("another", lambda: 60.0)
    faked.add(another)
    faked.add(Drawn("changes", changes))
    clock.start()
    log = drawn_until(log, changed_at + 4)

    with_two = seconds_with_two(log)
    before = int(changed_at)
    after = math.ceil(changed_at)
    assert not {before - 2, before - 1} & {*with_two}
    assert {after + 2, after + 3} <= {*with_two}


def changes_every(
    faked: Drawing, clock: FakeClock, seconds: float, light: Drawn, since: float = 0.0
) -> Drawn:
    def changes() -> float:
        if clock() < since:
            return since - clock()
        faked.has_changed(light)
        return seconds

    return Drawn("changes", changes)


@pytest.mark.parametrize("two_help", [True, False])
@pytest.mark.parametrize("seconds", [0.5, 1.5, 2.5])
def test_changes_all_the_time_dont_keep_it_from_a_result(
    clock: FakeClock, faked: Drawing, seconds: float, two_help: bool
) -> None:
    """As with a quick playlist, or while somebody drags a slider."""
    log = Log(clock)
    takes = computes(clock, 0.002) if two_help else in_python(clock, faked, 0.002)
    lights = [at_rate(log, clock, str(number), 60, takes) for number in range(10)]
    for each in lights:
        faked.add(each)
    faked.add(changes_every(faked, clock, seconds, lights[0]))
    clock.start()
    log = drawn_until(log, 16)

    with_two = [second for second in seconds_with_two(log) if second >= 5]
    if two_help:
        assert len(with_two) == 11
    else:
        # The try after 10 s may touch two seconds, and begin again after a change.
        assert len(with_two) <= 4


def test_a_try_can_end_between_two_new_starts_of_the_count() -> None:
    """The latest one, of one thread: the last change that starts the count anew comes
    after a second, then two threads are counted, then one."""
    assert COMPARE_FOR_S + COUNT_WORK_FOR_S + COMPARE_FOR_S < COUNT_ANEW_AFTER_S


@pytest.mark.parametrize("seconds", [0.5, 5.0])
def test_two_that_have_won_stay_over_changes(
    clock: FakeClock,
    faked: Drawing,
    monkeypatch: pytest.MonkeyPatch,
    seconds: float,
) -> None:
    """The lights lose frames with two as well, but with one they would lose half: that
    is tried when its time has come, and not after each change."""
    monkeypatch.setattr(drawing, "TRY_ONE_AFTER_S", 14.0)
    log = Log(clock)
    takes = computes(clock, 0.0038)
    lights = [at_rate(log, clock, str(number), 60, takes) for number in range(10)]
    for each in lights:
        faked.add(each)
    faked.add(changes_every(faked, clock, seconds, lights[0]))
    clock.start()
    log = drawn_until(log, 19)

    drawn_in = Counter(int(when) for name, when in log.drawn if name != "changes")
    slow = [second for second in range(2, 19) if drawn_in[second] < 400]
    assert 1 <= len(slow) <= 2, drawn_in


@pytest.mark.parametrize("two_help", [True, False])
def test_a_change_during_a_try_leaves_the_threads_as_they_were(
    clock: FakeClock, faked: Drawing, two_help: bool
) -> None:
    """Nobody knows yet whether the other number is better."""
    log = Log(clock)
    takes = computes(clock, 0.0038) if two_help else in_python(clock, faked, 0.002)
    lights = [at_rate(log, clock, str(number), 60, takes) for number in range(10)]
    for each in lights:
        faked.add(each)
    lane = faked._lanes[_LaneName.MAIN]
    before_and_after: list[tuple[int, int]] = []

    def changes() -> float:
        if lane.drew_before is None or clock() < 4.5:
            return 0.05
        tried = lane.needs_threads
        faked.has_changed(lights[0])
        before_and_after.append((tried, lane.needs_threads))
        return 60.0

    faked.add(Drawn("changes", changes))
    clock.start()
    drawn_until(log, 18)

    assert before_and_after == [(1, 2) if two_help else (2, 1)]


def test_what_one_drew_before_a_change_says_nothing(
    clock: FakeClock, faked: Drawing, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two draw less now than one did, as each frame takes longer: one isn't tried at once
    for that. It would halve the frames."""
    monkeypatch.setattr(drawing, "WORTH_MOVING_S", 1.0)
    log = Log(clock)

    def takes() -> float:
        return computes(clock, 0.0026 if clock() < 10 else 0.0056)()

    lights = [at_rate(log, clock, str(number), 60, takes) for number in range(14)]
    for each in lights:
        faked.add(each)
    faked.add(changes_every(faked, clock, 60.0, lights[0], since=10.0))
    clock.start()
    log = drawn_until(log, 18)

    drawn_in = Counter(int(when) for _, when in log.drawn)
    assert min(drawn_in[second] for second in range(11, 18)) > 300, drawn_in


@pytest.mark.parametrize("two_help", [True, False])
def test_a_slow_light_beside_them_doesnt_deceive(
    clock: FakeClock, faked: Drawing, two_help: bool
) -> None:
    """It comes back from the thread for late work again and again."""
    log = Log(clock)
    for number in range(10):
        takes = computes(clock, 0.002) if two_help else in_python(clock, faked, 0.002)
        faked.add(at_rate(log, clock, str(number), 60, takes))
    faked.add(at_rate(log, clock, "slow", 60, computes(clock, 0.06)))
    clock.start()
    log = drawn_until(log, 20)

    late = [second for second in seconds_with_two(log) if second >= 5]
    assert len(late) >= 14 if two_help else len(late) <= 4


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
