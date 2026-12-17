"""The superflux onset method and the low-latency peak picker (aubio-ledfx 0.5.0+)."""

import logging
from collections.abc import Callable

import numpy as np
import pytest
from pydantic import ValidationError

from ledfx.api.utils import PERMITTED_KEYS
from ledfx.configuration.models import AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import (
    LOW_LATENCY_THRESHOLDS,
    SUPERFLUX_MIN_WINDOW,
    AudioAnalysisSource,
    create_onset,
    low_latency_threshold,
    onset_low_latency_supported,
)
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from tests.test_utilities.fake_ledfx import fake_ledfx

HOP = MIC_RATE // 60
FFT_PARAMS = (FFT_SIZE, HOP, MIC_RATE)

needs_superflux = pytest.mark.skipif(
    not onset_low_latency_supported(),
    reason="the installed aubio-ledfx has no superflux (needs 0.5.0+)",
)


class _FakeOnset:
    """Records how it was built, its low-latency mode and its threshold."""

    def __init__(self, method: str, *params: int) -> None:
        self.method = method
        self.params = params
        self.low_latency_calls: list[int] = []
        self.threshold: float | None = None

    def set_threshold(self, threshold: float) -> int:
        self.threshold = threshold
        return 0


class _NewOnset(_FakeOnset):
    def __init__(self, method: str, *params: int) -> None:
        super().__init__(method, *params)
        # aubio-ledfx 0.5.0: the low-latency picker is on by default for superflux.
        self.low_latency = int(method == "superflux")

    def set_low_latency(self, enable: int) -> int:
        self.low_latency_calls.append(enable)
        self.low_latency = enable
        # It resets the threshold to the mode's default.
        self.threshold = None
        return 0

    def get_low_latency(self) -> int:
        return self.low_latency


@pytest.fixture(autouse=True)
def _fresh_warnings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audio_module, "_onset_warnings", set())


def _use(monkeypatch: pytest.MonkeyPatch, onset_class: type[_FakeOnset]) -> None:
    monkeypatch.setattr(audio_module.aubio, "onset", onset_class)


# ---- config -----------------------------------------------------------------


def test_superflux_is_an_onset_method() -> None:
    config = AudioConfig.model_validate({"onset_method": "superflux"})
    assert config.onset_method == "superflux"


def test_defaults_are_unchanged() -> None:
    config = AudioConfig()
    assert config.onset_method == "hfc"
    assert config.onset_low_latency == "auto"


@pytest.mark.parametrize("value", ["auto", "on", "off"])
def test_onset_low_latency_accepts_its_choices(value: str) -> None:
    config = AudioConfig.model_validate({"onset_low_latency": value})
    assert config.onset_low_latency == value


@pytest.mark.parametrize("value", [None, True, "yes", 1])
def test_onset_low_latency_rejects_other_values(value: object) -> None:
    with pytest.raises(ValidationError):
        AudioConfig.model_validate({"onset_low_latency": value})


def test_onset_low_latency_is_settable_through_the_api() -> None:
    assert "onset_low_latency" in PERMITTED_KEYS["audio"]


# ---- create_onset with an older and a newer aubio ---------------------------


@pytest.mark.parametrize(
    ("low_latency", "calls"), [("auto", []), ("on", [1]), ("off", [0])]
)
@pytest.mark.parametrize("method", ["hfc", "superflux"])
def test_low_latency_is_set_only_when_chosen(
    monkeypatch: pytest.MonkeyPatch, method: str, low_latency: str, calls: list[int]
) -> None:
    _use(monkeypatch, _NewOnset)

    onset = create_onset(method, low_latency, *FFT_PARAMS)

    assert isinstance(onset, _NewOnset)
    assert onset.method == method
    assert onset.params == FFT_PARAMS
    assert onset.low_latency_calls == calls


