"""Lights drawn on one beat, which the sound gives (ledfx/drawing.py): when each is due,
that all get as many frames when there is too much to draw, and who counts as late.

They run on the clock of tests/test_drawing.py, the sound on a thread of its own, as in
LedFx."""

import logging
import threading
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from itertools import cycle, pairwise

import pytest

from ledfx import drawing
from ledfx.beat import BEAT_S, half_beats_between_frames
from ledfx.drawing import Drawing, Drawn, OnTheBeat, _Lane, _LaneName
from tests.test_drawing import (
    BEHIND,
    WAIT_S,
    DrawingOnTheClock,
    FakeClock,
    Log,
    is_late,
)

# By then, the beat has found the sound, and the drawing its threads.
SETTLED = 4.0


@pytest.fixture(autouse=True)
def on_any_system(monkeypatch: pytest.MonkeyPatch) -> None:
    """What two threads do is tested also where LedFx keeps to one."""
    monkeypatch.setattr(drawing, "A_SECOND_THREAD_HELPS", True)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture(params=[1, 4], ids=["one thread", "two threads"])
def faked(request: pytest.FixtureRequest, clock: FakeClock) -> Iterator[Drawing]:
    on_its_clock = DrawingOnTheClock(clock, cores=request.param)
    yield on_its_clock
    clock.start()
    assert on_its_clock.stop(WAIT_S)


class Lights:
    """Lights whose frames take some time, and when each began."""

    def __init__(self, drawing: Drawing, clock: FakeClock) -> None:
        self.drawing = drawing
        self.clock = clock
        self.log = Log(clock)
        self.blocks: list[float] = []
        self._until = 0.0

    def add(
        self,
        name: str,
        fps: int,
        takes: float = 0.0003,
        *,
        goes_last: bool = False,
        give_or_take: float = 0.0,
    ) -> Drawn:
        turn = OnTheBeat(half_beats_between_frames(fps), goes_last)
        varies = cycle(give_or_take * part for part in (-1, 0.6, 1, -0.6, 0.2, -0.2))

        def draw() -> OnTheBeat | None:
            self.log.note(name)
            self.clock.work(takes + next(varies))
            return turn

        drawn = Drawn(name, draw)
        self.drawing.add(drawn)
        return drawn

    def run(self, seconds: float, a_second: float | None = 60) -> None:
        """Draw for so long, while so many blocks a second come, or none."""
        ends = threading.Event()

        def play() -> None:
            while self.clock() < seconds:
                self.clock.move(1 / a_second if a_second else 0.05)
                if a_second:
                    self.blocks.append(self.clock())
                    self.drawing.sound_came()
            ends.set()

        sound = threading.Thread(target=play, daemon=True)
        self.clock.begins(sound, 0.0)
        sound.start()
        self.clock.start()
        assert ends.wait(6 * WAIT_S)
        self._until = seconds

    def frames(self) -> Counter[str]:
        """How many each had once they were settled."""
        return Counter(
            who for who, when in self.log.drawn if SETTLED <= when < self._until
        )

    def pauses(self, name: str) -> list[float]:
        times = [t for t in self.log.times(name) if SETTLED <= t < self._until]
        return [after - before for before, after in pairwise(times)]


@pytest.fixture
def lights(faked: Drawing, clock: FakeClock) -> Lights:
    return Lights(faked, clock)


@pytest.fixture
def lights_on(clock: FakeClock) -> Iterator[Callable[[int], Lights]]:
    """Lights on a computer with so many cores."""
    started: list[Drawing] = []

    def start(cores: int) -> Lights:
        started.append(DrawingOnTheClock(clock, cores=cores))
        return Lights(started[-1], clock)

    yield start
    clock.start()
    for each in started:
        assert each.stop(WAIT_S)


@pytest.mark.parametrize("a_second", [60, None], ids=["sound", "no sound"])
@pytest.mark.parametrize("fps", [120, 60, 40, 30, 24, 20, 15, 12, 10])
def test_a_light_is_drawn_evenly_at_its_rate(
    lights: Lights, fps: int, a_second: float | None
) -> None:
    lights.add("light", fps)
    lights.run(8, a_second)
    assert lights.pauses("light") == pytest.approx(
        [1 / fps] * len(lights.pauses("light")), abs=2e-5
    )
    assert lights.frames()["light"] == pytest.approx(4 * fps, abs=1)


