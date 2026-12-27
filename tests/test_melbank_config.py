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


@pytest.mark.parametrize(
    ("coeffs_type", "scale", "offset", "base"),
    [
        ("scott_mel", 3340.0, 250.0, 9),
        ("matt_mel", 3700.0, 230.0, 12),
    ],
)
def test_log_mel_coeffs_match_reference_formula(
    coeffs_type: str, scale: float, offset: float, base: int
) -> None:
    """scott_mel and matt_mel compute the exact log-spaced band centers and
    triangle filterbank coefficients."""
    from math import log

    samples = 24
    min_freq, max_freq = 20, 3500
    melbank = Melbank(
        None,
        {
            "samples": samples,
            "peak_isolation": 0.4,
            "coeffs_type": coeffs_type,
            "min_frequency": min_freq,
            "max_frequency": max_freq,
        },
    )

    scaled = np.linspace(
        scale * log(1 + (min_freq / offset), base),
        scale * log(1 + (max_freq / offset), base),
        samples + 2,
    )
    expected_edges = np.array(
        [offset * (base ** (val / scale)) - offset for val in scaled]
    ).astype(np.float32)

    np.testing.assert_array_equal(
        melbank.melbank_frequencies, expected_edges[1:-1].astype(int)
    )
    coeffs = melbank.filterbank.get_coeffs()
    assert coeffs.shape == (samples, FFT_SIZE // 2 + 1)
    assert np.all(np.max(coeffs, axis=-1) > 0)


def test_compute_melmat_and_from_range_share_triangular_weights() -> None:
    """compute_melmat and compute_melmat_from_range build identical triangular
    filter shapes when given symmetric band edges."""
    from ledfx.effects import mel

    lower = np.array([100.0, 500.0, 2000.0])
    upper = np.array([500.0, 1500.0, 6000.0])
    melmat_range, centers_range, freqs_range = mel.compute_melmat_from_range(
        lower_edges_hz=lower,
        upper_edges_hz=upper,
        num_fft_bands=513,
        sample_rate=16000,
    )
    np.testing.assert_array_equal(centers_range, np.array([300.0, 1000.0, 4000.0]))
    assert melmat_range.shape == (3, 513)
    for row, (lo, center, hi) in enumerate(zip(lower, centers_range, upper)):
        in_band = (freqs_range >= lo) & (freqs_range <= hi)
        assert np.all(melmat_range[row, ~in_band] == 0.0)
        assert np.isclose(np.max(melmat_range[row]), 1.0, atol=0.05)
        peak_freq = freqs_range[int(np.argmax(melmat_range[row]))]
        assert abs(peak_freq - center) <= freqs_range[1]

    melmat, centers, freqs = mel.compute_melmat(
        num_mel_bands=12,
        freq_min=64,
        freq_max=8000,
        num_fft_bands=513,
        sample_rate=16000,
    )
    assert melmat.shape == (12, 513)
    assert len(centers) == 12
    assert len(freqs) == 513
    assert np.all(melmat >= 0.0)
    assert np.all(melmat <= 1.0 + 1e-12)
