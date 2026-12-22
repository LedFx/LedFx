"""Bands, Bands Matrix and Equalizer: a bar's length shows how loud its band is,
and on a light with few LEDs how bright they are does."""

from collections.abc import Callable
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.effects.audio import AudioAnalysisSource
from ledfx.effects.bands import BandsAudioEffect
from ledfx.effects.bands_matrix import BandsMatrixAudioEffect
from ledfx.effects.equalizer import EQAudioEffect
from ledfx.effects.utils.few_leds import FEW_LEDS, Align, bars_on, covered
from tests.test_utilities.fake_ledfx import fake_ledfx

BarEffect = BandsAudioEffect | BandsMatrixAudioEffect | EQAudioEffect
Melbank = NDArray[np.float64]

EFFECTS = [BandsAudioEffect, BandsMatrixAudioEffect, EQAudioEffect]
ALIGNS: list[Align] = ["left", "right", "invert", "center"]
BARS = 6
MELBANK_BANDS = 24


def _all_at(level: float) -> Melbank:
    return np.full(MELBANK_BANDS, level, dtype=np.float64)


def _started(
    effect_type: type[BarEffect], pixels: int, **settings: object
) -> tuple[BarEffect, Callable[[Melbank], None]]:
    """A white effect on so many LEDs, and what lets it hear a melbank."""
    config = effect_type.config_model().model_validate(
        {"gradient": "#ffffff", **settings}
    )
    effect = effect_type(fake_ledfx(), config)
    effect.pixels = np.zeros((pixels, 3))
    effect.on_activate(pixels)
    melbanks = SimpleNamespace(want=MagicMock(), melbanks_filtered=[])
    effect.audio = cast(AudioAnalysisSource, SimpleNamespace(melbanks=melbanks))
    effect.__dict__.update(
        _selected_melbank=0, _melbank_min_idx=0, _melbank_max_idx=MELBANK_BANDS
    )

    def hear(melbank: Melbank) -> None:
        melbanks.melbanks_filtered = [melbank.copy()]
        effect.melbank.cache_clear()  # as for each new block of sound
        effect.audio_data_updated(None)

    return effect, hear


def _picture(effect: BarEffect, pixels: int) -> NDArray[np.float64]:
    """What effect draws now: how bright each LED is, from 0 to 1."""
    effect.render()
    picture = effect.pixels
    assert picture is not None and picture.shape == (pixels, 3)
    return picture[:, 0] / 255


def _drawer(
    effect_type: type[BarEffect], pixels: int, **settings: object
) -> Callable[[Melbank], NDArray[np.float64]]:
    """What the effect draws for a melbank."""
    effect, hear = _started(effect_type, pixels, **settings)

    def draw(melbank: Melbank) -> NDArray[np.float64]:
        hear(melbank)
        return _picture(effect, pixels)

    return draw


@pytest.mark.parametrize("pixels", [1, 3, 11])
@pytest.mark.parametrize("effect_type", EFFECTS)
def test_a_small_light_gets_brighter_with_the_sound(
    effect_type: type[BarEffect], pixels: int
) -> None:
    draw = _drawer(effect_type, pixels)

    lit = [draw(_all_at(level)).sum() for level in (0, 0.1, 0.3, 0.6, 1)]

    np.testing.assert_allclose(lit, np.array([0, 0.1, 0.3, 0.6, 1]) * pixels)


@pytest.mark.parametrize("align", ALIGNS)
@pytest.mark.parametrize("effect_type", [BandsAudioEffect, EQAudioEffect])
def test_one_led_is_as_bright_as_the_sound_is_loud(
    effect_type: type[BarEffect], align: Align
) -> None:
    draw = _drawer(effect_type, 1, align=align)

    assert draw(_all_at(0.4)) == pytest.approx([0.4])


