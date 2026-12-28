"""What an effect does in a frame depends on the time since the last one, not on
how many frames its light draws."""

import timeit
from collections.abc import Callable
from typing import TypeVar
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.effect_builder.screen import Screen, Shape
from ledfx.effects import (
    LONGEST_STEP_SECONDS,
    STEPS_A_SECOND,
    USUAL_FRAME_RATE,
    Effect,
)
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.magnitude import MagnitudeAudioEffect
from ledfx.effects.math import ExpFilter
from ledfx.effects.scan import ScanAudioEffect
from ledfx.effects.single_color import SingleColorEffect
from tests.test_utilities.fake_ledfx import fake_ledfx

EffectT = TypeVar("EffectT", bound=Effect)

FRAME_RATES = [USUAL_FRAME_RATE / 2, USUAL_FRAME_RATE, USUAL_FRAME_RATE * 2]


@pytest.fixture
def wait(monkeypatch: pytest.MonkeyPatch) -> Callable[[float], None]:
    """Moves on the clock that effects read. It stands still otherwise."""
    now = 1000.0

    def moved_on(seconds: float) -> None:
        nonlocal now
        now += seconds

    monkeypatch.setattr(timeit, "default_timer", lambda: now)
    return moved_on


def running(effect_type: type[EffectT], **config: object) -> EffectT:
    core = fake_ledfx()
    core.audio_service = MagicMock()
    effect = effect_type(core, config)
    effect.activate(MagicMock(pixel_count=256, effective_pixel_count=256))
    return effect


def test_a_pause_is_not_caught_up(wait: Callable[[float], None]) -> None:
    effect = running(MagnitudeAudioEffect)
    wait(0.05)
    effect._render()
    assert effect.passed == pytest.approx(0.05)
    wait(3600)
    effect._render()
    assert effect.passed == LONGEST_STEP_SECONDS
    wait(0.05)
    effect._render()
    assert effect.passed == pytest.approx(0.05)


def test_the_first_frame_counts_from_the_activation(
    wait: Callable[[float], None],
) -> None:
    effect = MagnitudeAudioEffect(fake_ledfx(), {})
    wait(60)
    effect._ledfx.audio_service = MagicMock()
    effect.activate(MagicMock(effective_pixel_count=256))
    wait(0.01)
    effect._render()
    assert effect.passed == pytest.approx(0.01)


@pytest.mark.parametrize("frame_rate", FRAME_RATES)
def test_the_gradient_rolls_as_far_at_any_frame_rate(
    wait: Callable[[float], None], frame_rate: float
) -> None:
    """One color in each usual frame, at gradient_roll 1 on 256 pixels."""
    effect = running(MagnitudeAudioEffect, gradient_roll=1)
    start = gradient_of(effect)
    for _ in range(round(frame_rate)):
        wait(1 / frame_rate)
        effect._render()
    moved = gradient_of(effect)
    [shift] = [
        shift
        for shift in range(256)
        if np.array_equal(np.roll(start, shift, axis=1), moved)
    ]
    assert shift == pytest.approx(USUAL_FRAME_RATE, abs=1)


def gradient_of(effect: GradientEffect) -> np.ndarray:
    gradient = effect.get_gradient()
    assert gradient is not None
    return gradient.copy()


@pytest.mark.parametrize("frame_rate", FRAME_RATES)
@pytest.mark.parametrize(
    ("modulation", "in_a_second"),
    [
        ("sine", 0.1 * 0.5 / np.pi * USUAL_FRAME_RATE),
        ("breath", 0.5 * USUAL_FRAME_RATE),
    ],
)
def test_the_modulation_is_as_fast_at_any_frame_rate(
    wait: Callable[[float], None],
    modulation: str,
    in_a_second: float,
    frame_rate: float,
) -> None:
    effect = running(
        ScanAudioEffect, full_grad=True, modulate=True, modulation_effect=modulation
    )
    for _ in range(round(frame_rate)):
        wait(1 / frame_rate)
        effect._render()
    assert effect._counter == pytest.approx(in_a_second)


def test_the_sine_goes_on_from_its_end(wait: Callable[[float], None]) -> None:
    effect = running(
        ScanAudioEffect, full_grad=True, modulate=True, modulation_effect="sine"
    )
    effect._counter = 2 * np.pi - 0.001
    wait(1 / USUAL_FRAME_RATE)
    effect._render()
    assert effect._counter == pytest.approx(0.1 * 0.5 / np.pi - 0.001)


@pytest.mark.parametrize("frame_rate", FRAME_RATES)
def test_the_modulation_of_a_time_based_effect_keeps_to_its_own_steps(
    frame_rate: float,
) -> None:
    effect = SingleColorEffect(fake_ledfx(), {"modulate": True})
    effect.pixels = np.zeros((256, 3))
    effect.passed = 1 / frame_rate  # of the light that shows it
    effect.effect_loop()
    assert effect._counter == pytest.approx(0.1 * 0.5 / np.pi)


@pytest.mark.parametrize("target", [0.0, 1.0], ids=["falls", "rises"])
@pytest.mark.parametrize("updates", [0.5, 1, 2.5])
def test_a_filter_takes_as_long_in_steps_of_any_length(
    target: float, updates: float
) -> None:
    in_one = ExpFilter(0.5, alpha_decay=0.1, alpha_rise=0.3)
    in_many = ExpFilter(0.5, alpha_decay=0.1, alpha_rise=0.3)
    in_one.update(target, updates)
    for _ in range(10):
        in_many.update(target, updates / 10)
    assert in_one.value == pytest.approx(in_many.value)


