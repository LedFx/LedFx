"""Onset, pitch and tempo detectors built by AudioAnalysisSource."""

import logging
import typing
from types import SimpleNamespace

import aubio
import numpy as np
import pytest

from ledfx.configuration.models import AudioAnalysisConfig, AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import (
    ONSET_THRESHOLDS,
    ONSET_WINDOW,
    SUPERFLUX_MIN_WINDOW,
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
    assert built["pitch"] == [("pyinfft", FFT_SIZE, HOP, MIC_RATE)]
    assert built["tempo"] == [("specflux", FFT_SIZE, HOP, MIC_RATE)]
    # hfc on "auto" is as aubio builds it: the low-latency picker, with its threshold.
    stock = aubio.onset("hfc", ONSET_WINDOW, HOP, MIC_RATE)
    assert source._onset.get_low_latency() == 1
    assert source._onset.get_threshold() == stock.get_threshold()


@pytest.mark.parametrize("method", ["phase", "wphase", "specdiff"])
def test_onset_methods_without_a_retuned_threshold_keep_aubios(
    monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    source, _ = _analysis(monkeypatch, onset_method=method, onset_low_latency="off")

    # aubio's threshold for its default picker.
    stock = aubio.onset(method, ONSET_WINDOW, HOP, MIC_RATE)
    stock.set_low_latency(0)
    default = stock.get_threshold()
    assert method not in ONSET_THRESHOLDS
    assert source._onset.get_threshold() == pytest.approx(default)


@pytest.mark.parametrize("method", sorted(ONSET_THRESHOLDS))
def test_onset_threshold_is_set_per_method(
    monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    source, _ = _analysis(monkeypatch, onset_method=method, onset_low_latency="off")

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
        onset = aubio.onset("hfc", window, HOP, MIC_RATE)
        onset.set_low_latency(0)  # the picker ONSET_THRESHOLDS is for
        if threshold is not None:
            onset.set_threshold(threshold)
        found = []
        for frame in range(signal.size // HOP):
            onset(signal[frame * HOP : (frame + 1) * HOP])
            if onset.is_onset():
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

    assert [args[0] for args in built["tempo"]] == ["no-such-method", "specflux"]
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


@pytest.mark.parametrize("samples", [6, 24])
@pytest.mark.parametrize("coeffs_type", ["mel", "htk", "matt_mel"])
def test_every_frequency_range_averages_a_band(
    monkeypatch: pytest.MonkeyPatch, coeffs_type: str, samples: int
) -> None:
    """mel and htk centre their first band above the 100 Hz beat range: beat,
    bass, mids and high power must each still average at least one band."""
    source, _ = _analysis(
        monkeypatch, melbanks={"samples": samples, "coeffs_type": coeffs_type}
    )
    bands = len(source.melbanks.melbank_processors[2].melbank_frequencies)
    source.melbanks.melbanks = tuple(np.full(bands, 0.5) for _ in range(3))

    source.beat_power()

    assert all(0 <= s.start < s.stop <= bands for s in source.freq_mel_slices)
    assert source.freq_power_raw == pytest.approx([0.5] * 4)


ONSET_METHODS: tuple[str, ...] = typing.get_args(
    AudioAnalysisConfig.model_fields["onset_method"].annotation
)


@pytest.mark.parametrize("low_latency", ["auto", "on", "off"])
@pytest.mark.parametrize("method", ONSET_METHODS)
def test_onset_threshold_follows_the_peak_picker(method: str, low_latency: str) -> None:
    """The detector initialise_analysis builds with the real aubio: the
    method's window, the peak picker ("auto": aubio's choice), and aubio's
    threshold and delay for it. Only the default picker takes one of LedFx's
    thresholds."""
    source = AudioAnalysisSource.__new__(AudioAnalysisSource)
    source._ledfx = fake_ledfx({})
    source._config = AudioConfig.model_validate(
        {"onset_method": method, "onset_low_latency": low_latency}
    )

    source.initialise_analysis()

    onset = source._onset
    window = SUPERFLUX_MIN_WINDOW if method == "superflux" else ONSET_WINDOW
    stock = aubio.onset(method, window, HOP, MIC_RATE)
    if low_latency != "auto":
        stock.set_low_latency(int(low_latency == "on"))
    threshold = stock.get_threshold()
    if not stock.get_low_latency():
        threshold = ONSET_THRESHOLDS.get(method, threshold)
    assert (onset.method, onset.buf_size, onset.hop_size) == (method, window, HOP)
    assert onset.get_low_latency() == stock.get_low_latency()
    assert onset.get_threshold() == pytest.approx(threshold)
    assert onset.get_delay() == stock.get_delay()


def test_every_new_option_runs_through_the_installed_aubio(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One smoke run of the analysis on the installed aubio-ledfx with each
    option it enables: nothing raises, and every stage returns what effects
    read, in its shape."""
    source, _ = _analysis(
        monkeypatch,
        melbanks={"normalization": "pcen"},
        onset_method="superflux",
        onset_low_latency="on",
        pitch_method="pyinfft",
        tempo_range="fast",
        beat_oscillator_source="phase",
    )
    pvoc = aubio.pvoc(FFT_SIZE, HOP)
    monkeypatch.setattr(source, "volume", lambda filtered=True: 1.0)
    rng = np.random.default_rng(0)

    for _ in range(120):
        source._raw_audio_sample = (0.1 * rng.standard_normal(HOP)).astype(np.float32)
        source._frequency_domain = pvoc(source._raw_audio_sample)
        source._invalidate_caches()
        source.melbanks()
        for index in range(len(source.melbanks.melbanks)):
            source.melbanks.want(index)
        source.freq_power()

        assert np.isfinite(source.lows_power())
        assert np.isfinite(float(source.pitch()))
        assert isinstance(source.onset(), bool)
        assert isinstance(source.bpm_beat_now(), bool)
        assert 0 <= source.bar_oscillator() < 4

    samples = source.melbanks.melbanks_config.samples
    for bank in (*source.melbanks.melbanks, *source.melbanks.melbanks_filtered):
        assert bank.shape == (samples,)
        assert np.isfinite(bank).all()
    assert source.freq_power_raw.shape == (len(source.freq_max_mels),)


def test_pitch_and_onset_are_read_by_name() -> None:
    class Detector:
        def __call__(self, sample: object) -> list[float]:
            return [999.0]

        def get_pitch(self) -> float:
            return 60.0

        def is_onset(self) -> bool:
            return False

    source = SimpleNamespace(
        _pitch=Detector(), _onset=Detector(), audio_sample=lambda raw=True: np.zeros(1)
    )
    assert AudioAnalysisSource._pitch_compute.__wrapped__(source) == 60.0
    assert AudioAnalysisSource.onset.__wrapped__(source) is False
