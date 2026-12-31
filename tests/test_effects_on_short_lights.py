"""Effects that work out places from a share of the light, on few LEDs."""

from types import SimpleNamespace

import numpy as np
import pytest

from ledfx.effects import metro
from ledfx.effects.melt_and_sparkle import MeltSparkle
from ledfx.effects.metro import MetroEffect
from ledfx.effects.real_strobe import Strobe
from ledfx.effects.vumeter import VuMeterAudioEffect
from tests.test_utilities.fake_ledfx import fake_ledfx


def _lit(pixels: np.ndarray) -> list[int]:
    return np.flatnonzero(pixels.max(-1) > 0).tolist()


@pytest.mark.parametrize("leds", [1, 10, 99, 100, 300])
@pytest.mark.parametrize("loud", [0.0, 0.5, 1.0])
def test_the_marks_of_the_vu_meter_are_on_the_light(leds: int, loud: float) -> None:
    effect = VuMeterAudioEffect(fake_ledfx(), {"color_peak": "#0000FF"})
    effect.pixels = np.zeros((leds, 3))
    effect.volume_peak = loud
    effect.volume_min_peak = 1 - loud
    effect.volume_min = 0

    effect.render()

    width = max(1, leds // 100)
    place = int(leds * loud)
    # The mark of the quiet ends where the mark of the loud begins.
    marks = range(max(0, place - width), min(leds, place + width))
    assert _lit(effect.pixels) == list(marks)


def test_the_small_flashes_of_real_strobe_reach_both_ends() -> None:
    effect = Strobe(fake_ledfx(), {"strobe_width": 3, "strobe_decay_rate": 1.0})
    effect.pixels = np.zeros((5, 3))
    effect.on_activate(5)
    np.random.seed(0)
    starts = set()
    for _ in range(100):
        effect.hits.add(effect.now)
        effect.passed = 1 / 60
        effect.render()
        starts.add(_lit(effect.pixels)[0])
    assert starts == {0, 1, 2}


@pytest.mark.parametrize("leds", [1, 5])
def test_the_flashes_of_melt_and_sparkle_reach_both_ends(leds: int) -> None:
    effect = MeltSparkle(fake_ledfx(), {"strobe_width": 0, "strobe_blur": 0})
    effect.pixels = np.zeros((leds, 3))
    # The flashes are drawn over the bright lava, so they are found by where the
    # overlay of the newest one is.
    super(MeltSparkle, effect).on_activate(leds)
    effect.on_activate(leds)
    np.random.seed(0)
    starts = set()
    for _ in range(100):
        effect.hits.add(effect.now)
        effect.passed = 1 / 60
        effect.render()
        # A flash has to be there at all: on a one-LED light `argmax` of an
        # overlay with nothing in it is 0 too, so the set below would accept a
        # render that flashes nowhere.
        assert effect.strobe_overlay.any()
        starts.add(int(np.argmax(effect.strobe_overlay)))
    assert starts == set(range(leds))


@pytest.mark.parametrize(
    ("leds", "flashes"),
    [
        (1, [[0], [0], [0], [0]]),
        (4, [[0, 1, 2, 3], [0], [0, 2], [0, 2]]),
        (8, [list(range(8)), [0, 1, 2], [0, 4], [0, 2, 4, 6]]),
        (16, [list(range(16)), list(range(7)), [0, 1, 2, 8, 9, 10], [0, 4, 8, 12]]),
    ],
)
def test_metro_shows_parts_on_a_short_light(
    leds: int, flashes: list[list[int]], monkeypatch: pytest.MonkeyPatch
) -> None:
    config = MetroEffect.config_model().model_validate({"steps": 4})
    effect = MetroEffect(fake_ledfx(), config)
    effect.pixels = np.zeros((leds, 3))
    for step, expected in enumerate(flashes):
        for now, lit in ((step + 0.1, expected), (step + 0.9, list[int]())):
            now += effect.start_time
            monkeypatch.setattr(
                metro, "timeit", SimpleNamespace(default_timer=lambda now=now: now)
            )
            effect.render()
            assert _lit(effect.pixels) == lit
