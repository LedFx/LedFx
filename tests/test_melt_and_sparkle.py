"""Melt and Sparkle works out a power with a log and an exp, and only looks after its
strobes while there are any. It shows what its plain formulas give."""

import numpy as np
import pytest

from ledfx.effects import USUAL_FRAME_RATE, smooth
from ledfx.effects.melt_and_sparkle import MeltSparkle, _to_the_power
from tests.test_utilities.fake_ledfx import fake_ledfx

FRAME = 1 / USUAL_FRAME_RATE


def triangle(values: np.ndarray) -> np.ndarray:
    return 1 - np.abs(1 - 2 * (values % 1))


class PlainFormulas:
    """The hues, saturations and brightnesses of an effect, LED by LED."""

    def __init__(self, leds: int) -> None:
        self.wave = 0.5 * np.sin((1 - np.linspace(0, 1, leds)) * 2 * np.pi) + 0.5
        self.strobes = np.zeros(leds)

    def frame(self, effect: MeltSparkle, is_hit: bool) -> np.ndarray:
        config, leds = effect.config, len(self.wave)
        t1 = effect._direction * effect._sawtooths["t1"].position % 1.0
        bass = effect._lows_power * config.reactivity * 0.5

        hues = triangle(triangle(self.wave + bass * config.speed * 5))
        bright = self.wave.copy()
        effect.array_sin(bright)
        bright += t1
        effect.array_sin(bright)
        bright = triangle(triangle(bright + (1 - t1)) + bass)
        power = (30 - effect._mids_power) * (1 - config.lava_width) ** 2
        bright = bright**power * config.bg_bright

        if is_hit:
            length = np.clip(int(config.strobe_width**3 * leds), 1, leds)
            start = np.random.randint(leds - length + 1)
            self.strobes[start : start + length] = 1
        shown = np.column_stack(
            [hues, 1 - self.strobes, np.minimum(bright + self.strobes, 1)]
        )
        self.strobes = smooth(
            self.strobes * (1 - config.strobe_decay_rate), config.strobe_blur
        )
        return shown


@pytest.mark.parametrize("power", [0.0, 0.003, 1.0, 7.5, 30.0])
def test_a_power_by_log_and_exp_is_numpys(power: float) -> None:
    values = np.array([0.0, 1e-30, 1e-16, 0.001, 0.5, 0.999, 1.0])
    with np.errstate(divide="raise", invalid="raise"):  # no warning for the log of 0
        found = _to_the_power(values, power)
    np.testing.assert_allclose(found, values**power, atol=1e-6)


@pytest.mark.parametrize("blur", [0.0, 3.5, 10.0])
@pytest.mark.parametrize(
    "places", [[0], [2999], [40, 41, 42], [1500], [10, 2990], [0, 1500, 2999]]
)
def test_strobes_spread_as_on_the_whole_light(places: list[int], blur: float) -> None:
    """Only the LEDs near them are worked out."""
    effect = MeltSparkle(fake_ledfx(), {"strobe_blur": blur, "strobe_decay_rate": 0})
    effect.passed = FRAME
    whole = np.zeros(3000)
    whole[places] = 1
    effect.strobe_overlay = whole.copy()
    for _ in range(20):
        hsv = np.ones((3000, 3)) * 0.5
        lit = np.flatnonzero(whole)
        effect._draw_strobes(hsv, lit[0], lit[-1])

        np.testing.assert_allclose(hsv[:, 1], 0.5 - whole, rtol=0, atol=1e-12)
        np.testing.assert_allclose(
            hsv[:, 2], np.minimum(0.5 + whole, 1), rtol=0, atol=1e-12
        )
        whole = smooth(whole, blur)
        np.testing.assert_allclose(effect.strobe_overlay, whole, rtol=0, atol=1e-12)


@pytest.mark.parametrize("leds", [1, 2, 5, 60, 256, 5000])
@pytest.mark.parametrize(
    "settings",
    [
        {},
        {"lava_width": 0.0, "strobe_width": 0.0, "strobe_blur": 0.0},
        {"lava_width": 0.99, "strobe_decay_rate": 0.05, "bg_bright": 1.0},
        {"lava_width": 1.0, "strobe_width": 1.0, "strobe_blur": 10.0, "speed": 1.0},
    ],
)
def test_it_shows_what_its_formulas_give(leds: int, settings: dict[str, float]) -> None:
    effect = MeltSparkle(fake_ledfx(), settings)
    effect.pixels = np.zeros((leds, 3))
    super(MeltSparkle, effect).on_activate(leds)
    effect.on_activate(leds)
    plain = PlainFormulas(leds)
    music = np.random.default_rng(leds)
    for frame in range(200):
        effect._lows_power = music.uniform(0, 1)
        effect._mids_power = music.uniform(0, 1)
        effect.passed = FRAME
        effect.now += FRAME
        # A second strobe comes while the first one fades, and then none for long.
        is_hit = frame in (10, 20, 150)
        if is_hit:
            effect.hits.add(effect.now)

        np.random.seed(frame)
        effect.render()

        np.random.seed(frame)
        wanted = plain.frame(effect, is_hit)
        assert effect.hsv_array is not None
        np.testing.assert_allclose(effect.hsv_array, wanted, atol=2e-4)
    # Nothing is left to work out of a strobe that nobody can see any more.
    if effect.config.strobe_decay_rate == 0.25:
        assert not effect.strobe_overlay.any()