def test_all_show_a_block_as_soon_as_it_is_heard(lights: Lights) -> None:
    """Not at some moment of a clock of their own."""
    for number in range(5):
        lights.add(str(number), 60)
    lights.run(6)
    heard = [when for when in lights.blocks if SETTLED < when < 5.9]
    for number, block in enumerate(heard):
        until = block + BEAT_S / 2
        drawn = [who for who, when in lights.log.drawn if block <= when + 1e-6 < until]
        assert sorted(drawn) == ["0", "1", "2", "3", "4"], number


def test_the_one_that_sends_for_others_goes_last(lights: Lights) -> None:
    """So its device shows what the others have just drawn."""
    lights.add("sends", 60, goes_last=True)
    for number in range(4):
        lights.add(str(number), 60)
    lights.run(6)
    for block in [when for when in lights.blocks if SETTLED < when < 5.9]:
        until = block + BEAT_S / 2
        drawn = [who for who, when in lights.log.drawn if block <= when + 1e-6 < until]
        assert drawn[-1] == "sends"


@pytest.mark.parametrize(("fps", "half_beats"), [(120, 1), (60, 2), (40, 3)])
def test_a_light_knows_which_beat_its_frame_is_for(
    lights: Lights, clock: FakeClock, fps: int, half_beats: int
) -> None:
    numbers: list[int | None] = []

    def draw() -> OnTheBeat:
        if SETTLED < clock() < 6:
            numbers.append(lights.drawing.beat_of(light))
        clock.work(0.0003)
        return OnTheBeat(half_beats)

    light = Drawn("light", draw)
    assert lights.drawing.beat_of(light) is None
    with lights.drawing._changed:  # its thread can't begin the first draw yet
        lights.drawing.add(light)
        assert lights.drawing.beat_of(light) is None
    lights.run(6)
    known = [number for number in numbers if number is not None]
    assert len(known) == len(numbers) == pytest.approx(2 * fps, abs=2)
    apart = {
        after // half_beats - before // half_beats for before, after in pairwise(known)
    }
    assert apart == {1}


def test_a_frame_stays_the_one_of_its_beat_while_it_is_drawn(
    lights: Lights, clock: FakeClock
) -> None:
    """Also when the next beats come before it is done."""
    numbers: list[tuple[int | None, int | None]] = []

    def draw() -> OnTheBeat:
        begins_at = lights.drawing.beat_of(light)
        clock.work(0.04)
        numbers.append((begins_at, lights.drawing.beat_of(light)))
        return OnTheBeat(2)

    light = Drawn("light", draw)
    lights.drawing.add(light)
    lights.run(5)
    assert len(numbers) > 50
    assert all(begins == ends for begins, ends in numbers)
    begun = [begins for begins, _ in numbers if begins is not None]
    assert all(before < after for before, after in pairwise(begun))


def test_all_get_as_many_when_there_is_too_much(lights: Lights) -> None:
    """The frames in between go to them in turns, whatever each one costs."""
    costs = [0.0004, 0.0009, 0.0014, 0.0019, 0.0024, 0.0029] * 2
    for number, cost in enumerate(costs):
        lights.add(str(number), 120, cost * 1.1)
    lights.run(10)
    frames = lights.frames()
    assert min(frames.values()) > 0.93 * max(frames.values()), frames
    # A thread that is busy all the time draws each of them once in the sum of the costs.
    assert min(frames.values()) > 0.95 * 6 / (1.1 * sum(costs))


def test_lights_at_40_do_not_starve_beside_those_at_120(
    lights_on: Callable[[int], Lights],
) -> None:
    """For them, a frame halfway between two beats is no extra."""
    lights = lights_on(1)
    for number in range(8):
        lights.add(f"40-{number}", 40, 0.0012)
        lights.add(f"120-{number}", 120, 0.0012)
    lights.run(10)
    slow = [n for who, n in lights.frames().items() if who.startswith("40-")]
    quick = [n for who, n in lights.frames().items() if who.startswith("120-")]
    assert min(slow) >= 0.95 * 6 * 40, lights.frames()
    assert min(quick) >= 6 * 40, lights.frames()


