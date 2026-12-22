"""A time-based effect moves as far when its steps come late."""

import time
from collections.abc import Callable
from unittest.mock import MagicMock

import pytest

from ledfx.effects import LONGEST_STEP_SECONDS
from ledfx.effects.fade import FadeEffect
from ledfx.effects.rainbow import RainbowEffect
from ledfx.effects.singleColor import SingleColorEffect
from ledfx.effects.temporal import DEFAULT_RATE, TemporalEffect
from tests.test_utilities.fake_ledfx import fake_ledfx

# How far Rainbow, Fade and a modulated Single Color move in a step.
HUE, FADE, SINE = 0.01, 0.0015, 0.1 * 0.5 / 3.141592653589793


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
    effect = effect_type(core, config)
    effect.activate(MagicMock(effective_pixel_count=8))
    return effect


def position(effect: TemporalEffect) -> float:
    if isinstance(effect, RainbowEffect):
        return effect._hue
    if isinstance(effect, FadeEffect):
        return effect.idx
    assert isinstance(effect, SingleColorEffect)
    return effect._counter


@pytest.mark.parametrize("speed", [1.0, 10.0])
@pytest.mark.parametrize(
    ("effect_type", "config", "one_step"),
    [
        (RainbowEffect, {}, HUE),
        (FadeEffect, {}, FADE),
        (SingleColorEffect, {"modulate": True}, SINE),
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
