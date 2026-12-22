"""How the phases of an HSV effect move with time, and what its hues become."""

from typing import TypeVar

import numpy as np
import pytest

from ledfx.effects.crawler import Crawler
from ledfx.effects.energy2 import Energy2
from ledfx.effects.hsv_effect import LOOP_SECONDS, HSVEffect
from ledfx.effects.lava_lamp import Lavalamp
from ledfx.effects.marching import Marching
from tests.test_utilities.fake_ledfx import fake_ledfx

EffectT = TypeVar("EffectT", bound=HSVEffect)

FRAME = 1 / 60
A_DAY = 24 * 3600.0


def drawing(
    effect_type: type[EffectT], now: float, pixels: int = 30, **config: object
) -> EffectT:
    """An effect that starts when its clock says now, and hears nothing."""
    effect = effect_type(fake_ledfx(), config)
    effect.pixels = np.zeros((pixels, 3))
    HSVEffect.on_activate(effect, pixels)
    effect.on_activate(pixels)
    effect._drawn_at = effect.now = now
    effect.render()
    return effect


def draw(effect: HSVEffect, seconds: float = FRAME) -> None:
    effect.now += seconds
    effect.render()


def step_of(effect: HSVEffect, name: str) -> float:
    """How far the next frame moves a phase, the short way around."""
    before = effect._phases[name]
    draw(effect)
    return abs((effect._phases[name] - before + 0.5) % 1.0 - 0.5)


@pytest.mark.parametrize("uptime", [0.0, A_DAY], ids=["just started", "after a day"])
@pytest.mark.parametrize(
    ("effect_type", "name", "fastest"),
    [
        # The pace of the phase at full bass: speed * chop + reactivity.
        (Crawler, "t3", 0.5 * 30 + 0.25),
        (Lavalamp, "t1", 7 * 1.004),
        (Lavalamp, "t2", 14 * 1.007),
    ],
)
def test_the_bass_changes_the_speed_and_makes_no_jump(
    effect_type: type[Crawler] | type[Lavalamp],
    name: str,
    fastest: float,
    uptime: float,
) -> None:
    effect = drawing(effect_type, now=uptime)
    effect._lows_power = 1.0
    assert step_of(effect, name) == pytest.approx(FRAME * fastest / LOOP_SECONDS)


def test_a_new_speed_goes_on_from_where_the_effect_is() -> None:
    effect = drawing(Marching, now=A_DAY, speed=0.1)
    effect.update_config({"speed": 0.2})
    assert step_of(effect, "t1") == pytest.approx(FRAME * 0.2 * 20 / LOOP_SECONDS)


def test_lights_with_the_same_settings_move_together() -> None:
    """Whenever each was started, and also after one stood still for a while."""
    first = drawing(Marching, now=1000.0)
    second = drawing(Marching, now=1033.0)
    draw(first, seconds=33.0)
    for _ in range(100):
        draw(first)
        draw(second)
    assert first._phases == pytest.approx(second._phases)


@pytest.mark.parametrize("pixels", [1, 2, 3])
def test_a_short_light_shows_every_hue(pixels: int) -> None:
    """The hue of Energy 2 moves through the whole gradient. It used to be
    rounded to as many steps as the light has pixels."""
    effect = drawing(Energy2, now=0.0, pixels=pixels, speed=1.0)
    colors: set[bytes] = set()
    for _ in range(200):
        effect.now += LOOP_SECONDS / 200
        effect.render()
        assert effect.pixels is not None
        brightest = effect.pixels.max(axis=1, keepdims=True)
        if (brightest > 0).all():
            colors.add(np.round(effect.pixels / brightest * 8).tobytes())
    assert len(colors) > 10
