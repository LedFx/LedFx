"""The pyinfft pitch method (aubio-ledfx 0.5.0+) and how LedFx falls back."""

import logging
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import ClassVar, cast

import aubio
import numpy as np
import pytest
from pydantic import ValidationError

from ledfx.api.utils import PERMITTED_KEYS
from ledfx.configuration.models import AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import (
    MIN_MIDI,
    AudioAnalysisSource,
    create_pitch,
    pyinfft_supported,
)
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from ledfx.effects.pitchSpectrum import PitchSpectrumAudioEffect
from tests.test_utilities.fake_ledfx import fake_ledfx

HOP = MIC_RATE // 60
FFT_PARAMS = (FFT_SIZE, HOP, MIC_RATE)

# Read before any test replaces aubio.pitch, then cached again per test.
HAS_PYINFFT = pyinfft_supported()
needs_pyinfft = pytest.mark.skipif(
    not HAS_PYINFFT,
    reason="the installed aubio-ledfx has no pyinfft (needs 0.5.0+)",
)


class _FakePitch:
    """Records how it was built and set up."""

    known: ClassVar[tuple[str, ...]] = (
        "yinfft",
        "yin",
        "yinfast",
        "schmitt",
        "specacf",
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


class _NewPitch(_FakePitch):
    known: ClassVar[tuple[str, ...]] = (*_FakePitch.known, "pyinfft")


class _ValueErrorPitch(_FakePitch):
    def __init__(self, method: str, *params: int) -> None:
        if method == "pyinfft":
            raise ValueError("unknown pitch method")
        super().__init__(method, *params)


@pytest.fixture(autouse=True)
def _fresh_detection(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Each test probes aubio again and may warn again."""
    monkeypatch.setattr(audio_module, "_pyinfft_fallback_warned", False)
    pyinfft_supported.cache_clear()
    yield
    pyinfft_supported.cache_clear()


def _use(monkeypatch: pytest.MonkeyPatch, pitch_class: type[_FakePitch]) -> None:
    monkeypatch.setattr(audio_module.aubio, "pitch", pitch_class)


# ---- config -----------------------------------------------------------------


def test_pyinfft_is_a_pitch_method() -> None:
    config = AudioConfig.model_validate({"pitch_method": "pyinfft"})
    assert config.pitch_method == "pyinfft"


def test_defaults_are_unchanged() -> None:
    config = AudioConfig()
    assert config.pitch_method == "yinfft"
    assert config.pitch_tolerance == 0.8


@pytest.mark.parametrize("value", ["pyin", "mcomb", "fcomb", ""])
def test_other_pitch_methods_are_rejected(value: str) -> None:
    with pytest.raises(ValidationError):
        AudioConfig.model_validate({"pitch_method": value})


def test_the_settings_describe_pyinfft() -> None:
    fields = AudioConfig.model_fields
    method = fields["pitch_method"].description or ""
    assert "pyinfft is the steadier, smoothed choice for music" in method
    assert "uses yinfft" in method
    tolerance = fields["pitch_tolerance"].description or ""
    assert "no effect with pyinfft" in tolerance


def test_both_settings_stay_settable_through_the_api() -> None:
    assert "pitch_method" in PERMITTED_KEYS["audio"]
    assert "pitch_tolerance" in PERMITTED_KEYS["audio"]


# ---- detection and fallback with an older and a newer aubio -----------------


@pytest.mark.parametrize("pitch_class", [_FakePitch, _ValueErrorPitch])
def test_older_aubio_has_no_pyinfft(
    monkeypatch: pytest.MonkeyPatch, pitch_class: type[_FakePitch]
) -> None:
    _use(monkeypatch, pitch_class)
    assert not pyinfft_supported()


def test_newer_aubio_has_pyinfft(monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, _NewPitch)
    assert pyinfft_supported()


def test_aubio_is_probed_once(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[str] = []

    class _Counting(_FakePitch):
        def __init__(self, method: str, *params: int) -> None:
            built.append(method)
            super().__init__(method, *params)

    _use(monkeypatch, _Counting)
    for _ in range(3):
        create_pitch("pyinfft", 0.8, *FFT_PARAMS)

    assert built.count("pyinfft") == 1


def test_older_aubio_runs_yinfft_for_pyinfft(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _use(monkeypatch, _FakePitch)

    with caplog.at_level(logging.WARNING, logger="ledfx.effects.audio"):
        first = create_pitch("pyinfft", 0.8, *FFT_PARAMS)
        create_pitch("pyinfft", 0.8, *FFT_PARAMS)

    assert isinstance(first, _FakePitch)
    assert first.method == "yinfft"
    assert first.params == FFT_PARAMS
    assert first.unit == "midi"
    assert first.tolerance == 0.8
    # Once per process, not on every audio restart.
    assert caplog.text.count("'pyinfft' needs aubio-ledfx 0.5.0") == 1


@pytest.mark.parametrize("pitch_class", [_FakePitch, _NewPitch])
def test_other_methods_are_built_as_before(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    pitch_class: type[_FakePitch],
) -> None:
    _use(monkeypatch, pitch_class)

    with caplog.at_level(logging.WARNING, logger="ledfx.effects.audio"):
        pitch = create_pitch("yinfft", 0.6, *FFT_PARAMS)

    assert isinstance(pitch, pitch_class)
    assert (pitch.method, pitch.params) == ("yinfft", FFT_PARAMS)
    assert (pitch.unit, pitch.tolerance) == ("midi", 0.6)
    assert caplog.text == ""


def test_newer_aubio_runs_pyinfft(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _use(monkeypatch, _NewPitch)

    with caplog.at_level(logging.WARNING, logger="ledfx.effects.audio"):
        pitch = create_pitch("pyinfft", 0.8, *FFT_PARAMS)

    assert isinstance(pitch, _NewPitch)
    assert (pitch.method, pitch.unit) == ("pyinfft", "midi")
    assert caplog.text == ""


@pytest.mark.parametrize(
    ("pitch_class", "method"), [(_FakePitch, "yinfft"), (_NewPitch, "pyinfft")]
)
def test_analysis_builds_its_pitch_detector_with_create_pitch(
    monkeypatch: pytest.MonkeyPatch, pitch_class: type[_FakePitch], method: str
) -> None:
    _use(monkeypatch, pitch_class)
    source = AudioAnalysisSource.__new__(AudioAnalysisSource)
    source._ledfx = fake_ledfx({})
    source._config = AudioConfig.model_validate(
        {"pitch_method": "pyinfft", "pitch_tolerance": 0.5}
    )

    source.initialise_analysis()

    pitch = source._pitch
    assert isinstance(pitch, pitch_class)
    assert (pitch.method, pitch.unit, pitch.tolerance) == (method, "midi", 0.5)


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


def _tone(frequency: float, seconds: float) -> np.ndarray:
    t = np.arange(int(seconds * MIC_RATE)) / MIC_RATE
    return (0.5 * np.sin(2 * np.pi * frequency * t)).astype(aubio.float_type)


def _run(pitch: Callable[[np.ndarray], np.ndarray], signal: np.ndarray) -> list[float]:
    return [
        float(pitch(signal[i : i + HOP])[0])
        for i in range(0, len(signal) - HOP + 1, HOP)
    ]


@needs_pyinfft
def test_real_pyinfft_tracks_a_tone_and_reports_silence_as_0() -> None:
    pitch = create_pitch("pyinfft", 0.8, *FFT_PARAMS)
    # pyinfft has no tolerance to set.
    assert pitch.get_tolerance() == pytest.approx(1.0)

    tone = _run(pitch, _tone(440.0, 1.0))
    silence = _run(pitch, np.zeros(MIC_RATE // 2, dtype=aubio.float_type))

    # A4 is MIDI 69, within a few frames.
    assert tone[10:] == pytest.approx([69.0] * len(tone[10:]), abs=0.2)
    assert silence[-10:] == [0.0] * 10
    # Its confidence is the probability that the frame is voiced.
    assert pitch.get_confidence() == pytest.approx(0.0, abs=0.05)


@needs_pyinfft
def test_real_pyinfft_through_pitch_spectrum_holds_the_note() -> None:
    pitch = create_pitch("pyinfft", 0.8, *FFT_PARAMS)
    signal = np.concatenate(
        [
            _tone(440.0, 1.0),
            np.zeros(MIC_RATE // 2, dtype=aubio.float_type),
            _tone(440.0, 0.5),
        ]
    )
    notes = _run(pitch, signal)
    effect = _pitch_spectrum(responsiveness=0.15)

    averages = _feed(effect, notes)

    assert 0.0 in notes  # the silence is reported as no pitch
    settled = averages[30:]
    assert min(settled) >= MIN_MIDI
    assert settled == pytest.approx([69.0] * len(settled), abs=0.5)


def test_real_aubio_is_detected_without_error() -> None:
    # Whatever the installed aubio-ledfx, the probe answers without raising,
    # and agrees with building the detector directly.
    try:
        # pyrefly: ignore[missing-attribute]
        aubio.pitch("pyinfft", *FFT_PARAMS)
    except (ValueError, RuntimeError):
        expected = False
    else:
        expected = True
    assert pyinfft_supported() is expected is HAS_PYINFFT
