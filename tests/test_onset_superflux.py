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
    AudioAnalysisSource,
    create_onset,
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
    """Records how it was built and which low-latency mode was set."""

    def __init__(self, method: str, *params: int) -> None:
        self.method = method
        self.params = params
        self.low_latency_calls: list[int] = []


class _NewOnset(_FakeOnset):
    def set_low_latency(self, enable: int) -> int:
        self.low_latency_calls.append(enable)
        return 0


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
