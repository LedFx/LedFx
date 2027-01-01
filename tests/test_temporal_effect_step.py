"""A time-based effect moves as far when its steps come late."""

import logging
import threading
import time
from collections.abc import Callable
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.effects import LONGEST_STEP_SECONDS, Effect
from ledfx.effects.fade import FadeEffect
from ledfx.effects.gradient import TemporalGradientEffect
from ledfx.effects.pixels import PixelsEffect
from ledfx.effects.rainbow import RainbowEffect
from ledfx.effects.random_flash import RandomFlashEffect
from ledfx.effects.single_color import SingleColorEffect
from ledfx.effects.temporal import (
    DEFAULT_RATE,
    FIRST_STEP_RETRY_S,
    TemporalEffect,
)
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.logged import logged

# How far Rainbow, Fade and a modulated Single Color move in a step.
HUE, FADE, SINE = 0.01, 0.0015, 0.1 * 0.5 / 3.141592653589793
# Half a place of the breath, and a tenth of a place of a gradient that rolls: it
# has 256 places, and a light this small goes through them in 50 steps.
BREATH, ROLL = 0.5, 0.1


@pytest.fixture
def wait(monkeypatch: pytest.MonkeyPatch) -> Callable[[float], None]:
    """Moves on the clock that steps read. It stands still otherwise."""
    now = 1000.0

    def moved_on(seconds: float) -> None:
        nonlocal now
        now += seconds

    monkeypatch.setattr(time, "perf_counter", lambda: now)
    return moved_on


def running(effect_type: type[TemporalEffect], **config: object) -> TemporalEffect:
    core = fake_ledfx()
    core.drawing = MagicMock()  # only a test runs a step
    effect = effect_type(core, effect_type.Config.model_validate(config))
    effect.activate(MagicMock(pixel_count=8, effective_pixel_count=8))
    return effect


def position(effect: TemporalEffect) -> float:
    if isinstance(effect, RainbowEffect):
        return effect._hue
    if isinstance(effect, FadeEffect):
        return effect.idx
    if isinstance(effect, TemporalGradientEffect):
        return effect._gradient_roll_counter
    assert isinstance(effect, SingleColorEffect)
    return effect._counter


@pytest.mark.parametrize("speed", [1.0, 10.0])
@pytest.mark.parametrize(
    ("effect_type", "config", "one_step"),
    [
        (RainbowEffect, {}, HUE),
        (FadeEffect, {}, FADE),
        (SingleColorEffect, {"modulate": True}, SINE),
        (SingleColorEffect, {"modulate": True, "modulation_effect": "breath"}, BREATH),
        (TemporalGradientEffect, {"gradient_roll": ROLL * 50 / 256}, ROLL),
    ],
)
def test_a_step_moves_by_the_time_since_the_last_one(
    wait: Callable[[float], None],
    effect_type: type[TemporalEffect],
    config: dict[str, object],
    one_step: float,
    speed: float,
) -> None:
    effect = running(effect_type, speed=speed, **config)
    start = position(effect)
    effect.step()
    assert position(effect) - start == pytest.approx(one_step)

    pause = DEFAULT_RATE / speed
    for late in (1.0, 1.5, 2.0):
        before = position(effect)
        wait(pause * late)
        effect.step()
        assert position(effect) - before == pytest.approx(one_step * late)


