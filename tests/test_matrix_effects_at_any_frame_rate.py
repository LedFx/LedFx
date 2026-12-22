"""A matrix effect moves as fast on a light with a low frame rate as on one with a
high one. Each test lets an effect run on its own from a known state."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest
from PIL import Image

from ledfx.configuration.fields import VirtualIdStr
from ledfx.effects import USUAL_FRAME_RATE, Effect
from ledfx.effects.equalizer2d import Equalizer2d
from ledfx.effects.imagespin import Imagespin
from ledfx.effects.plasmawled import Plasmawled
from ledfx.effects.texter2d import Texter2d
from tests.test_utilities.virtuals_core import cfg, running_core

MATRIX = VirtualIdStr("matrix")
SLOW, USUAL, FAST = 31, 62, 124


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def _effect(ledfx: MagicMock, effect_type: str, **config: object) -> Effect:
    effect = ledfx.virtuals.set_effect(MATRIX, effect_type, cfg(config)).active_effect
    assert effect is not None
    effect.passed = 1 / USUAL_FRAME_RATE
    effect.render()  # the first frame sets the effect up
    return effect


def _draw_a_second(effect: Effect, frame_rate: int) -> None:
    for _ in range(frame_rate):
        effect.passed = 1 / frame_rate
        effect.render()


def test_the_ring_of_the_equalizer_spins_as_fast(ledfx: MagicMock) -> None:
    def spun(frame_rate: int) -> float:
        effect = _effect(ledfx, "equalizer2d", ring=True, spin=True)
        assert isinstance(effect, Equalizer2d)
        effect.spin_value = 0.0
        effect.impulse = 2.0
        _draw_a_second(effect, frame_rate)
        return effect.spin_value

    assert [spun(SLOW), spun(USUAL), spun(FAST)] == pytest.approx([124.0] * 3)


def test_the_peaks_of_the_equalizer_fall_as_fast(ledfx: MagicMock) -> None:
    def peak(frame_rate: int) -> float:
        effect = _effect(ledfx, "equalizer2d", peak_marks=True, peak_decay=0.02)
        assert isinstance(effect, Equalizer2d)
        effect.r = np.ones(effect.pixel_count)
        _draw_a_second(effect, frame_rate)
        effect.r = np.zeros(effect.pixel_count)
        _draw_a_second(effect, frame_rate)
        return float(effect.peaks[0])

    usual = peak(USUAL)
    assert 0.1 < usual < 0.9
    assert [peak(SLOW), peak(FAST)] == pytest.approx([usual, usual])


def test_plasma_wled_flows_as_fast_with_the_music(ledfx: MagicMock) -> None:
    def flowed(frame_rate: int) -> float:
        effect = _effect(ledfx, "plasmawled", speed_multiplication=1.0)
        assert isinstance(effect, Plasmawled)
        effect.time_modifier = 0
        effect.speedb = 0.1
        _draw_a_second(effect, frame_rate)
        return effect.time_modifier

    assert [flowed(SLOW), flowed(USUAL), flowed(FAST)] == pytest.approx([6.2] * 3)


def test_an_image_spins_as_fast(ledfx: MagicMock) -> None:
    def spun(frame_rate: int) -> float:
        effect = _effect(ledfx, "imagespin", spin=True)
        assert isinstance(effect, Imagespin)
        effect.bass_image = Image.new("RGBA", (8, 8), "white")
        effect.spin = 0.0
        effect.bar = 1
        _draw_a_second(effect, frame_rate)
        return effect.spin

    assert [spun(SLOW), spun(USUAL), spun(FAST)] == pytest.approx([62.0] * 3)


def test_the_spokes_of_texter_spin_as_fast(ledfx: MagicMock) -> None:
    def spun(frame_rate: int) -> float:
        effect = _effect(ledfx, "texter2d", text="one two", text_effect="Spokes")
        assert isinstance(effect, Texter2d)
        effect.spoke_spin = 0.0
        effect.lows_impulse = 1.0
        effect.multiplier = 1.0
        _draw_a_second(effect, frame_rate)
        return effect.spoke_spin

    assert [spun(SLOW), spun(USUAL), spun(FAST)] == pytest.approx([0.62] * 3)
