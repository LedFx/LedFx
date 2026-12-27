"""What an effect does in a frame depends on the time since the last one, not on
how many frames its light draws."""

import timeit
from collections.abc import Callable
from typing import TypeVar
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.effects import LONGEST_STEP_SECONDS, USUAL_FRAME_RATE, Effect
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.magnitude import MagnitudeAudioEffect
from ledfx.effects.math import ExpFilter
from ledfx.effects.scan import ScanAudioEffect
from ledfx.effects.single_color import SingleColorEffect
from ledfx.utils import AVAILABLE_FPS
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


def test_the_usual_frame_rate_is_the_default_of_a_light() -> None:
    assert next(fps for fps in AVAILABLE_FPS if fps >= 60) == USUAL_FRAME_RATE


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


@pytest.mark.parametrize("frame_rate", FRAME_RATES)
def test_a_simulation_does_as_many_steps_at_any_frame_rate(frame_rate: float) -> None:
    effect = MagnitudeAudioEffect(fake_ledfx(), {})
    effect.passed = 1 / frame_rate
    steps = [effect.whole_steps() for _ in range(round(frame_rate))]
    assert sum(steps) == pytest.approx(USUAL_FRAME_RATE, abs=1)


def test_a_simulation_does_one_step_in_a_usual_frame_early_or_late() -> None:
    effect = MagnitudeAudioEffect(fake_ledfx(), {})
    steps = []
    for early_or_late in (0.9, 1.1, 1.1, 0.8, 1.0, 1.2, 0.9):
        effect.passed = early_or_late / USUAL_FRAME_RATE
        steps.append(effect.whole_steps())
    assert steps == [1] * 7


def test_a_late_frame_counts_for_no_more_steps_than_the_effect_allows() -> None:
    effect = MagnitudeAudioEffect(fake_ledfx(), {})
    effect.passed = 6 / USUAL_FRAME_RATE
    assert [effect.whole_steps(at_most=1.5) for _ in range(4)] == [2, 1, 2, 1]