RATES = (120, 60, 40, 24, 10)


@pytest.mark.parametrize("load", [0.9, 0.97])
def test_lights_at_different_rates_have_all_their_frames(
    lights_on: Callable[[int], Lights], caplog: pytest.LogCaptureFixture, load: float
) -> None:
    """Many are due at once, and those at 120 have the least time, also one that sends for
    others. That needs no second thread."""
    lights = lights_on(4)
    for fps in RATES:
        for number in range(3):
            is_first = fps == 120 and number == 0
            takes = load / (3 * sum(RATES))
            lights.add(f"{fps}-{number}", fps, takes, goes_last=is_first)
    with caplog.at_level(logging.WARNING, logger="ledfx.drawing"):
        lights.run(16)
    for who, frames in lights.frames().items():
        assert frames >= 0.98 * 12 * int(who.split("-")[0]), lights.frames()
    assert set(lights.log.threads) == {"Drawing 1"}
    assert BEHIND not in caplog.text


@pytest.mark.parametrize("give_or_take", [0.0, 0.001, 0.002])
@pytest.mark.parametrize("cost", [0.007, 0.0075, 0.008])
def test_quick_lights_beside_long_draws_have_their_frames(
    lights_on: Callable[[int], Lights], cost: float, give_or_take: float
) -> None:
    """The two that take long fill 84 to 96% of the thread, and no draw takes exactly as
    long as the one before."""
    lights = lights_on(1)
    lights.add("long", 60, cost, give_or_take=give_or_take)
    lights.add("long too", 60, cost, give_or_take=give_or_take)
    for fps in (120, 40, 24):
        lights.add(str(fps), fps, 0.00005)
    lights.run(10)
    frames = lights.frames()
    for name, fps in (("long", 60), ("long too", 60), ("40", 40), ("24", 24)):
        assert frames[name] >= 0.98 * 6 * fps, frames
    if not give_or_take:
        assert frames["120"] >= 0.98 * 6 * 120, frames


@pytest.mark.parametrize("load", [0.85, 0.92, 0.97])
def test_quick_lights_keep_their_frames_beside_long_draws_at_a_lower_rate(
    lights_on: Callable[[int], Lights], load: float
) -> None:
    """The long ones at 40 don't go before them, though their turn came earlier."""
    lights = lights_on(1)
    cost = load / 40 / 3
    for number in range(3):
        lights.add(f"long {number}", 40, cost, give_or_take=0.2 * cost)
    for fps in (60, 40, 24):
        lights.add(str(fps), fps, 0.00005)
    lights.run(10)
    frames = lights.frames()
    for name in ("60", "40", "24"):
        assert frames[name] >= 0.98 * 6 * int(name), frames
    for number in range(3):
        assert frames[f"long {number}"] >= 0.98 * 6 * 40, frames


@pytest.mark.parametrize("cores", [1, 4])
@pytest.mark.parametrize("load", [0.92, 0.94, 0.95, 0.96])
def test_many_at_120_leave_the_slower_ones_their_frames(
    lights_on: Callable[[int], Lights], cores: int, load: float
) -> None:
    """One that waits isn't passed at each beat by all those whose turn came later."""
    lights = lights_on(cores)
    cost = load * min(cores, 2) / 120 / 12
    for number in range(12):
        lights.add(f"many {number}", 120, cost, give_or_take=0.15 * cost)
    slower = (60, 40, 30, 24, 20, 15, 12, 10)
    for fps in slower:
        lights.add(str(fps), fps, 0.0001)
    lights.run(10)
    frames = lights.frames()
    for fps in slower:
        assert frames[str(fps)] >= 0.96 * 6 * fps, frames
    for number in range(12):
        assert frames[f"many {number}"] >= 0.95 * 6 * 120, frames


