"""Color speed: how long a light takes for the whole gradient."""

from unittest.mock import MagicMock

import pytest

from ledfx.effects.gradient import TemporalGradientEffect
from tests.test_utilities.fake_ledfx import fake_ledfx

Color = tuple[float, ...]


def first_led(
    steps: int, *, leds: int, drawn: int | None = None, speed: float = 1
) -> list[Color]:
    """The first LED's color in each step of Gradient, on a light that draws fewer
    pixels than it has LEDs if they are grouped."""
    core = fake_ledfx()
    core.drawing = MagicMock()  # only the test runs a step
    effect = TemporalGradientEffect(core, {"gradient_roll": speed})
    effect.activate(MagicMock(pixel_count=leds, effective_pixel_count=drawn or leds))
    colors: list[Color] = []
    for _ in range(steps):
        effect.effect_loop()
        assert effect.pixels is not None
        colors.append(tuple(effect.pixels[0]))
    return colors


@pytest.mark.parametrize("speed", [0.05, 1, 2.5])
@pytest.mark.parametrize("leds", [1, 2, 8, 49])
def test_a_small_light_takes_as_long_as_one_with_50_leds(
    leds: int, speed: float
) -> None:
    assert first_led(60, leds=leds, speed=speed) == first_led(60, leds=50, speed=speed)


def test_a_grouped_small_light_takes_as_long_too() -> None:
    assert first_led(60, leds=40, drawn=4) == first_led(60, leds=50)


@pytest.mark.parametrize(
    ("leds", "drawn"), [(64, 64), (128, 128), (320, 32)], ids=["64", "128", "grouped"]
)
def test_a_longer_light_moves_by_one_pixel_a_step(leds: int, drawn: int) -> None:
    """Also one whose grouped LEDs leave fewer than 50 to draw."""
    colors = first_led(drawn + 1, leds=leds, drawn=drawn)
    assert colors.index(colors[0], 1) == drawn
