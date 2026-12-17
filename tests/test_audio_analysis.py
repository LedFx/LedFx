"""Onset, pitch and tempo detectors built by AudioAnalysisSource."""

import logging

import aubio
import numpy as np
import pytest

from ledfx.configuration.models import AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import (
    ONSET_THRESHOLDS,
    ONSET_WINDOW,
    AudioAnalysisSource,
    onset_window,
)
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from tests.test_utilities.fake_ledfx import fake_ledfx

HOP = MIC_RATE // 60


def _analysis(
    monkeypatch: pytest.MonkeyPatch,
    melbanks: dict[str, object] | None = None,
    **config: object,
):
    """An AudioAnalysisSource with only its analysis set up (no audio stream),
    and the arguments each aubio detector was built with."""
    built: dict[str, list[tuple[object, ...]]] = {}

    def record(name: str):
        factory = getattr(aubio, name)

        def build(*args: object):
            built.setdefault(name, []).append(args)
            return factory(*args)

        monkeypatch.setattr(audio_module.aubio, name, build)

    for name in ("onset", "pitch", "tempo"):
        record(name)
    source = AudioAnalysisSource.__new__(AudioAnalysisSource)
    source._ledfx = fake_ledfx({"melbanks": melbanks or {}})
    source._config = AudioConfig.model_validate(config)
    source.initialise_analysis()
    return source, built


def test_onset_uses_its_own_short_window(monkeypatch: pytest.MonkeyPatch) -> None:
    source, built = _analysis(monkeypatch)

    assert built["onset"] == [("hfc", ONSET_WINDOW, HOP, MIC_RATE)]
    # Pitch and tempo keep the long window.
    assert built["pitch"] == [("yinfft", FFT_SIZE, HOP, MIC_RATE)]
    assert built["tempo"] == [("default", FFT_SIZE, HOP, MIC_RATE)]
    assert source._onset.get_threshold() == pytest.approx(ONSET_THRESHOLDS["hfc"])


@pytest.mark.parametrize("method", ["phase", "wphase", "specdiff"])
def test_onset_methods_without_a_retuned_threshold_keep_aubios(
    monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    source, _ = _analysis(monkeypatch, onset_method=method)

    # pyrefly: ignore[missing-attribute]
    default = aubio.onset(method, ONSET_WINDOW, HOP, MIC_RATE).get_threshold()
    assert method not in ONSET_THRESHOLDS
    assert source._onset.get_threshold() == pytest.approx(default)


@pytest.mark.parametrize("method", sorted(ONSET_THRESHOLDS))
def test_onset_threshold_is_set_per_method(
    monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    source, _ = _analysis(monkeypatch, onset_method=method)

    assert source._onset.get_threshold() == pytest.approx(ONSET_THRESHOLDS[method])


def test_short_window_reports_onsets_sooner() -> None:
    """Noise bursts every 0.5 s: the short window reports each one, sooner
    than the 4096-sample window LedFx used before."""
    rng = np.random.default_rng(0)
    seconds, period = 10, 0.5
    signal = 0.001 * rng.standard_normal(seconds * MIC_RATE)
    starts = np.arange(0.25, seconds, period)
    decay = np.exp(-np.arange(MIC_RATE // 20) / (MIC_RATE * 0.01))
    for start in starts:
        i = int(start * MIC_RATE)
        signal[i : i + decay.size] += 0.5 * decay * rng.standard_normal(decay.size)
    signal = signal.astype(np.float32)

    def latencies(window: int, threshold: float | None) -> list[float]:
        # pyrefly: ignore[missing-attribute]
        onset = aubio.onset("hfc", window, HOP, MIC_RATE)
        if threshold is not None:
            onset.set_threshold(threshold)
        found = []
        for frame in range(signal.size // HOP):
            if onset(signal[frame * HOP : (frame + 1) * HOP])[0]:
                found.append((frame + 1) * HOP / MIC_RATE)
        return [min(f - s for f in found if f >= s) for s in starts]

    short = latencies(ONSET_WINDOW, ONSET_THRESHOLDS["hfc"])
    long = latencies(FFT_SIZE, None)
    assert max(short) < period
    assert np.median(short) < np.median(long)


def test_unknown_tempo_method_falls_back_and_logs(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """tempo_method is free text: aubio raises RuntimeError for a method it does
    not know, which must not stop the audio from restarting."""
    with caplog.at_level(logging.ERROR, logger="ledfx.effects.audio"):
        source, built = _analysis(monkeypatch, tempo_method="no-such-method")

    assert [args[0] for args in built["tempo"]] == ["no-such-method", "default"]
    assert source._tempo is not None
    assert "no-such-method" in caplog.text


@pytest.mark.parametrize(("hop", "window"), [(500, 1024), (1024, 1024), (1500, 2048)])
def test_onset_window_holds_the_hop(hop: int, window: int) -> None:
    assert onset_window(hop) == window


def test_a_low_sample_rate_still_builds_the_onset_detector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """sample_rate 20 gives a 1500-sample hop, longer than ONSET_WINDOW."""
    _, built = _analysis(monkeypatch, sample_rate=20)

    assert built["onset"] == [("hfc", 2048, 1500, MIC_RATE)]


@pytest.mark.parametrize("coeffs_type", ["mel", "htk", "matt_mel"])
def test_beat_detection_keeps_a_band_with_few_bands(
    monkeypatch: pytest.MonkeyPatch, coeffs_type: str
) -> None:
    """With 6 bands, the first mel or htk band is centred above the 100 Hz
    beat cutoff; volume_beat_now must still have a band to read."""
    source, _ = _analysis(
        monkeypatch, melbanks={"samples": 6, "coeffs_type": coeffs_type}
    )

    assert source.beat_max_mel_index >= 1