@pytest.mark.parametrize("load", [1.05, 1.1, 1.2, 1.5])
def test_too_much_at_different_rates_gets_a_second_thread(
    lights_on: Callable[[int], Lights], caplog: pytest.LogCaptureFixture, load: float
) -> None:
    """Though there are pauses between the beats that ask for much and for little. With
    two threads it isn't too much any more."""
    lights = lights_on(4)
    for fps in RATES:
        for number in range(3):
            lights.add(f"{fps}-{number}", fps, load / (3 * sum(RATES)))
    with caplog.at_level(logging.WARNING, logger="ledfx.drawing"):
        lights.run(20)
    assert BEHIND not in caplog.text
    assert set(lights.log.threads) == {"Drawing 1", "Drawing 2"}
    for who, frames in lights.frames().items():
        assert frames >= 0.97 * 16 * int(who.split("-")[0]), lights.frames()


@pytest.mark.parametrize("load", [1.05, 1.2])
def test_a_little_too_much_at_different_rates_brings_the_warning(
    lights_on: Callable[[int], Lights], caplog: pytest.LogCaptureFixture, load: float
) -> None:
    lights = lights_on(1)
    for fps in RATES:
        for number in range(3):
            lights.add(f"{fps}-{number}", fps, load / (3 * sum(RATES)))
    with caplog.at_level(logging.WARNING, logger="ledfx.drawing"):
        lights.run(20)
    assert caplog.text.count(BEHIND) == 1


@pytest.mark.parametrize("cost", [0.001, 0.002, 0.004])
def test_the_steps_of_effects_leave_the_lights_their_turns(
    lights_on: Callable[[int], Lights], cost: float
) -> None:
    """They ask for two to eight times as much as there is, and go by seconds."""
    lights = lights_on(1)

    def step() -> float:
        lights.clock.work(cost)
        return 0.01 - cost

    for number in range(20):
        lights.add(str(number), 60, 0.0001)
        lights.drawing.add(Drawn(f"step {number}", step))
    lights.run(10)
    # Each has its turn once in a round of all steps.
    assert min(lights.frames().values()) >= 0.8 * 6 / (20 * (cost + 0.0001))


@pytest.mark.parametrize("cores", [1, 4])
@pytest.mark.parametrize("load", [1.2, 1.8, 3.0])
def test_the_one_that_sends_for_others_gets_its_turns_too(
    lights_on: Callable[[int], Lights], load: float, cores: int
) -> None:
    """It goes behind the others of the same turn, not behind their next one: without it
    all lights on its device would stand still."""
    lights = lights_on(cores)
    lights.add("sends", 60, load / 60 / 20, goes_last=True)
    for number in range(19):
        lights.add(str(number), 60, load / 60 / 20)
    lights.run(10)
    frames = lights.frames()
    assert frames["sends"] >= 0.88 * max(frames.values()), frames


def test_a_turn_that_comes_while_both_threads_are_busy_is_not_lost(
    lights_on: Callable[[int], Lights],
) -> None:
    """Nobody gives the moment halfway between two beats then, and lights at 40 and 24
    have some of their turns there."""
    lights = lights_on(4)
    lights.add("40", 40)
    lights.add("24", 24)
    lights.add("busy", 60, 0.014)
    lights.add("busy too", 60, 0.0135)
    lights.run(10)
    frames = lights.frames()
    assert set(lights.log.threads) == {"Drawing 1", "Drawing 2"}
    assert frames["40"] == pytest.approx(240, abs=2), frames
    assert frames["24"] == pytest.approx(144, abs=2), frames


def test_a_thread_that_waits_for_a_beat_hears_of_the_moment_halfway(
    lights_on: Callable[[int], Lights],
) -> None:
    """It waits for lights at 60 when the other thread has drawn the one at 120."""
    lights = lights_on(4)
    lights.add("120", 120, 0.0065)
    for number in range(3):
        lights.add(f"60-{number}", 60, 0.0019)
    lights.run(10)
    assert set(lights.log.threads) == {"Drawing 1", "Drawing 2"}
    assert lights.frames()["120"] == pytest.approx(720, abs=3)