def test_what_fades_is_as_dark_after_a_second_at_any_frame_rate() -> None:
    effect = MagnitudeAudioEffect(fake_ledfx(), {})
    after_a_second = []
    for frame_rate in FRAME_RATES:
        effect.passed = 1 / frame_rate
        after_a_second.append(effect.still_there(0.95) ** frame_rate)
    assert after_a_second == pytest.approx([0.95**USUAL_FRAME_RATE] * 3)


@pytest.mark.parametrize("frame_rate", [24, 30, 40, 50, 60, 62.5, 100, 120, 125])
def test_a_simulation_does_as_many_steps_at_any_frame_rate(frame_rate: float) -> None:
    effect = MagnitudeAudioEffect(fake_ledfx(), {})
    effect.passed = 1 / frame_rate
    steps = [effect.whole_steps() for _ in range(round(20 * frame_rate))]
    assert sum(steps) == pytest.approx(20 * STEPS_A_SECOND, abs=1)


@pytest.mark.parametrize("frame_rate", [60, 120])
def test_without_sound_each_step_has_its_frame(frame_rate: int) -> None:
    """Also when the frames are up to 4 ms early or late."""
    effect = MagnitudeAudioEffect(fake_ledfx(), {})
    off = np.random.default_rng(0).uniform(-0.004, 0.004, 10 * frame_rate)
    steps = []
    for passed in np.diff(np.arange(1, off.size + 1) / frame_rate + off, prepend=0):
        effect.passed = float(passed)
        steps.append(effect.whole_steps())
    assert steps == ([1] if frame_rate == 60 else [0, 1]) * 600


# How many steps each frame does, over and over.
STEPS_OF_FRAMES = {120: [0, 1], 60: [1], 40: [1, 2], 30: [2], 24: [2, 3], 20: [3]}


@pytest.mark.parametrize("fps", STEPS_OF_FRAMES)
def test_a_step_goes_by_when_its_frame_was_due(fps: int) -> None:
    """However early or late it is drawn: each waits for those of other lights."""
    light = MagicMock(frame_at=1000.0)
    effect = MagnitudeAudioEffect(fake_ledfx(), {})
    effect._virtual = light
    effect.whole_steps()
    chance = np.random.default_rng(0)
    steps = []
    for _ in range(100 * fps):
        light.frame_at += 1 / fps
        effect.passed = float(chance.uniform(0.001, 0.05))
        steps.append(effect.whole_steps())
    pattern = STEPS_OF_FRAMES[fps]
    assert steps == pattern * (len(steps) // len(pattern))


@pytest.mark.parametrize("begins_at", [0, 1])
@pytest.mark.parametrize("since_the_start", [0.001, 0.006, 0.0125, 0.2])
def test_at_120_all_lights_step_on_the_beat(
    begins_at: int, since_the_start: float
) -> None:
    """Whenever they were started: halfway between two beats there is no new sound."""
    light = MagicMock()
    effect = MagnitudeAudioEffect(fake_ledfx(), {})
    effect._virtual = light
    effect.passed = since_the_start
    light.frame_at = begins_at / 120
    effect.whole_steps()
    for half_beat in range(begins_at + 1, 1000):
        light.frame_at = half_beat / 120
        assert effect.whole_steps() == (half_beat % 2 == 0)


def test_steps_on_the_screen_go_by_the_time(wait: Callable[[float], None]) -> None:
    core = fake_ledfx()
    core.audio_service = MagicMock()
    effect = MagnitudeAudioEffect(core, {})
    effect.activate(Screen(Shape(pixel_count=64, rows=1)))
    steps = []
    for _ in range(30):
        wait(1 / 30)
        effect._render()
        steps.append(effect.whole_steps())
    assert steps == [2] * 30


def test_the_steps_count_from_the_activation(wait: Callable[[float], None]) -> None:
    """Lights that were grouped anew, or off for a while, start the same effect again:
    what they missed is no jump."""
    light = MagicMock(effective_pixel_count=64, frame_at=1000.0)
    effect = MagnitudeAudioEffect(fake_ledfx(), {})
    effect._ledfx.audio_service = MagicMock()
    steps = []
    for _ in range(2):
        effect.activate(light)
        for _ in range(3):
            wait(1 / 60)
            light.frame_at += 1 / 60
            effect._render()
            steps.append(effect.whole_steps())
        effect.deactivate()
        wait(5)
        light.frame_at += 5
    assert steps == [1] * 6


def test_after_a_pause_the_steps_make_up_for_no_more_than_the_longest_one() -> None:
    light = MagicMock(frame_at=1000.0)
    effect = MagnitudeAudioEffect(fake_ledfx(), {})
    effect._virtual = light
    effect.whole_steps()
    light.frame_at += 60
    assert effect.whole_steps() == round(LONGEST_STEP_SECONDS * STEPS_A_SECOND)
    light.frame_at += 1 / 60
    assert effect.whole_steps() == 1


def test_a_late_frame_counts_for_no_more_steps_than_the_effect_allows() -> None:
    effect = MagnitudeAudioEffect(fake_ledfx(), {})
    effect.passed = 6 / STEPS_A_SECOND
    assert [effect.whole_steps(at_most=1.5) for _ in range(4)] == [1, 2, 1, 2]
