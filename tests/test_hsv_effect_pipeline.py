"""HSV effects draw in float32 what the plain formula gives in float64.

A color can be off by a rounding, far less than 1 of 255. And an LED can show the
gradient's color beside its own, but only where its hue lies on the border between
the two, to within a rounding. Any other color is a fault, so a test that allows
for the whole step from one color to the next would let faults through."""

import random
import timeit
from typing import NamedTuple
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.effects import EffectRegistry
from ledfx.effects.hsv_effect import HSVEffect
from tests.test_utilities.fake_ledfx import fake_ledfx

Numbers = NDArray[np.float64]

# How far roundings move a hue (that of Marching, three sines one after the other, by
# 6e-6), and how far one moves a place in the gradient, as a part of its length.
HUE_ROUNDING = 2e-5
PLACE_ROUNDING = 2.5e-7


class Frame(NamedTuple):
    hsv: Numbers
    gradient: Numbers
    pixels: Numbers


def plain_places(hues: Numbers, fix_hues: bool, colors: int) -> Numbers:
    places = hues % 1
    if fix_hues:
        places = 0.5 * np.sin((places - 0.5) * np.pi) + 0.5
    return places * (colors - 1)


def plain_colors(places: Numbers, frame: Frame) -> Numbers:
    last = frame.gradient.shape[1] - 1
    colors = frame.gradient[:, np.clip(places, 0, last).astype(int)].T
    saturation, value = frame.hsv[:, 1:2], frame.hsv[:, 2:]
    brightest = colors.max(axis=1, keepdims=True)
    return (colors + (brightest - colors) * (1 - saturation)) * value


def off_by(frame: Frame, fix_hues: bool) -> float:
    """How far the worst LED is from the plain formula, or from what that gives a
    rounding to either side, if that is nearer."""
    hues, colors = frame.hsv[:, 0], frame.gradient.shape[1]
    places = plain_places(hues, fix_hues, colors)
    good = [
        places,
        places - PLACE_ROUNDING * colors,
        places + PLACE_ROUNDING * colors,
        # Hues start again after 1, so this can be the other end of the gradient.
        plain_places(hues - HUE_ROUNDING, fix_hues, colors),
        plain_places(hues + HUE_ROUNDING, fix_hues, colors),
    ]
    off = [np.abs(frame.pixels - plain_colors(p, frame)).max(axis=1) for p in good]
    return float(np.min(off, axis=0).max())


@pytest.mark.parametrize("count", [1, 17, 256, 5000, 16384])
@pytest.mark.parametrize("fix_hues", [False, True])
@pytest.mark.parametrize("largest_hue", [1, 2, 1000])
def test_hues_saturations_and_values(
    count: int, fix_hues: bool, largest_hue: int
) -> None:
    rng = np.random.default_rng(72)
    # From one end of the gradient to the other, or any.
    hues = np.linspace(0, 1, count)
    if largest_hue > 1:
        hues = rng.uniform(-largest_hue, largest_hue, count)
    hsv = np.column_stack((hues, rng.uniform(-0.1, 1.1, count), rng.random(count)))
    effect = HSVEffect(fake_ledfx(), {"fix_hues": fix_hues})
    effect.activate(
        MagicMock(effective_pixel_count=count, pixel_count=count, frame_at=None)
    )
    effect._assert_gradient()
    assert effect._gradient_curve is not None and effect.hsv_array is not None
    gradient = rng.uniform(0, 255, effect._gradient_curve.shape)
    effect._gradient_curve = gradient
    effect.hsv_array[:] = hsv
    effect.render()
    assert effect.pixels is not None
    assert off_by(Frame(hsv, gradient, effect.pixels), fix_hues) < 1e-3


def plain_sine(_effect: HSVEffect, a: Numbers) -> None:
    a[:] = 0.5 * np.sin(2 * np.pi * a) + 0.5


@pytest.mark.parametrize("fix_hues", [False, True])
def test_the_top_of_a_sine_is_the_end_of_the_gradient(fix_hues: bool) -> None:
    """As a hue, 1 is 0. A sine that reached it showed the gradient's first color
    among its last ones."""
    effect = HSVEffect(fake_ledfx(), {"fix_hues": fix_hues})
    effect.activate(
        MagicMock(effective_pixel_count=10001, pixel_count=10001, frame_at=None)
    )
    around_the_top = np.linspace(0.249, 0.251, 10001)
    ours, plain = around_the_top.copy(), around_the_top.copy()
    effect.array_sin(ours)
    plain_sine(effect, plain)
    assert ours.max() < 1
    np.testing.assert_allclose(ours, plain, rtol=0, atol=2e-7)
    colors = effect.gradient_pixel_count
    assert effect._places_in_the_gradient(ours).min() > 0.99 * colors


def hsv_effects() -> dict[str, type[HSVEffect]]:
    classes = EffectRegistry(fake_ledfx()).classes()
    return {
        name: effect_class
        for name, effect_class in classes.items()
        # Blade Power+ has a way of its own, and a test in test_effect_numeric_hotspots.
        if issubclass(effect_class, HSVEffect) and name != "blade_power_plus"
    }


def frames_of(
    monkeypatch: pytest.MonkeyPatch, effect_type: type[HSVEffect], fix_hues: bool
) -> list[Frame]:
    """Two seconds, with the same chance, clock and bass each time."""
    random.seed(0)
    np.random.seed(0)
    clock = MagicMock(return_value=1000.0)
    monkeypatch.setattr(timeit, "default_timer", clock)
    core = fake_ledfx()
    core.audio_service = MagicMock()
    effect = effect_type(core, {"fix_hues": fix_hues})
    effect.activate(
        MagicMock(effective_pixel_count=16384, pixel_count=16384, frame_at=None)
    )
    frames = []
    for frame in range(60):
        clock.return_value += 1 / 30
        effect.log_sec()
        if "_lows_power" in vars(effect):  # not all of them hear the bass
            vars(effect)["_lows_power"] = frame % 15 / 30
        effect._assert_gradient()
        gradient = effect._gradient_curve
        effect.render()
        assert gradient is not None
        assert effect.pixels is not None and effect.hsv_array is not None
        frames.append(Frame(effect.hsv_array.copy(), gradient, effect.pixels.copy()))
    return frames


@pytest.mark.parametrize("fix_hues", [False, True])
@pytest.mark.parametrize("name", sorted(hsv_effects()))
def test_each_effect(
    monkeypatch: pytest.MonkeyPatch, name: str, fix_hues: bool
) -> None:
    """Its sines too, which are in float32 as well."""
    effect_type = hsv_effects()[name]
    drawn = frames_of(monkeypatch, effect_type, fix_hues)
    monkeypatch.setattr(HSVEffect, "array_sin", plain_sine)
    plain = frames_of(monkeypatch, effect_type, fix_hues)
    for ours, theirs in zip(drawn, plain, strict=True):
        np.testing.assert_array_equal(ours.gradient, theirs.gradient)
        assert off_by(theirs._replace(pixels=ours.pixels), fix_hues) < 0.01
