"""Strip effects draw within a light's range, so that their brightness and
background settings do what they say."""

import timeit
from types import SimpleNamespace

import numpy as np
import pytest

from ledfx.effects import Effect
from ledfx.effects.blade_power_plus import BladePowerPlus
from ledfx.effects.crawler import Crawler
from ledfx.effects.fire import Fire
from ledfx.effects.metro import MetroEffect
from ledfx.effects.pixels import PixelsEffect
from ledfx.effects.power import PowerAudioEffect
from ledfx.effects.scan_and_flare import ScanAndFlareAudioEffect
from ledfx.effects.scan_multi import ScanMultiAudioEffect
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
    effect._drawn_at = 1.0  # a second in, so that the chop has moved on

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


# Background

GREY = {"background_color": "#202020", "blur": 0}


@pytest.mark.parametrize(
    "effect_class", [ScanAndFlareAudioEffect, ScanMultiAudioEffect]
)
def test_scans_show_the_background_as_set(effect_class: type[Effect]) -> None:
    effect = _made(effect_class, **GREY)
    assert isinstance(effect, ScanAndFlareAudioEffect | ScanMultiAudioEffect)
    effect.audio_data_updated(SILENCE)

    effect.render()

    np.testing.assert_array_equal(_sent(effect), np.full((PIXELS, 3), 0x20))


def test_metro_shows_the_background_as_set_between_flashes() -> None:
    effect = _made(MetroEffect, pulse_period=10, steps=1, **GREY)
    assert isinstance(effect, MetroEffect)
    effect.start_time = timeit.default_timer()
    effect.render()
    assert np.all(_sent(effect) >= 255)

    effect.start_time -= 5  # past the flash

    effect.render()
    np.testing.assert_array_equal(_sent(effect), np.full((PIXELS, 3), 0x20))


def test_pixels_shows_the_background_as_set() -> None:
    # Stopped: started, a thread of its own would draw it.
    effect = _stopped(PixelsEffect, PIXELS, GREY)
    assert isinstance(effect, PixelsEffect)

    effect.effect_loop()

    sent = _sent(effect)
    assert np.all(sent[0] >= 255)
    np.testing.assert_array_equal(sent[1:], np.full((PIXELS - 1, 3), 0x20))
