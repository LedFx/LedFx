"""Melbank and Melbanks hold typed, frozen config models."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from pydantic import ValidationError

from ledfx.configuration.models import AudioConfig, MelbanksConfig
from ledfx.effects.melbank import (
    FFT_SIZE,
    MIC_RATE,
    Melbank,
    MelbankProcessorConfig,
    Melbanks,
)
from tests.test_utilities.fake_ledfx import fake_ledfx


@pytest.mark.parametrize(
    ("coeffs_type", "samples"), [("slaney", 40), ("fixed", 8), ("fixed_simple", 3)]
)
def test_melbank_coeffs_type_sets_samples(coeffs_type: str, samples: int):
    """Coefficient types with a fixed band count replace the config with the
    band count they produce."""
    melbank = Melbank(
        None,
        {"samples": 24, "peak_isolation": 0.4, "coeffs_type": coeffs_type},
    )

    assert isinstance(melbank._config, MelbankProcessorConfig)
    assert melbank._config.samples == samples
    assert len(melbank.melbank_frequencies) == samples
    with pytest.raises(ValidationError, match="frozen"):
        melbank._config.samples = 1  # pyrefly: ignore[read-only]


def _melbanks(melbanks: dict[str, object] | None = None):
    ledfx = fake_ledfx({"melbanks": melbanks or {}})
    audio = SimpleNamespace(_config=AudioConfig(min_volume=0.3))
    return ledfx, Melbanks(ledfx, audio, ledfx.config.melbanks.model_dump())


def test_melbanks_apply_global_settings_as_typed_config():
    ledfx, melbanks = _melbanks({"samples": 30, "coeffs_type": "mel"})

    assert isinstance(melbanks.melbanks_config, MelbanksConfig)
    assert ledfx.config.melbanks is melbanks.melbanks_config
    assert melbanks.mel_len == 30
    assert melbanks.minimum_volume == 0.3
    for proc in melbanks.melbank_processors:
        assert (proc._config.samples, proc._config.coeffs_type) == (30, "mel")
    # Global settings are applied per melbank but never persisted per melbank.
    assert [e.config.model_dump() for e in ledfx.config.melbank_collection] == [
        {"name": f"Melbank {i}", "min_frequency": 20, "max_frequency": f}
        for i, f in enumerate([350, 2000, 15000])
    ]


def test_shared_melbanks_config_cannot_be_written_in_place():
    """config.melbanks is the live object's model: writing into it would change
    the melbanks without rebuilding them, so it must raise. Updates go through
    update_config and reach both."""
    ledfx, melbanks = _melbanks()

    with pytest.raises(ValidationError, match="frozen"):
        ledfx.config.melbanks.samples = 10
    with pytest.raises(ValidationError, match="frozen"):
        ledfx.config.melbank_collection[0].config.max_frequency = 100
    with pytest.raises(TypeError):
        ledfx.config.melbanks.max_frequencies[0] = 100
    assert melbanks.mel_len == 24
    # Still a JSON array everywhere it leaves the model.
    assert ledfx.config.melbanks.model_dump(mode="json")["max_frequencies"] == [
        350,
        2000,
        15000,
    ]
    schema = MelbanksConfig.model_json_schema()["properties"]["max_frequencies"]
    assert schema["type"] == "array"

    melbanks.update_config({**ledfx.config.melbanks.model_dump(), "samples": 10})

    assert ledfx.config.melbanks is melbanks.melbanks_config
    assert (melbanks.melbanks_config.samples, melbanks.mel_len) == (10, 10)
    assert all(p._config.samples == 10 for p in melbanks.melbank_processors)


@pytest.mark.parametrize("coeffs_type", ["mel", "htk"])
@pytest.mark.parametrize(
    ("min_frequency", "max_frequency"), [(20, 350), (20, 2000), (20, 15000)]
)
def test_melbank_frequencies_label_the_filters(
    coeffs_type: str, min_frequency: int, max_frequency: int
):
    """Each band's label is the centre of the filter built for it: within one
    FFT bin of the bin where the filter peaks."""
    melbank = Melbank(
        None,
        {
            "samples": 24,
            "peak_isolation": 0.4,
            "coeffs_type": coeffs_type,
            "min_frequency": min_frequency,
            "max_frequency": max_frequency,
        },
    )
    coeffs = melbank.filterbank.get_coeffs()
    peaks = coeffs.argmax(axis=1) * MIC_RATE / FFT_SIZE

    assert len(melbank.melbank_frequencies) == coeffs.shape[0] == 24
    np.testing.assert_array_less(
        np.abs(peaks - melbank.melbank_frequencies), MIC_RATE / FFT_SIZE
    )


def test_melbanks_follow_a_min_volume_change():
    """The melbanks are zeroed below the source's min_volume as it is now. A
    change to the audio config replaces the source's config but keeps the
    melbanks, which used to keep the old threshold until a restart."""
    _, melbanks = _melbanks()  # min_volume 0.3
    audio = melbanks._audio
    audio._frequency_domain = None
    audio._audio_stream_active = False
    audio.volume = lambda filtered=True: 0.2
    melbanks.melbank_processors = [MagicMock() for _ in melbanks.melbank_processors]
    for index in range(len(melbanks.melbank_processors)):
        melbanks.want(index)

    melbanks()
    assert not any(p.called for p in melbanks.melbank_processors)

    # As AudioInputSource.update_config does when min_volume is lowered.
    audio._config = AudioConfig(min_volume=0.1)
    melbanks()

    assert melbanks.minimum_volume == 0.1
    assert all(p.called for p in melbanks.melbank_processors)
