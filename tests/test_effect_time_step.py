"""What an effect does in a frame depends on the time since the last one, not on
how many frames its light draws."""

import timeit
from collections.abc import Callable
from typing import TypeVar
from unittest.mock import MagicMock

import pytest

from ledfx.effects import LONGEST_STEP_SECONDS, USUAL_FRAME_RATE, Effect
from ledfx.effects.magnitude import MagnitudeAudioEffect
from ledfx.effects.math import ExpFilter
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
    effect.activate(MagicMock(effective_pixel_count=256))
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