@pytest.mark.parametrize("pixels", [1, 2, 3, 11])
@pytest.mark.parametrize("effect_type", EFFECTS)
def test_a_small_light_shows_every_tone(
    effect_type: type[BarEffect], pixels: int
) -> None:
    draw = _drawer(effect_type, pixels)

    for tone in range(MELBANK_BANDS):
        melbank = _all_at(0)
        melbank[tone] = 0.8
        assert draw(melbank).max() >= 0.8, f"dark for tone {tone}"


def test_an_equalizer_with_three_leds_a_bar_shows_the_average() -> None:
    draw = _drawer(EQAudioEffect, 3, gradient_repeat=1)
    melbank = _all_at(0)
    melbank[0] = 0.6  # one of the three points that it hears

    assert draw(melbank) == pytest.approx([0.6, 0, 0])


@pytest.mark.parametrize(
    ("effect_type", "count"),
    [
        (BandsAudioEffect, "band_count"),
        (BandsMatrixAudioEffect, "band_count"),
        (EQAudioEffect, "gradient_repeat"),
    ],
)
def test_fewer_bars_can_come_before_the_next_sound(
    effect_type: type[BarEffect], count: str
) -> None:
    effect, hear = _started(effect_type, 11, **{count: 6})
    hear(_all_at(1))

    effect.update_config({count: 1})

    np.testing.assert_allclose(_picture(effect, 11), 1)


@pytest.mark.parametrize("effect_type", EFFECTS)
def test_each_of_three_lamps_hears_its_whole_third_of_the_sound(
    effect_type: type[BarEffect],
) -> None:
    draw = _drawer(effect_type, 3)
    melbank = _all_at(0)
    melbank[[5, 9, 18]] = 0.2, 0.5, 0.8  # none of them is an end or the middle

    assert draw(melbank) == pytest.approx([0.2, 0.5, 0.8])


@pytest.mark.parametrize(
    ("align", "leds"),
    [
        ("left", [1, 1, 0.5, 0, 0]),
        ("right", [0, 0, 0.5, 1, 1]),
        ("invert", [1, 0.25, 0, 0.25, 1]),
        ("center", [0, 0.75, 1, 0.75, 0]),
    ],
)
def test_the_ends_of_a_bar_are_as_bright_as_it_covers_them(
    align: Align, leds: list[float]
) -> None:
    bar = bars_on(5, 1)

    np.testing.assert_allclose(covered(np.array([0.5]), bar, align), leds)


@pytest.mark.parametrize("extra", [0, 1, 100])
@pytest.mark.parametrize("effect_type", EFFECTS)
def test_a_big_light_shows_bars_with_sharp_ends(
    effect_type: type[BarEffect], extra: int
) -> None:
    pixels = BARS * FEW_LEDS + extra
    draw = _drawer(effect_type, pixels)

    picture = draw(_all_at(0.7))

    bars = np.array_split(picture, BARS)
    if effect_type is BandsMatrixAudioEffect:  # every other bar is turned round
        bars = [bar[::-1] if i % 2 else bar for i, bar in enumerate(bars)]
    for bar in bars:
        lit = int(0.7 * len(bar))
        assert bar.tolist() == [1.0] * lit + [0.0] * (len(bar) - lit)


@pytest.mark.parametrize(
    ("align", "leds"),
    [
        ("left", [1, 1, 1, 0, 0, 0, 0, 0]),
        ("right", [0, 0, 0, 0, 0, 1, 1, 1]),
        ("invert", [1, 0, 0, 0, 0, 0, 1, 1]),
        ("center", [0, 0, 1, 1, 1, 0, 0, 0]),
    ],
)
@pytest.mark.parametrize("effect_type", [BandsAudioEffect, EQAudioEffect])
def test_a_big_light_shows_each_alignment_in_whole_leds(
    effect_type: type[BarEffect], align: Align, leds: list[int]
) -> None:
    draw = _drawer(effect_type, BARS * FEW_LEDS, align=align)

    assert draw(_all_at(0.45)).tolist() == leds * BARS
