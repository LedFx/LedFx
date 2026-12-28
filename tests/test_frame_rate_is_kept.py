"""How often a light is drawn, on a clock that the test moves: it keeps its frame rate
although each sleep ends a little late, and makes up for no more than that."""

from collections.abc import Callable, Iterator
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
        """Draw until then, and nothing after that."""
        self.clock.start()
        self.log.wait_for(
            lambda: bool(self.log.drawn) and self.log.drawn[-1][1] >= seconds
        )
        self.core.drawing.stop(WAIT_S)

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