def test_older_aubio_runs_hfc_for_superflux(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _use(monkeypatch, _FakeOnset)

    with caplog.at_level(logging.WARNING, logger="ledfx.effects.audio"):
        first = create_onset("superflux", "auto", *FFT_PARAMS)
        create_onset("superflux", "auto", *FFT_PARAMS)

    assert first.method == "hfc"
    assert not onset_low_latency_supported()
    # Once per process, not on every audio restart.
    assert caplog.text.count("'superflux' needs aubio-ledfx 0.5.0") == 1


@pytest.mark.parametrize("low_latency", ["on", "off"])
def test_older_aubio_ignores_low_latency(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    low_latency: str,
) -> None:
    _use(monkeypatch, _FakeOnset)

    with caplog.at_level(logging.WARNING, logger="ledfx.effects.audio"):
        onset = create_onset("hfc", low_latency, *FFT_PARAMS)

    assert onset.method == "hfc"
    assert "onset_low_latency needs aubio-ledfx 0.5.0" in caplog.text


def test_older_aubio_with_defaults_logs_nothing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _use(monkeypatch, _FakeOnset)

    with caplog.at_level(logging.WARNING, logger="ledfx.effects.audio"):
        create_onset("hfc", "auto", *FFT_PARAMS)

    assert caplog.text == ""


@pytest.mark.parametrize("onset_class", [_FakeOnset, _NewOnset])
def test_analysis_builds_its_onset_detector_with_create_onset(
    monkeypatch: pytest.MonkeyPatch, onset_class: type[_FakeOnset]
) -> None:
    _use(monkeypatch, onset_class)
    source = AudioAnalysisSource.__new__(AudioAnalysisSource)
    source._ledfx = fake_ledfx({})
    source._config = AudioConfig.model_validate(
        {"onset_method": "superflux", "onset_low_latency": "off"}
    )

    source.initialise_analysis()

    onset = source._onset
    assert isinstance(onset, onset_class)
    if onset_class is _NewOnset:
        assert onset.method == "superflux"
        assert onset.low_latency_calls == [0]
    else:
        assert onset.method == "hfc"


# ---- thresholds -------------------------------------------------------------


@pytest.mark.parametrize("window", [1024, 2048, 4096])
@pytest.mark.parametrize("method", ["hfc", "specflux", "complex"])
def test_low_latency_picker_gets_its_threshold_for_the_window(
    monkeypatch: pytest.MonkeyPatch, method: str, window: int
) -> None:
    _use(monkeypatch, _NewOnset)

    onset = create_onset(method, "on", window, HOP, MIC_RATE, {method: 9.0})

    assert onset.low_latency_calls == [1]
    assert onset.threshold == LOW_LATENCY_THRESHOLDS[window][method]


def test_superflux_auto_gets_the_low_latency_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use(monkeypatch, _NewOnset)

    onset = create_onset("superflux", "auto", 1024, HOP, MIC_RATE)

    # superflux never runs with a window shorter than SUPERFLUX_MIN_WINDOW.
    assert onset.params == (SUPERFLUX_MIN_WINDOW, HOP, MIC_RATE)
    assert onset.low_latency_calls == []
    assert onset.threshold == LOW_LATENCY_THRESHOLDS[SUPERFLUX_MIN_WINDOW]["superflux"]


@pytest.mark.parametrize("onset_class", [_FakeOnset, _NewOnset])
def test_default_picker_takes_the_given_threshold_for_the_built_method(
    monkeypatch: pytest.MonkeyPatch, onset_class: type[_FakeOnset]
) -> None:
    """The caller's per-method thresholds (for aubio's default picker) are
    looked up by the method actually built, after the superflux fallback."""
    _use(monkeypatch, onset_class)
    thresholds = {"hfc": 0.5, "superflux": 0.7}

    hfc = create_onset("hfc", "off", 1024, HOP, MIC_RATE, thresholds)
    superflux = create_onset("superflux", "off", 1024, HOP, MIC_RATE, thresholds)

    assert hfc.threshold == 0.5
    if onset_class is _NewOnset:
        assert superflux.method == "superflux"
        assert superflux.threshold == 0.7
    else:
        assert superflux.method == "hfc"
        assert superflux.threshold == 0.5


def test_default_picker_without_thresholds_keeps_aubios(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use(monkeypatch, _NewOnset)

    assert create_onset("hfc", "auto", *FFT_PARAMS).threshold is None
    assert create_onset("hfc", "off", *FFT_PARAMS).threshold is None


def test_older_aubio_never_sets_a_low_latency_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use(monkeypatch, _FakeOnset)

    onset = create_onset("superflux", "on", 1024, HOP, MIC_RATE)

    # Ran as hfc on aubio's default picker: no low-latency threshold.
    assert onset.method == "hfc"
    assert onset.params == (1024, HOP, MIC_RATE)
    assert onset.threshold is None


@pytest.mark.parametrize(
    ("window", "table_window"), [(512, 1024), (1024, 1024), (3000, 4096), (8192, 4096)]
)
def test_an_unlisted_window_uses_the_nearest_listed_one(
    window: int, table_window: int
) -> None:
    assert (
        low_latency_threshold("hfc", window)
        == (LOW_LATENCY_THRESHOLDS[table_window]["hfc"])
    )


# ---- the real aubio ---------------------------------------------------------


def _click_track(
    seconds: float = 6.0, period: float = 0.5
) -> tuple[np.ndarray, np.ndarray]:
    """Short decaying noise clicks every period seconds over faint noise."""
    rng = np.random.default_rng(0)
    signal = 0.001 * rng.standard_normal(int(seconds * MIC_RATE))
    starts = np.arange(0.25, seconds - period / 2, period)
    decay = np.exp(-np.arange(MIC_RATE // 20) / (MIC_RATE * 0.005))
    for start in starts:
        i = int(start * MIC_RATE)
        signal[i : i + decay.size] += 0.5 * decay * rng.standard_normal(decay.size)
    return signal.astype(np.float32), starts


def _detections(
    onset: Callable[[np.ndarray], np.ndarray], signal: np.ndarray
) -> list[float]:
    """When each onset is reported: the end of the hop that reported it."""
    return [
        (frame + 1) * HOP / MIC_RATE
        for frame in range(signal.size // HOP)
        if onset(signal[frame * HOP : (frame + 1) * HOP])[0]
    ]


@needs_superflux
def test_superflux_finds_every_click_soon_after_it() -> None:
    signal, starts = _click_track()
    onset = create_onset("superflux", "auto", *FFT_PARAMS)

    assert onset.get_low_latency() == 1
    # The detector may fire once as the stream starts, before the first click.
    found = [f for f in _detections(onset, signal) if f >= starts[0]]

    assert len(found) == len(starts)
    latencies = [min(f - s for f in found if f >= s) for s in starts]
    assert max(latencies) < 0.1


@needs_superflux
@pytest.mark.parametrize(
    ("method", "low_latency", "expected"),
    [
        ("superflux", "auto", 1),
        ("superflux", "off", 0),
        ("hfc", "auto", 0),
        ("hfc", "on", 1),
    ],
)
def test_real_aubio_low_latency_mode(
    method: str, low_latency: str, expected: int
) -> None:
    onset = create_onset(method, low_latency, *FFT_PARAMS)

    assert onset.get_low_latency() == expected


def _pads(seconds: float = 24.0) -> np.ndarray:
    """Sustained, slightly detuned triads that change every 4 s, with no drums:
    the only onsets are the 6 soft chord changes."""
    rng = np.random.default_rng(0)
    chords = [[57, 60, 64], [53, 57, 60], [55, 59, 62], [52, 55, 59]]
    signal = 1e-3 * rng.standard_normal(int(seconds * MIC_RATE))
    length = 4.6
    t = np.arange(int(length * MIC_RATE)) / MIC_RATE
    envelope = np.minimum(1, t / 1.0) * np.minimum(1, (length - t) / 0.8)
    for i in range(int(seconds // 4)):
        chord = np.zeros(t.size)
        for midi in chords[i % 4]:
            for detune in (-0.08, 0.0, 0.08):
                f = 440 * 2 ** ((midi + detune - 69) / 12)
                phase = 2 * np.pi * f * t + rng.uniform(0, 2 * np.pi)
                chord += sum(
                    np.sin(k * phase) / k for k in range(1, 12) if k * f < 9000
                )
        start = int(i * 4 * MIC_RATE)
        end = min(signal.size, start + t.size)
        signal[start:end] += (0.5 / 9 * chord * envelope)[: end - start]
    return signal.astype(np.float32)


@needs_superflux
def test_real_aubio_threshold_is_set_after_the_picker() -> None:
    """set_low_latency resets the threshold, so LedFx's must win."""
    onset = create_onset("hfc", "on", 1024, HOP, MIC_RATE)

    assert onset.get_low_latency() == 1
    assert onset.get_threshold() == pytest.approx(LOW_LATENCY_THRESHOLDS[1024]["hfc"])


@needs_superflux
@pytest.mark.parametrize("window", [1024, 2048, 4096])
def test_low_latency_picker_stays_quiet_on_sustained_pads(window: int) -> None:
    """With aubio's own threshold, the low-latency picker reported up to 600
    onsets a minute on pads like these; LedFx's thresholds keep it near the
    chord changes."""
    signal = _pads()
    minutes = signal.size / MIC_RATE / 60
    rates = {}
    for method in sorted({m for row in LOW_LATENCY_THRESHOLDS.values() for m in row}):
        onset = create_onset(method, "on", window, HOP, MIC_RATE)
        rates[method] = len(_detections(onset, signal)) / minutes

    assert max(rates.values()) <= 10, rates
