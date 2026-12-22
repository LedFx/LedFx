"""Strip effects draw within a light's range, so that their brightness and
background settings do what they say."""

from types import SimpleNamespace

import numpy as np
import pytest

from ledfx.effects import Effect
from ledfx.effects.blade_power_plus import BladePowerPlus
from ledfx.effects.crawler import Crawler
from ledfx.effects.fire import Fire
from ledfx.effects.power import PowerAudioEffect
from tests.test_utilities.fake_ledfx import fake_ledfx

PIXELS = 100
SILENCE = SimpleNamespace(
    lows_power=lambda filtered=True: 0.0,
    mids_power=lambda filtered=True: 0.0,
    high_power=lambda filtered=True: 0.0,
    onset=lambda: False,
)


def _stopped(effect_class: type[Effect], pixel_count: int, settings: object) -> Effect:
    config = effect_class.config_model().model_validate(settings)
    effect = effect_class(fake_ledfx(), config)
    effect.pixels = np.zeros((pixel_count, 3))
    return effect


def _made(
    effect_class: type[Effect], pixel_count: int = PIXELS, **settings: object
) -> Effect:
    """The effect, ready to draw pixel_count pixels."""
    effect = _stopped(effect_class, pixel_count, settings)
    for base in (*effect_class.__bases__, effect_class):
        on_activate = getattr(base, "on_activate", None)
        if on_activate is not None:
            on_activate(effect, pixel_count)
    return effect


def _sent(effect: Effect) -> np.ndarray:
    pixels = effect.get_pixels()
    assert pixels is not None
    return pixels


# Brightness


def test_blade_power_applies_its_brightness_once() -> None:
    brightest = []
    for brightness in (1.0, 0.5):
        effect = _made(BladePowerPlus, blur=0, brightness=brightness)
        assert isinstance(effect, BladePowerPlus)
        effect.audio_data_updated(SimpleNamespace(lows_power=lambda: 1.0))
        effect.render()
        brightest.append(_sent(effect).max())

    full, half = brightest
    assert half == pytest.approx(full / 2)


def test_fire_stays_in_range_at_any_heat() -> None:
    effect = _made(Fire)
    assert isinstance(effect, Fire)
    effect.spark_pixels[:] = np.linspace(0, 4, PIXELS)

    effect.render()

    assert effect.pixels is not None
    assert effect.pixels.min() >= 0
    assert effect.pixels.max() <= 255


# Crawler


def test_crawler_chops_its_brightness_apart_from_its_hues() -> None:
    effect = _made(Crawler)
    assert isinstance(effect, Crawler)
    effect.timestep = 1e9  # a second in, so that the chop has moved on

    effect.render_hsv()

    assert effect.hsv_array is not None
    hue, value = effect.hsv_array[:, 0], effect.hsv_array[:, 2]
    unchopped = effect.sin(hue) ** 2
    assert np.abs(value - unchopped).max() > 0.1


# Power


def _flat_melbank(filtered: bool, size: int) -> np.ndarray:
    return np.zeros(size)


def _no_lows(filtered: bool) -> float:
    return 0.0


def test_power_sparks_on_a_short_strip(monkeypatch: pytest.MonkeyPatch) -> None:
    effect = _made(PowerAudioEffect, pixel_count=10)
    assert isinstance(effect, PowerAudioEffect)
    monkeypatch.setattr(effect, "melbank", _flat_melbank)

    effect.audio_data_updated(SimpleNamespace(onset=lambda: True, lows_power=_no_lows))

    assert effect.sparks_overlay.any()
