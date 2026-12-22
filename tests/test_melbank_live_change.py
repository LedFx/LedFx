"""Melbank settings changed while audio runs act as they do after a restart,
from the next block on, in everything that reads the melbanks."""

import copy
from collections.abc import Iterator
from unittest.mock import MagicMock

import aubio
import numpy as np
import pytest

from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import MelbanksConfig, replace_model
from ledfx.configuration.plugin import PluginConfig
from ledfx.effects.audio import (
    AudioAnalysisSource,
    AudioInputSource,
    AudioReactiveEffect,
    pre_emphasis_filter,
)
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from tests.test_utilities.audio_core import keep_config
from tests.test_utilities.virtuals_core import running_core

BIRD = VirtualIdStr("dj bird")  # all of the strip (seed_standard)
HOP = MIC_RATE // 60


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    monkeypatch.setattr(AudioInputSource, "update_config", keep_config)
    # The stream counts as open, so a source opens no device.
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", True)
    monkeypatch.setattr(
        AudioInputSource,
        "_volume_filter",
        copy.deepcopy(AudioInputSource._volume_filter),
    )
    yield from running_core(monkeypatch)


def playing_source(core: MagicMock) -> AudioAnalysisSource:
    """A source with the core's melbank settings, as on an open stream."""
    source = AudioAnalysisSource(core, {}, core.audio_service)
    # What _activate_inner sets up for a stream.
    source.delay_queue = None
    source.pre_emphasis = pre_emphasis_filter(core.config.melbanks.coeffs_type)
    source._phase_vocoder = aubio.pvoc(FFT_SIZE, HOP)
    source._frequency_domain_null = aubio.cvec(FFT_SIZE)
    return source


def listening_effect(
    core: MagicMock, source: AudioAnalysisSource
) -> AudioReactiveEffect:
    """An effect that stretches the melbank over its pixels."""
    core.virtuals.set_effect(BIRD, "equalizer", PluginConfig.model_validate({}))
    effect = core.virtuals.get_or_raise(BIRD).active_effect
    assert isinstance(effect, AudioReactiveEffect)
    effect.audio = source
    source.subscribe(effect._audio_data_updated)
    return effect


def play_a_block(source: AudioAnalysisSource) -> None:
    rng = np.random.default_rng(0)
    block = (0.1 * rng.standard_normal(HOP)).astype(np.float32)
    source._audio_sample_callback(block, HOP, None, None)


def bands_read(
    source: AudioAnalysisSource, effect: AudioReactiveEffect
) -> tuple[object, ...]:
    """The bands that the powers, the volume beat and the effect read."""
    return (
        source.freq_mel_slices,
        source.beat_max_mel_index,
        effect._melbank_min_idx,
        effect._melbank_max_idx,
    )


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ({"samples": 24}, {"samples": 64}),
        ({"samples": 64}, {"samples": 24}),
        ({"coeffs_type": "matt_mel"}, {"coeffs_type": "mel"}),
    ],
)
def test_a_change_acts_as_a_restart_does(
    core: MagicMock, before: dict[str, object], after: dict[str, object]
) -> None:
    core.config.melbanks = MelbanksConfig.model_validate(before)
    source = playing_source(core)
    effect = listening_effect(core, source)
    play_a_block(source)

    source.change_melbanks(MelbanksConfig.model_validate(after))
    play_a_block(source)
    bands_after_the_change = bands_read(source, effect)

    restarted = playing_source(core)
    core.virtuals.get_or_raise(BIRD).clear_effect()
    effect = listening_effect(core, restarted)
    play_a_block(restarted)
    assert bands_after_the_change == bands_read(restarted, effect)


def test_the_banks_stay_whole_until_the_next_block(core: MagicMock) -> None:
    """The audio thread may be in the middle of a block."""
    source = playing_source(core)
    in_use = source.melbanks

    source.change_melbanks(MelbanksConfig.model_validate({"samples": 64}))
    assert source.melbanks is in_use
    assert [len(bank) for bank in in_use.melbanks] == [24, 24, 24]

    play_a_block(source)
    assert [len(bank) for bank in source.melbanks.melbanks] == [64, 64, 64]


def test_a_new_type_brings_its_pre_emphasis(core: MagicMock) -> None:
    source = playing_source(core)
    source.change_melbanks(MelbanksConfig.model_validate({"coeffs_type": "mel"}))
    play_a_block(source)

    impulse = np.zeros(HOP, np.float32)
    impulse[0] = 1.0
    assert source.pre_emphasis is not None
    source.pre_emphasis.reset()
    np.testing.assert_array_equal(
        source.pre_emphasis(impulse).copy(), pre_emphasis_filter("mel")(impulse)
    )


def test_a_new_frequency_range_counts_from_the_next_block(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The loop changes the range while the audio thread is in the middle of
    a block. Before, the effect then went on with the old range's melbank and
    the new range's length, and the block could fail."""
    source = playing_source(core)
    effect = listening_effect(core, source)
    virtual = core.virtuals.get_or_raise(BIRD)
    play_a_block(source)
    old_bands = bands_read(source, effect)
    during_the_block: list[tuple[object, ...]] = []

    def change_the_range(data: AudioAnalysisSource) -> None:
        virtual.replace_config(
            replace_model(virtual.config, frequency_min=100, frequency_max=900)
        )
        during_the_block.append(bands_read(source, effect))

    monkeypatch.setattr(effect, "audio_data_updated", change_the_range)
    play_a_block(source)
    monkeypatch.undo()
    play_a_block(source)

    assert during_the_block == [old_bands]
    assert bands_read(source, effect) != old_bands


def test_a_range_that_changes_while_the_bands_are_cleared_counts(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next block clears them once more."""
    source = playing_source(core)
    effect = listening_effect(core, source)
    clears: list[str] = []

    def clear_as_the_range_changes() -> None:
        clears.append("clear")
        if len(clears) == 1:
            effect.frequency_range_changed()

    monkeypatch.setattr(effect, "clear_melbank_freq_props", clear_as_the_range_changes)
    for _block in range(3):
        play_a_block(source)

    assert len(clears) == 2


@pytest.mark.parametrize("filtered", [False, True])
@pytest.mark.parametrize("stretched_to", [0, 24], ids=["no size", "as many as bands"])
def test_the_melbank_an_effect_gets_is_its_own(
    core: MagicMock, filtered: bool, stretched_to: int
) -> None:
    """A size that needs no stretching gave the source's own buffer: what one
    effect wrote to it, all effects read, and the next block wrote over what an
    effect had kept to compare with."""
    source = playing_source(core)
    effect = listening_effect(core, source)
    play_a_block(source)
    assert effect._input_mel_length == 24
    banks = source.melbanks.melbanks_filtered if filtered else source.melbanks.melbanks
    shared = banks[effect._selected_melbank]
    heard = shared.copy()

    got = effect.melbank(filtered=filtered, size=stretched_to)
    got[:] = -1.0
    np.testing.assert_array_equal(shared, heard)

    shared[:] = 7.0  # as the next block does
    assert (got == -1.0).all()
