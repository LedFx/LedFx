"""How often a light is drawn, on a clock that the test moves: it keeps its frame rate
although each sleep ends a little late, and makes up for no more than that. And when: soon
after a block of sound, if the thread has time."""

import math
import random
import threading
from collections.abc import Callable, Iterator
from functools import partial
from itertools import pairwise
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray
from typing_extensions import override

from ledfx import virtuals
from ledfx.virtuals import LOCK_RETRY_S, MADE_UP_AT_MOST_S, Virtual
from tests.test_drawing import WAIT_S, DrawingOnTheClock, FakeClock, Log
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import (
    FakeDevice,
    FakeDeviceManager,
    add_virtual,
    cfg,
    install_virtuals,
    stop_virtuals,
)

BETWEEN_TWO_S = 1 / 120


class LateClock(FakeClock):
    """Each wait takes late_by longer than asked for."""

    late_by = 0.0

    @override
    def wait(self, seconds: float, woken: list[float]) -> None:
        super().wait(seconds + self.late_by, woken)


class Lights:
    """Real virtuals on a real Drawing. Drawing a frame takes the time that the
    test says, and nothing else takes any."""

    def __init__(
        self, core: MagicMock, clock: LateClock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.core = core
        self.monkeypatch = monkeypatch
        self.clock = clock
        self.log = Log(clock)
        self.devices: list[FakeDevice] = []
        self._takes: dict[str, Callable[[], float]] = {}

    def add(self, name: str, takes: Callable[[], float], fps: int = 120) -> Virtual:
        device = FakeDevice(self.core, name, 1)
        device.max_refresh_rate = fps
        self.devices.append(device)
        self.core.devices = FakeDeviceManager(*self.devices)
        virtual = add_virtual(self.core, name, name, [[name, 0, 0, False]])

        self.takes_from(name, takes)

        def frame() -> NDArray[np.float64]:
            self.log.note(name)
            self.clock.move(self._takes[name]())
            return np.zeros((1, 3))

        self.monkeypatch.setattr(virtual, "assemble_frame", frame)
        self.core.virtuals.set_effect(virtual.id, "blade_power_plus", cfg({}))
        return virtual

    def takes_from(self, name: str, takes: Callable[[], float]) -> None:
        """Ask takes from now on how long a frame of name takes."""
        self._takes[name] = takes

    def draw_until(self, seconds: float) -> None:
        """Draw until then, and nothing after that. Each second on the clock has WAIT_S
        for itself: a slow computer may take longer for all of them, but one that never
        comes fails."""
        self.clock.start()
        try:
            for until in [*range(1, math.ceil(seconds)), seconds]:
                self.log.wait_for(partial(self._has_drawn_until, until))
        finally:
            self.core.drawing.stop(WAIT_S)

    def _has_drawn_until(self, seconds: float) -> bool:
        return bool(self.log.drawn) and self.log.drawn[-1][1] >= seconds

    def play(self, pauses: Iterator[float]) -> list[float]:
        """Let blocks of sound come on a thread of their own, with these pauses between
        them. Returns when they came."""
        came: list[float] = []

        def sound() -> None:
            for pause in pauses:
                self.clock.move(pause)
                came.append(self.clock())
                self.core.drawing.sound_came()

        thread = threading.Thread(target=sound, daemon=True)
        self.clock.begins(thread, 0.0)
        thread.start()
        return came

    def frames_between(self, name: str, start: float, end: float) -> int:
        return sum(start <= when < end for when in self.log.times(name))


@pytest.fixture
def lights(monkeypatch: pytest.MonkeyPatch) -> Iterator[Lights]:
    clock = LateClock()
    core = install_virtuals(fake_ledfx())
    core.drawing = DrawingOnTheClock(clock)
    monkeypatch.setattr(virtuals, "time", SimpleNamespace(perf_counter=clock))
    yield Lights(core, clock, monkeypatch)
    clock.start()
    core.drawing.stop(WAIT_S)
    stop_virtuals(core)


def pauses(times: list[float]) -> list[float]:
    return [after - before for before, after in pairwise(times)]


@pytest.mark.parametrize("fps", [60, 120])
def test_a_light_keeps_its_rate_when_each_wait_ends_late(
    lights: Lights, fps: int
) -> None:
    lights.clock.late_by = 0.0005
    for number in range(20):
        lights.add(f"light {number}", lambda: 0.0001, fps)

    lights.draw_until(2.1)

    for number in range(20):
        drawn = lights.frames_between(f"light {number}", 0.1, 2.1)
        assert drawn == pytest.approx(2 * fps, abs=1)


def test_no_more_than_a_little_is_made_up_for(lights: Lights) -> None:
    lights.clock.late_by = 0.003
    lights.add("light", lambda: 0.0)

    lights.draw_until(1)

    expected = BETWEEN_TWO_S + 0.003 - MADE_UP_AT_MOST_S
    after_the_first = pauses(lights.log.times("light"))[1:]
    assert after_the_first == pytest.approx([expected] * len(after_the_first), abs=1e-5)


def test_what_is_missed_while_all_stands_still_is_left_out(lights: Lights) -> None:
    stalled: list[float] = []

    def stalls_once() -> float:
        if lights.clock() < 0.5 or stalled:
            return 0.0003
        stalled.append(lights.clock())
        return 0.3

    lights.add("stalls", stalls_once)
    for number in range(19):
        lights.add(f"light {number}", lambda: 0.0003)

    lights.draw_until(1)

    goes_on = stalled[0] + 0.3
    for number in range(19):
        assert lights.frames_between(f"light {number}", goes_on, goes_on + 0.1) <= 13
        times = [when for when in lights.log.times(f"light {number}") if when > goes_on]
        assert min(pauses(times)) >= BETWEEN_TWO_S - MADE_UP_AT_MOST_S - 1e-6


def test_a_light_that_gets_another_rate(lights: Lights) -> None:
    light = lights.add("light", lambda: 0.0)
    device = lights.devices[0]

    def takes() -> float:
        device.max_refresh_rate = 10 if 0.5 <= lights.clock() < 1.5 else 120
        light.invalidate_cached_props()
        return 0.0

    lights.add("sets the rate", takes)

    lights.draw_until(2)

    assert lights.frames_between("light", 0.1, 0.4) == pytest.approx(36, abs=1)
    assert lights.frames_between("light", 0.55, 1.45) == pytest.approx(9, abs=1)
    assert lights.frames_between("light", 1.7, 2) == pytest.approx(36, abs=1)


def test_a_light_too_slow_for_its_rate_pauses_1_ms(lights: Lights) -> None:
    lights.add("light", lambda: 0.01)

    lights.draw_until(1)

    waited = pauses(lights.log.times("light"))
    assert waited == pytest.approx([0.011] * len(waited), abs=1e-5)


@pytest.mark.parametrize("takes_ms", [0.44, 0.7, 1.0])
def test_with_too_much_work_all_slow_down_together(
    lights: Lights, takes_ms: float
) -> None:
    """20 lights at 120 frames a second have 0.42 ms each."""
    names = [f"light {number}" for number in range(20)]
    for name in names:
        lights.add(name, lambda: takes_ms / 1000)

    lights.draw_until(2.1)

    frames = [lights.frames_between(name, 0.1, 2.1) for name in names]
    assert max(frames) - min(frames) <= 1
    assert sum(frames) == pytest.approx(2000 / takes_ms, abs=1)


def test_a_light_turned_on_again_before_its_frame_was_due(lights: Lights) -> None:
    """Its next frame comes no later than after any other."""
    light = lights.add("light", lambda: 0.0, fps=10)
    lights.clock.start()
    lights.core.drawing.stop(WAIT_S)

    light.draw_frame()
    lights.clock.move(0.02)

    assert light.draw_frame() == pytest.approx(0.1)


def test_a_frame_that_found_the_lock_taken_keeps_the_rate(lights: Lights) -> None:
    light = lights.add("light", lambda: 0.0)
    lights.clock.start()
    lights.core.drawing.stop(WAIT_S)
    due_in = light.draw_frame()
    assert due_in is not None
    lights.clock.move(due_in)

    lock, light.lock = light.lock, MagicMock()
    light.lock.acquire.return_value = False
    assert light.draw_frame() == LOCK_RETRY_S
    light.lock = lock
    lights.clock.move(LOCK_RETRY_S)

    assert light.draw_frame() == pytest.approx(BETWEEN_TWO_S - LOCK_RETRY_S)


@pytest.mark.parametrize("fps", [60, 120])
def test_what_moves_in_steps_can_count_the_frames_by_their_time(
    lights: Lights, fps: int
) -> None:
    """The wait before a frame ends sooner or later; its time is that of the rate."""
    late = [0.0, 0.0009, 0.0002, 0.0, 0.0007]
    light = lights.add("light", lambda: 0.0, fps)
    shown: list[float] = []

    def also_ends_late() -> float:
        assert light.frame_at is not None
        shown.append(light.frame_at)
        lights.clock.late_by = late[len(shown) % len(late)]
        return 0.0001

    lights.takes_from("light", also_ends_late)
    lights.draw_until(1)

    between = pauses(shown[1:])
    assert between == pytest.approx([1 / fps] * len(between), abs=1e-9)


# By then a light at 60 is in step with the sound.
IN_STEP_S = 4.0


def even_sound(seconds: float) -> Iterator[float]:
    return iter([1 / 60] * int(60 * seconds))


def uneven_sound(seconds: float) -> Iterator[float]:
    """Blocks that come at any time, 60 a second."""
    chance = random.Random(1)
    return iter([chance.uniform(0, 2 / 60) for _ in range(int(60 * seconds))])


def test_lights_show_a_block_soon_after_it_came(lights: Lights) -> None:
    """Not up to a frame later, by a clock of their own."""
    names = [f"light {number}" for number in range(5)]
    for name in names:
        lights.add(name, lambda: 0.0003, fps=60)
    came = lights.play(even_sound(6))

    lights.draw_until(5.9)

    for block in (when for when in came if IN_STEP_S < when < 5.8):
        for name in names:
            shown = next(when for when in lights.log.times(name) if when >= block)
            assert shown - block < 0.003


@pytest.mark.parametrize("fps", [120, 60, 40, 24])
def test_a_light_gets_in_step_without_an_uneven_pause(lights: Lights, fps: int) -> None:
    lights.add("light", lambda: 0.0003, fps)
    lights.play(even_sound(6))

    lights.draw_until(5.9)

    waited = pauses(lights.log.times("light"))[1:]
    assert waited == pytest.approx([1 / fps] * len(waited), rel=0.005)
    assert lights.frames_between("light", 0, 5) == pytest.approx(5 * fps, abs=1)


def test_what_moves_in_steps_does_not_notice_that(lights: Lights) -> None:
    light = lights.add("light", lambda: 0.0, fps=60)
    shown: list[float] = []

    def takes() -> float:
        assert light.frame_at is not None
        shown.append(light.frame_at)
        return 0.0001

    lights.takes_from("light", takes)
    lights.play(even_sound(3))

    lights.draw_until(2.9)

    moved = pauses(lights.log.times("light"))[1:]
    assert max(moved) - min(moved) > 5e-5
    between = pauses(shown)
    assert between == pytest.approx([1 / 60] * len(between), abs=1e-9)


@pytest.mark.timeout(120)  # tens of thousands of frames
@pytest.mark.parametrize(
    ("sound", "count", "takes_ms"),
    [
        (even_sound, 20, 0.9),
        (even_sound, 20, 0.79),
        (even_sound, 1, 4.5),
        (uneven_sound, 1, 0.3),
    ],
    ids=["too much", "hardly time to spare", "long frames", "uneven sound"],
)
def test_lights_keep_to_their_own_clocks(
    lights: Lights,
    sound: Callable[[float], Iterator[float]],
    count: int,
    takes_ms: float,
) -> None:
    """Where getting in step would cost some of them frames, or bring nothing. With
    hardly any time to spare, the first one moves by next to nothing, and now and then
    changes places with the next."""
    names = [f"light {number}" for number in range(count)]
    for name in names:
        lights.add(name, lambda: takes_ms / 1000, fps=60)
    lights.play(sound(20))

    lights.draw_until(19.9)

    settled = [when for when in lights.log.times(names[0]) if when > 15]
    waited = pauses(settled)
    expected = max(1 / 60, count * takes_ms / 1000)
    others = [pause for pause in waited if abs(pause - expected) > 1.2e-5]
    assert len(others) <= 0.02 * len(waited)


def test_a_long_draw_keeps_all_to_their_own_clocks(lights: Lights) -> None:
    """A quick light that moved could end up just behind it, and wait each time."""
    lights.add("quick", lambda: 0.0003, fps=60)
    lights.add("long", lambda: 0.005, fps=60)
    lights.play(iter([0.008, *even_sound(6)]))  # halfway between two of its frames

    lights.draw_until(5.9)

    # The first few draws of the long one don't make it one yet.
    settled = [when for when in lights.log.times("quick") if when > 1]
    waited = pauses(settled)
    assert waited == pytest.approx([1 / 60] * len(waited), abs=2e-6)


def test_long_draws_that_come_and_go_while_the_thread_never_waits(
    lights: Lights,
) -> None:
    """It looks for them only before a wait. Until then no light moves, whether it has
    looked before or not, and at the first wait it knows."""
    clock = lights.clock
    drawn = [
        lights.add(f"light {number}", lambda: 0.0006 if clock() < 2 else 0.0002, fps=60)
        for number in range(20)
    ]
    moved: list[tuple[float, bool]] = []

    def takes() -> float:
        moved.append((clock(), any(light._sooner_by for light in drawn)))
        return 0.0052 if clock() < 4 else 0.0002  # 17.2 ms in all until 2

    lights.add("long", takes, fps=60)
    lights.play(iter([0.008, *even_sound(6)]))

    lights.draw_until(5.9)

    while_busy = pauses([when for when in lights.log.times("light 0") if when < 2])
    assert min(while_busy) > 1 / 60 + 1e-4
    assert not any(has_moved for when, has_moved in moved if when < 4)
    assert all(has_moved for when, has_moved in moved if when > 4.5)


def test_a_light_that_only_made_room_still_keeps_all_to_their_own_clocks(
    lights: Lights,
) -> None:
    """It is soon tried beside them again. Were they in a row by then, it would hold them
    up for longer each time, until it makes room again."""
    others = [lights.add(f"light {number}", lambda: 0.0005, 60) for number in range(20)]
    while_late: list[bool] = []

    def takes() -> float:
        if threading.current_thread().name == "Drawing slow lights":
            while_late.append(any(light._sooner_by for light in others))
        return 0.012  # 22 ms in all, of the 16.7 between two frames

    lights.add("long", takes, fps=60)
    lights.play(iter([0.008, *even_sound(6)]))

    lights.draw_until(5.9)

    assert len(while_late) > 60
    assert not any(while_late)


def test_late_work_does_not_keep_the_others_from_the_sound(lights: Lights) -> None:
    lights.add("late work", lambda: 0.03, fps=60)
    lights.add("quick", lambda: 0.0003, fps=60)
    came = lights.play(even_sound(13))

    lights.draw_until(12.9)

    times = lights.log.times("quick")
    delays = [
        next(when for when in times if when >= block) - block
        for block in came
        if 10 < block < 12.8  # it has been late work since 7
    ]
    assert max(delays) < 0.003