def test_a_slow_step_counts_as_time_that_passed(
    wait: Callable[[float], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    effect = running(RainbowEffect)
    draw = effect.effect_loop

    def slow_loop() -> float | None:
        wait(0.7 * DEFAULT_RATE)
        return draw()

    monkeypatch.setattr(effect, "effect_loop", slow_loop)
    effect.step()
    before = position(effect)
    wait(0.3 * DEFAULT_RATE)  # what is left until the next step is due
    effect.step()
    assert position(effect) - before == pytest.approx(HUE)


def test_a_new_speed_does_not_change_how_long_the_last_step_was(
    wait: Callable[[float], None],
) -> None:
    effect = running(RainbowEffect, speed=1.0)
    effect.step()
    before = position(effect)
    effect.update_config({"speed": 10.0})
    wait(DEFAULT_RATE)
    effect.step()
    assert position(effect) - before == pytest.approx(HUE)


@pytest.mark.parametrize(
    ("steps", "drawn_number", "flashes"),
    # Half a flash a second, at 50 steps a second: a chance of 0.0138 in one step,
    # and of 0.129 in ten.
    [(1, 0.013, True), (1, 0.015, False), (10, 0.128, True), (10, 0.131, False)],
)
def test_a_late_step_of_random_flash_has_the_chance_of_all_it_stands_for(
    wait: Callable[[float], None],
    monkeypatch: pytest.MonkeyPatch,
    steps: int,
    drawn_number: float,
    flashes: bool,
) -> None:
    effect = running(
        RandomFlashEffect, hit_probability_per_sec=0.5, hit_relative_size=100
    )
    monkeypatch.setattr(np.random, "random", lambda: 1.0)
    effect.step()
    monkeypatch.setattr(np.random, "random", lambda: drawn_number)
    wait(steps / RandomFlashEffect.RUNS_PER_SEC)
    effect.step()
    assert effect.pixels is not None
    assert effect.pixels.any() == flashes


@pytest.mark.parametrize(
    ("percent", "lit"),
    # Of 8 LEDs. 10 is the default.
    [(1, 1), (10, 1), (50, 4), (100, 8)],
)
def test_a_random_flash_lights_one_led_at_least(
    monkeypatch: pytest.MonkeyPatch, percent: int, lit: int
) -> None:
    effect = running(RandomFlashEffect, hit_relative_size=percent)
    monkeypatch.setattr(np.random, "random", lambda: 0.0)
    effect.step()
    assert effect.pixels is not None
    assert np.count_nonzero(effect.pixels.any(axis=1)) == lit


def test_a_time_based_effect_does_not_catch_up_after_a_pause(
    wait: Callable[[float], None],
) -> None:
    effect = running(RainbowEffect)
    effect.step()
    before = position(effect)
    wait(3600)
    effect.step()
    most = (DEFAULT_RATE + LONGEST_STEP_SECONDS) / DEFAULT_RATE
    assert position(effect) - before == pytest.approx(HUE * most)


def test_an_effect_started_again_begins_with_one_step(
    wait: Callable[[float], None],
) -> None:
    effect = running(RainbowEffect)
    effect.step()
    effect._deactivate()
    wait(0.2)
    effect.activate(MagicMock(effective_pixel_count=8))
    before = position(effect)
    effect.step()
    assert position(effect) - before == pytest.approx(HUE)


def test_a_step_that_raises_is_not_added_to_the_next_one(
    wait: Callable[[float], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    effect = running(RainbowEffect)
    effect.step()
    with monkeypatch.context() as broken:
        broken.setattr(effect, "effect_loop", MagicMock(side_effect=ValueError))
        wait(DEFAULT_RATE)
        effect.step()
    before = position(effect)
    wait(DEFAULT_RATE)
    effect.step()
    assert position(effect) - before == pytest.approx(HUE)


def test_a_frame_before_the_first_step_takes_it(wait: Callable[[float], None]) -> None:
    effect = running(SingleColorEffect, color="#ff0000", speed=1.0)
    effect._render()
    assert effect.pixels is not None
    assert np.all(effect.pixels == (255, 0, 0))


def test_the_step_that_was_planned_does_not_come_twice(
    wait: Callable[[float], None],
) -> None:
    effect = running(RainbowEffect)
    (planned,) = effect.own_draws
    start = position(effect)
    effect._render()
    assert position(effect) - start == pytest.approx(HUE)

    wait(0.3 * DEFAULT_RATE)
    assert planned.draw() == pytest.approx(0.7 * DEFAULT_RATE)
    effect._render()
    assert position(effect) - start == pytest.approx(HUE)

    wait(0.7 * DEFAULT_RATE)
    assert planned.draw() == pytest.approx(DEFAULT_RATE)
    assert position(effect) - start == pytest.approx(2 * HUE)


def test_an_effect_that_was_started_again_takes_its_first_step_early_again(
    wait: Callable[[float], None],
) -> None:
    effect = running(RainbowEffect)
    effect._render()  # the planned step never came
    effect._deactivate()
    effect.activate(MagicMock(effective_pixel_count=5))
    effect._render()
    assert effect.pixels is not None and effect.pixels.any()
    assert effect.pixels.shape == (5, 3)


def test_two_threads_do_not_take_the_first_step_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The light and its effect can be drawn on different ones. Neither waits."""
    effect = running(RainbowEffect)
    (planned,) = effect.own_draws
    began, let_go = threading.Event(), threading.Event()

    def slow_loop() -> None:
        began.set()
        let_go.wait(5)

    draw = MagicMock(side_effect=slow_loop)
    monkeypatch.setattr(effect, "effect_loop", draw)
    frame = threading.Thread(target=effect._render)
    frame.start()
    try:
        assert began.wait(5)
        assert planned.draw() == FIRST_STEP_RETRY_S
        assert draw.call_count == 1
    finally:
        let_go.set()
        frame.join(5)
    planned.draw()
    assert draw.call_count == 1


def test_a_first_step_that_raises_costs_no_frame(
    wait: Callable[[float], None],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    effect = running(RainbowEffect)
    broken = MagicMock(side_effect=ValueError)
    monkeypatch.setattr(effect, "effect_loop", broken)
    effect._render()
    effect._render()
    assert broken.call_count == 1
    assert len(logged(caplog, "ledfx.effects.temporal", logging.ERROR)) == 1


@pytest.mark.parametrize(
    ("effect_type", "config"),
    [
        (PixelsEffect, {}),
        (PixelsEffect, {"build_up": True}),
        (RandomFlashEffect, {}),
    ],
)
def test_a_frame_sees_no_half_done_step(
    wait: Callable[[float], None],
    monkeypatch: pytest.MonkeyPatch,
    effect_type: type[TemporalEffect],
    config: dict[str, object],
) -> None:
    """The light can be drawn on another thread meanwhile."""
    seen: list[tuple[np.ndarray, np.ndarray]] = []

    @Effect.no_registration
    class Watched(effect_type):  # type: ignore[misc, valid-type]
        def __setattr__(self, name: str, value: object) -> None:
            if name == "pixels" and isinstance(value, np.ndarray):
                seen.append((value, value.copy()))
            super().__setattr__(name, value)

    # Every step flashes.
    monkeypatch.setattr(np.random, "random", lambda: 0.0)
    effect = running(effect_type, **config)
    monkeypatch.setattr(effect, "__class__", Watched)
    effect.pixels = effect.pixels
    for _ in range(5):
        wait(1.5)
        effect.step()

    assert any(shown.any() for shown, _ in seen)
    for shown, as_it_was_first in seen:
        np.testing.assert_array_equal(shown, as_it_was_first)


def test_a_step_says_which_light_it_is_for() -> None:
    """A recording for a report file counts it for that light, and not as a frame."""
    effect = running(RainbowEffect)
    light = MagicMock(pixel_count=8, effective_pixel_count=8, id="vrt_a")
    effect.deactivate()
    effect.activate(light)
    [steps] = effect.own_draws
    assert (steps.light_id, steps.is_step) == ("vrt_a", True)