@pytest.mark.parametrize("fps", [40, 24])
def test_a_light_beside_a_busy_one_has_all_its_frames(
    lights_on: Callable[[int], Lights], fps: int
) -> None:
    lights = lights_on(1)
    lights.add("light", fps)
    lights.add("busy", 60, 0.014)
    lights.run(10)
    assert lights.frames()["light"] == pytest.approx(6 * fps, abs=2)
    assert max(lights.pauses("light")) < 1 / fps + 0.0171


def test_an_extra_frame_waits_for_those_that_had_none(
    lights_on: Callable[[int], Lights],
) -> None:
    """With too much to draw, lights at 60 keep more of theirs."""
    lights = lights_on(1)
    for number in range(20):
        lights.add(f"120-{number}", 120, 0.0008)
    for number in range(4):
        lights.add(f"60-{number}", 60, 0.0008)
    lights.run(10)
    frames = lights.frames()
    assert min(n for who, n in frames.items() if who.startswith("60-")) > 285, frames


def test_two_frames_are_not_drawn_right_after_each_other(
    lights_on: Callable[[int], Lights],
) -> None:
    """One came late, as another light took its time, and the next beat comes on time."""
    lights = lights_on(1)
    lights.add("long", 10, 0.0249)
    lights.add("light", 60)
    lights.run(10)
    pauses = lights.pauses("light")
    assert min(pauses) == pytest.approx(BEAT_S / 2, abs=2e-5)


def test_one_that_is_too_slow_for_its_rate_is_drawn_again_at_once(
    lights: Lights,
) -> None:
    """And doesn't wait for the beat after the one that it missed."""
    lights.add("slow", 60, 0.02)
    lights.run(8)
    assert lights.frames()["slow"] == pytest.approx(4 / 0.021, abs=3)


def test_a_slow_light_takes_nobody_else_along(lights: Lights) -> None:
    lights.add("slow", 60, 0.03)
    for number in range(5):
        lights.add(str(number), 60)
    lights.run(10)
    frames = lights.frames()
    assert min(n for who, n in frames.items() if who != "slow") >= 0.98 * 360, frames
    assert frames["slow"] >= 6 / 0.034, frames


@pytest.mark.parametrize("fps", [60, 24, 10])
def test_what_a_light_missed_is_left_out(lights: Lights, fps: int) -> None:
    """One frame, and not one for each beat; and the next one not right after it."""
    lights.add("light", fps)
    waits = iter([0.095])

    def draw_once_for_long() -> float | None:
        lights.log.note("long")
        lights.clock.move(next(waits, 0.0))
        return None if lights.clock() > SETTLED + 1 else 0.5

    lights.drawing.add(Drawn("long", draw_once_for_long))
    lights.run(8)
    for pause in lights.pauses("light"):
        assert pause >= 0.499 / fps


@pytest.mark.parametrize("fps", [60, 120])
@pytest.mark.parametrize("a_second", [60, None], ids=["sound", "no sound"])
def test_lights_that_all_get_their_frames_need_no_second_thread(
    lights_on: Callable[[int], Lights],
    caplog: pytest.LogCaptureFixture,
    fps: int,
    a_second: float | None,
) -> None:
    """They are due at the same moment, so the last one always waits: it isn't late."""
    lights = lights_on(4)
    late: list[float] = []
    for number in range(19):
        lights.add(str(number), fps, 0.95 / fps / 20)

    def draw() -> OnTheBeat:
        if SETTLED + 4 <= lights.clock() < 16:  # it is drawn on until it is stopped
            late.append(lights.drawing.standing(last).late_by_s)
        lights.clock.work(0.95 / fps / 20)
        return OnTheBeat(half_beats_between_frames(fps), goes_last=True)

    last = Drawn("last", draw)
    lights.drawing.add(last)
    with caplog.at_level(logging.WARNING, logger="ledfx.drawing"):
        lights.run(16, a_second)
    assert set(lights.log.threads) == {"Drawing 1"}
    assert BEHIND not in caplog.text
    assert max(late) < 0.0005
    assert min(lights.frames().values()) >= 0.99 * 12 * fps


