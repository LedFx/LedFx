"""The made-up song that a draft can hear while no music plays."""

import numpy as np
import pytest

from ledfx.effect_builder.made_up_sound import made_up_sound
from ledfx.effect_builder.sources import SOURCES, SourceKind, SourceName

FRAME_S = 1 / 60
BAR = [1000 + index * FRAME_S for index in range(121)]  # two seconds


def _hits(source: SourceName) -> list[float]:
    """The beats of the bar on which it comes, from 0."""
    counts = [made_up_sound(now).hits[source] for now in BAR]
    return [
        round(index * FRAME_S * 2, 1)
        for index in range(1, len(BAR))
        if counts[index] > counts[index - 1]
    ]


def test_it_has_every_source() -> None:
    sound = made_up_sound(5)
    hits = {name for name, source in SOURCES.items() if source.kind is SourceKind.HIT}
    assert set(sound.hits) == hits
    assert set(sound.levels) == set(SOURCES) - hits


def test_it_is_a_beat_of_120_a_minute() -> None:
    assert _hits("kick") == [1.0, 2.0, 3.0, 4.0]
    assert _hits("snare") == [1.0, 3.0]
    assert _hits("hat") == [0.5, 1.5, 2.5, 3.5]
    assert len(_hits("onset")) == 8


def test_the_ramps_grow_over_a_beat_and_a_bar() -> None:
    levels = made_up_sound(1000.75).levels
    assert levels["beat"] == pytest.approx(0.5)
    assert levels["bar"] == pytest.approx(0.375)


@pytest.mark.parametrize("source", ["bass", "lows", "mids", "highs", "volume", "pitch"])
def test_every_level_moves_within_its_range(source: SourceName) -> None:
    levels = [made_up_sound(now).levels[source] for now in BAR]
    assert min(levels) >= 0
    assert max(levels) <= 1
    assert max(levels) - min(levels) > 0.2


def test_the_spectrum_moves_with_it() -> None:
    on_the_beat, later = made_up_sound(1000).spectrum, made_up_sound(1000.4).spectrum
    assert on_the_beat.dtype == np.float32
    lowest = slice(0, len(later) // 6)
    assert on_the_beat[lowest].mean() > 3 * later[lowest].mean()


def test_the_spectrum_stays_within_its_range() -> None:
    spectra = np.array([made_up_sound(now).spectrum for now in BAR])
    assert spectra.min() >= 0
    assert spectra.max() <= 1
