"""The pyinfft pitch method."""

import logging
from types import SimpleNamespace
from typing import ClassVar, cast

import numpy as np
import pytest
from pydantic import ValidationError

from ledfx.configuration.models import AudioConfig
from ledfx.configuration.permitted_keys import PERMITTED_KEYS
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import (
    AudioAnalysisSource,
    create_pitch,
)
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from ledfx.effects.pitch_spectrum import PitchSpectrumAudioEffect
from tests.test_utilities.fake_ledfx import fake_ledfx

HOP = MIC_RATE // 60
FFT_PARAMS = (FFT_SIZE, HOP, MIC_RATE)


class _FakePitch:
    """Records how it was built and set up."""

    known: ClassVar[tuple[str, ...]] = (
        "yinfft",
        "yin",
        "yinfast",
        "schmitt",
        "specacf",
        "pyinfft",
    )

    def __init__(self, method: str, *params: int) -> None:
        if method not in self.known:
            # What aubio raises for a method it does not know.
            raise RuntimeError(
                f"AUBIO ERROR: pitch: unknown pitch detection method '{method}'"
            )
        self.method = method
        self.params = params
        self.unit: str | None = None
        self.tolerance: float | None = None

    def set_unit(self, unit: str) -> None:
        self.unit = unit

    def set_tolerance(self, tolerance: float) -> None:
        self.tolerance = tolerance


def _use(monkeypatch: pytest.MonkeyPatch, pitch_class: type[_FakePitch]) -> None:
    monkeypatch.setattr(audio_module.aubio, "pitch", pitch_class)


# ---- config -----------------------------------------------------------------


def test_pyinfft_is_a_pitch_method() -> None:
    config = AudioConfig.model_validate({"pitch_method": "pyinfft"})
    assert config.pitch_method == "pyinfft"


def test_pyinfft_is_the_default() -> None:
    config = AudioConfig()
    assert config.pitch_method == "pyinfft"
    assert config.pitch_tolerance == 0.8


def test_a_chosen_yinfft_is_kept() -> None:
    config = AudioConfig.model_validate({"pitch_method": "yinfft"})
    assert config.pitch_method == "yinfft"


@pytest.mark.parametrize("value", ["pyin", "mcomb", "fcomb", ""])
def test_other_pitch_methods_are_rejected(value: str) -> None:
    with pytest.raises(ValidationError):
        AudioConfig.model_validate({"pitch_method": value})


def test_the_settings_describe_pyinfft() -> None:
    fields = AudioConfig.model_fields
    method = fields["pitch_method"].description or ""
    assert "pyinfft is the steadier, smoothed choice for music" in method
    assert "aubio-ledfx" not in method
    tolerance = fields["pitch_tolerance"].description or ""
    assert "no effect with pyinfft" in tolerance


def test_both_settings_stay_settable_through_the_api() -> None:
    assert "pitch_method" in PERMITTED_KEYS["audio"]
    assert "pitch_tolerance" in PERMITTED_KEYS["audio"]


# ---- create_pitch -------------------------------------------------------------


@pytest.mark.parametrize("method", ["yinfft", "pyinfft"])
def test_methods_are_built_as_asked(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    method: str,
) -> None:
    _use(monkeypatch, _FakePitch)

    with caplog.at_level(logging.WARNING, logger="ledfx.effects.audio"):
        pitch = create_pitch(method, 0.6, *FFT_PARAMS)

    assert isinstance(pitch, _FakePitch)
    assert (pitch.method, pitch.params) == (method, FFT_PARAMS)
    assert (pitch.unit, pitch.tolerance) == ("midi", 0.6)
    assert caplog.text == ""


def test_analysis_builds_its_pitch_detector_with_create_pitch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use(monkeypatch, _FakePitch)
    source = AudioAnalysisSource.__new__(AudioAnalysisSource)
    source._ledfx = fake_ledfx({})
    source._config = AudioConfig.model_validate(
        {"pitch_method": "pyinfft", "pitch_tolerance": 0.5}
    )

    source.initialise_analysis()

    pitch = source._pitch
    assert isinstance(pitch, _FakePitch)
    assert (pitch.method, pitch.unit, pitch.tolerance) == ("pyinfft", "midi", 0.5)


# ---- Pitch Spectrum holds its note through frames with no pitch -------------


def _no_melbank(filtered: bool, size: int) -> np.ndarray:
    return np.zeros(size)


def _pitch_spectrum(responsiveness: float) -> SimpleNamespace:
    """The state audio_data_updated reads and writes, without an effect."""
    return SimpleNamespace(
        avg_midi=None,
        filtered_melbank=None,
        pixel_count=8,
        config=SimpleNamespace(responsiveness=responsiveness),
        melbank=_no_melbank,
    )


def _feed(effect: SimpleNamespace, midi_values: list[float]) -> list[float]:
    averages = []
    for value in midi_values:
        data = SimpleNamespace(pitch=lambda value=value: value)
        PitchSpectrumAudioEffect.audio_data_updated(
            cast(PitchSpectrumAudioEffect, effect), data
        )
        averages.append(effect.avg_midi)
    return averages


def test_pitch_spectrum_holds_its_note_through_unvoiced_frames() -> None:
    effect = _pitch_spectrum(responsiveness=0.5)

    averages = _feed(effect, [60, 0, 0, 0, 72, 0, 72])

    # The zeros leave the average where it was, and the next note moves it
    # from there, not from 0.
    assert averages == [60, 60, 60, 60, 66, 66, 69]


def test_pitch_spectrum_waits_for_the_first_note() -> None:
    effect = _pitch_spectrum(responsiveness=0.5)

    averages = _feed(effect, [0, 0, 64, 0])

    assert averages[:2] == [0, 0]
    assert averages[2:] == [64, 64]


# ---- the real aubio ---------------------------------------------------------


def test_real_analysis_builds_pyinfft() -> None:
    """With the real aubio, pitch_method pyinfft is built as pyinfft, not a
    fallback."""
    source = AudioAnalysisSource.__new__(AudioAnalysisSource)
    source._ledfx = fake_ledfx({})
    source._config = AudioConfig.model_validate({"pitch_method": "pyinfft"})

    source.initialise_analysis()

    assert source._pitch.method == "pyinfft"