@pytest.mark.parametrize("fps", [60, 120])
def test_lights_that_are_too_much_get_a_second_thread(
    lights_on: Callable[[int], Lights], fps: int
) -> None:
    lights = lights_on(4)
    for number in range(20):
        lights.add(str(number), fps, 1.4 / fps / 20)
    lights.run(10)
    assert set(lights.log.threads) == {"Drawing 1", "Drawing 2"}
    assert min(lights.frames().values()) >= 0.98 * 6 * fps
    # It stays, as one thread isn't enough.
    settled = [
        thread
        for thread, (_, when) in zip(lights.log.threads, lights.log.drawn, strict=True)
        if when > SETTLED
    ]
    by_thread = Counter(settled)
    assert min(by_thread.values()) > 0.3 * len(settled)


@pytest.mark.parametrize("fps", [60, 120])
def test_the_warning_comes_when_all_are_slower(
    lights_on: Callable[[int], Lights], caplog: pytest.LogCaptureFixture, fps: int
) -> None:
    lights = lights_on(1)
    for number in range(20):
        lights.add(str(number), fps, 1.15 / fps / 20)
    with caplog.at_level(logging.WARNING, logger="ledfx.drawing"):
        lights.run(16)
    assert caplog.text.count(BEHIND) == 1


def test_late_work_goes_by_the_beat_too(lights: Lights) -> None:
    lights.add("slow", 20, 0.028)
    lights.add("quick", 60)
    lights.run(10)
    threads = {
        thread
        for thread, (who, _) in zip(lights.log.threads, lights.log.drawn, strict=True)
        if who == "slow"
    }
    assert any(is_late(thread) for thread in threads)
    assert lights.frames()["slow"] == pytest.approx(6 * 20, abs=3)


def test_late_work_shows_a_block_at_once_too(lights: Lights) -> None:
    """A beat wakes the threads of both lanes."""
    lights.add("slow", 20, 0.028)
    lights.add("quick", 60)
    lights.run(10)
    begun = [t for t in lights.log.times("slow") if SETTLED <= t < 9.5]
    waited = [t - max(b for b in lights.blocks if b <= t + 1e-5) for t in begun]
    assert max(waited) < 0.001


@pytest.mark.parametrize("others", [0, 1])
def test_late_work_goes_on_beside_a_step_that_is_far_off(
    lights: Lights, others: int
) -> None:
    """Its thread waits for that step when the light comes, and no sound does."""

    def step() -> float:
        lights.clock.work(0.04)
        return 60.0

    lights.drawing.add(Drawn("step", step))
    for number in range(others):
        lights.add(str(number), 60)
    lights.add("slow", 20, 0.03)
    lights.run(10, None)
    assert lights.frames()["slow"] > 100
    assert max(lights.pauses("slow")) < 0.2


def test_steps_with_a_time_of_their_own_keep_it(lights: Lights) -> None:
    def step() -> float:
        lights.log.note("step")
        return 0.1

    lights.drawing.add(Drawn("step", step))
    lights.add("light", 60)
    lights.run(8)
    assert lights.pauses("step") == pytest.approx(
        [0.1] * len(lights.pauses("step")), abs=0.0004
    )


def test_one_that_is_taken_off_while_it_waits_is_not_drawn(lights: Lights) -> None:
    light = lights.add("light", 60)

    def take_off() -> None:
        assert lights.drawing.remove(light, 0)

    def once() -> float | None:
        if lights.clock() < SETTLED + 0.105:
            return SETTLED + 0.105
        take_off()
        return None

    lights.drawing.add(Drawn("takes it off", once))
    lights.add("other", 60)
    lights.run(6)
    assert lights.log.times("light")[-1] < SETTLED + 0.2
    assert lights.frames()["other"] == pytest.approx(120, abs=1)


# ---- in real time


def test_a_block_wakes_the_drawing() -> None:
    real = Drawing(cores=4)
    drawn = threading.Semaphore(0)

    def draw() -> OnTheBeat:
        drawn.release()
        return OnTheBeat(2)

    real.add(Drawn("light", draw))
    for _ in range(100):
        real.sound_came()
        assert drawn.acquire(timeout=WAIT_S)
    assert real.stop(WAIT_S)


