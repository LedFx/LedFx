"""Twinklefox: how many pixels are lit, and what sound does to them."""

import numpy as np
import pytest

from ledfx.effects.twinklefox import Twinklefox
from tests.test_utilities.fake_ledfx import fake_ledfx

FRAME = 1 / 60


def _twinklefox(pixels: int = 5000, **config: object) -> Twinklefox:
    effect = Twinklefox(fake_ledfx(), config)
    effect.pixels = np.zeros((pixels, 3))
    effect.on_activate(pixels)
    effect.now = effect.last_time
    return effect


def _render(effect: Twinklefox, seconds: float = FRAME, power: float = 0.0) -> None:
    effect._power = power
    for _ in range(round(seconds / FRAME)):
        effect.now += FRAME
        effect.render()


def _lit_share(effect: Twinklefox) -> float:
    return float((effect.phase < 1.0).mean())


@pytest.mark.parametrize("density", [0.1, 0.5, 1.0])
def test_density_is_the_share_of_lit_pixels_without_sound(density: float) -> None:
    effect = _twinklefox(density=density, speed=1.0)
    assert _lit_share(effect) == pytest.approx(density, abs=0.03)
    _render(effect, seconds=3)
    assert _lit_share(effect) == pytest.approx(density, abs=0.03)


def test_the_loudest_sound_lights_every_dark_pixel() -> None:
    effect = _twinklefox(density_reactivity=1.0)
    _render(effect, power=1.0)
    assert (effect.phase <= 1.0).all()


def test_without_reactivity_sound_changes_nothing() -> None:
    effect = _twinklefox(speed_reactivity=0.0, density_reactivity=0.0)
    before = effect.phase.copy()
    _render(effect, power=1.0)
    going_on = effect.phase > 0.0
    np.testing.assert_allclose(
        (effect.phase - before)[going_on],
        (effect.speed_modifier * FRAME / effect.twinkle_seconds)[going_on],
    )
    assert _lit_share(effect) == pytest.approx(0.3, abs=0.03)


def test_sound_speeds_the_twinkles_up() -> None:
    quiet, loud = _twinklefox(pixels=1), _twinklefox(pixels=1)
    for effect in (quiet, loud):
        effect.phase[:] = 0.1
        effect.speed_modifier[:] = 1.0
    _render(quiet)
    _render(loud, power=1.0)
    assert loud.phase[0] > quiet.phase[0] > 0.1


@pytest.mark.parametrize(
    ("phase_peak", "brightness"),
    [(0.0, [1.0, 0.5, 0.0]), (0.5, [0.0, 1.0, 0.0]), (1.0, [0.0, 0.5, 0.0])],
)
@pytest.mark.filterwarnings("error")
def test_a_twinkle_is_brightest_at_its_peak(
    phase_peak: float, brightness: list[float]
) -> None:
    effect = _twinklefox(pixels=3, phase_peak=phase_peak)
    effect.speed_modifier[:] = 0.0
    effect.phase[:] = [0.0, 0.5, 1.5]
    effect.render_hsv()
    assert effect.hsv_array is not None
    np.testing.assert_allclose(effect.hsv_array[:, 2], brightness)


@pytest.mark.parametrize("pixels", [1, 2, 3])
def test_a_short_strip_renders(pixels: int) -> None:
    effect = _twinklefox(pixels=pixels, density=1.0, speed=1.0)
    _render(effect, seconds=1)
    assert effect.pixels is not None
    assert effect.pixels.shape == (pixels, 3)
    assert np.isfinite(effect.pixels).all()
