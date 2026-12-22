"""An audio effect reads the melbank bands of its virtual's frequency range,
and the nearest band when the range holds none."""

import copy
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.models import replace_model
from ledfx.effects.audio import AudioInputSource
from tests.test_melbank_live_change import (
    BIRD,
    listening_effect,
    play_a_block,
    playing_source,
)
from tests.test_utilities.audio_core import keep_config
from tests.test_utilities.virtuals_core import running_core


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """A running core whose audio source opens no device."""
    monkeypatch.setattr(AudioInputSource, "update_config", keep_config)
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", True)
    monkeypatch.setattr(
        AudioInputSource,
        "_volume_filter",
        copy.deepcopy(AudioInputSource._volume_filter),
    )
    yield from running_core(monkeypatch)


def bands_for(core: MagicMock, low: int, high: int) -> list[int]:
    """The centre frequencies, rounded, of the bands an effect on a virtual
    with the range low to high Hz reads, at the default melbanks."""
    source = playing_source(core)
    effect = listening_effect(core, source)
    virtual = core.virtuals.get_or_raise(BIRD)
    virtual.replace_config(
        replace_model(virtual.config, frequency_min=low, frequency_max=high)
    )
    play_a_block(source)  # the new range counts from the next block
    frequencies = source.melbanks.melbank_processors[
        effect._selected_melbank
    ].melbank_frequencies
    assert len(effect.melbank()) == effect._input_mel_length
    return [
        round(freq)
        for freq in frequencies[effect._melbank_min_idx : effect._melbank_max_idx]
    ]


@pytest.mark.parametrize(
    ("low", "high", "expected"),
    [
        (300, 350, [312, 330]),
        (12000, 15000, [12691]),
    ],
)
def test_a_range_reads_its_own_bands(
    core: MagicMock,
    low: int,
    high: int,
    expected: list[int],
) -> None:
    assert bands_for(core, low, high) == expected


@pytest.mark.parametrize(
    ("low", "high", "top_band"),
    [
        (340, 350, 330),  # above the 20-350 Hz melbank's top band
        (12700, 15000, 12691),  # above the highest melbank's top band
    ],
)
def test_a_range_above_the_top_band_reads_the_top_band(
    core: MagicMock,
    low: int,
    high: int,
    top_band: int,
) -> None:
    """Before, such a range read the whole melbank, bass included."""
    assert bands_for(core, low, high) == [top_band]