def test_the_sound_never_waits_for_a_draw() -> None:
    real = Drawing(cores=4)
    hangs, let_go = threading.Event(), threading.Event()

    def hang() -> OnTheBeat:
        hangs.set()
        let_go.wait(WAIT_S)
        return OnTheBeat(2)

    real.add(Drawn("hangs", hang))
    assert hangs.wait(WAIT_S)
    came = threading.Thread(target=lambda: [real.sound_came() for _ in range(1000)])
    came.start()
    came.join(WAIT_S)
    assert not came.is_alive()
    assert not let_go.is_set()
    let_go.set()
    assert real.stop(WAIT_S)


def test_no_thread_stays_for_a_beat_that_nothing_waits_for() -> None:
    real = Drawing()
    waits: Callable[[], Sequence[str]] = lambda: [
        thread.name
        for thread in threading.enumerate()
        if thread.name.startswith("Drawing") and "watch" not in thread.name
    ]
    light = Drawn("light", lambda: OnTheBeat(2))
    before = len(waits())
    real.add(light)
    assert real.remove(light, WAIT_S)
    real.sound_came()
    gone = threading.Event()
    for _ in range(200):
        if len(waits()) <= before and not real.thread_count():
            gone.set()
            break
        gone.wait(0.05)
    assert gone.is_set()
    assert real.stop(WAIT_S)


@pytest.mark.parametrize("a_second", [60, None], ids=["sound", "no sound"])
def test_the_beat_goes_on_beside_a_long_draw(
    lights_on: Callable[[int], Lights], a_second: float | None
) -> None:
    """One of the two threads draws, and nothing is on the list for the other."""
    lights = lights_on(4)
    lights.add("long", 60, 0.0145)
    for number in range(4):
        lights.add(str(number), 40, 0.003)
    lights.run(10, a_second)
    assert set(lights.log.threads) == {"Drawing 1", "Drawing 2"}
    # Their turn comes halfway between two beats too, when only they are due.
    for number in range(4):
        assert lights.frames()[str(number)] == pytest.approx(6 * 40, abs=2)
        assert max(lights.pauses(str(number))) < 1 / 40 + 0.0061


@pytest.mark.parametrize(
    ("a_second", "others"),
    [(60, 8), (None, 8), (None, 0)],
    ids=["sound", "no sound", "no sound, alone"],
)
def test_no_light_stands_still_when_a_thread_is_refused(
    lights_on: Callable[[int], Lights],
    monkeypatch: pytest.MonkeyPatch,
    a_second: float | None,
    others: int,
) -> None:
    """The computer can't start the one for late work for a while. A beat never tries it:
    it may come on the sound's thread, and PortAudio ends a stream that raises."""
    lights = lights_on(4)
    start, begin_beat = lights.drawing._start_thread, lights.drawing._begin_beat
    refused, in_a_beat, tried_in_a_beat = 0, False, False

    def refuse(
        lane: _Lane, in_place_of: threading.Thread | None = None
    ) -> threading.Thread:
        nonlocal refused, tried_in_a_beat
        tried_in_a_beat = tried_in_a_beat or in_a_beat
        if lane.name is _LaneName.LATE and lights.clock() < 3:
            refused += 1
            raise RuntimeError("can't start new thread")
        return start(lane, in_place_of)

    def note_beat(now: float) -> None:
        nonlocal in_a_beat
        in_a_beat = True
        begin_beat(now)
        in_a_beat = False

    monkeypatch.setattr(lights.drawing, "_start_thread", refuse)
    monkeypatch.setattr(lights.drawing, "_begin_beat", note_beat)
    lights.add("slow", 20, 0.03)
    for number in range(others):
        lights.add(str(number), 60)
    lights.run(8, a_second)
    assert refused
    assert not tried_in_a_beat
    for number in range(others):
        assert lights.frames()[str(number)] >= 0.95 * 240
    # The watch, which goes by the real time, tries again.
    lights.log.wait_for(lambda: lights.log.times("slow")[-1] > 3)
