"""The superflux onset method and the low-latency peak picker."""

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
)
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from tests.test_utilities.fake_ledfx import fake_ledfx

HOP = MIC_RATE // 60
FFT_PARAMS = (FFT_SIZE, HOP, MIC_RATE)


class _FakeOnset:
    """Records how it was built, its low-latency mode and its threshold."""

    def __init__(self, method: str, *params: int) -> None:
        self.method = method
        self.params = params
        self.low_latency_calls: list[int] = []
        self.threshold: float | None = None
        # As in aubio: the low-latency picker is on by default for superflux.
        self.low_latency = int(method == "superflux")

    def set_threshold(self, threshold: float) -> int:
        self.threshold = threshold
        return 0

    def set_low_latency(self, enable: int) -> int:
        self.low_latency_calls.append(enable)
        self.low_latency = enable
        # It resets the threshold to the mode's default.
        self.threshold = None
        return 0

    def get_low_latency(self) -> int:
        return self.low_latency


def _fake(onset: object) -> _FakeOnset:
    """An onset create_onset built after _use made aubio.onset a _FakeOnset."""
    assert isinstance(onset, _FakeOnset)
    return onset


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


# ---- create_onset -------------------------------------------------------------


@pytest.mark.parametrize(
    ("low_latency", "calls"), [("auto", []), ("on", [1]), ("off", [0])]
)
@pytest.mark.parametrize("method", ["hfc", "superflux"])
def test_low_latency_is_set_only_when_chosen(
    monkeypatch: pytest.MonkeyPatch, method: str, low_latency: str, calls: list[int]
) -> None:
    _use(monkeypatch, _FakeOnset)

    onset = create_onset(method, low_latency, *FFT_PARAMS)

    assert isinstance(onset, _FakeOnset)
    assert onset.method == method
    assert onset.params == FFT_PARAMS
    assert onset.low_latency_calls == calls


def test_analysis_builds_its_onset_detector_with_create_onset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use(monkeypatch, _FakeOnset)
    source = AudioAnalysisSource.__new__(AudioAnalysisSource)
    source._ledfx = fake_ledfx({})
    source._config = AudioConfig.model_validate(
        {"onset_method": "superflux", "onset_low_latency": "off"}
    )

    source.initialise_analysis()

    onset = source._onset
    assert isinstance(onset, _FakeOnset)
    assert onset.method == "superflux"
    assert onset.low_latency_calls == [0]


# ---- thresholds -------------------------------------------------------------


@pytest.mark.parametrize("window", [1024, 2048, 4096])
@pytest.mark.parametrize("method", ["hfc", "specflux", "complex"])
def test_low_latency_picker_gets_its_threshold_for_the_window(
    monkeypatch: pytest.MonkeyPatch, method: str, window: int
) -> None:
    _use(monkeypatch, _FakeOnset)

    onset = _fake(create_onset(method, "on", window, HOP, MIC_RATE, {method: 9.0}))

    assert onset.low_latency_calls == [1]
    assert onset.threshold == LOW_LATENCY_THRESHOLDS[window][method]


def test_superflux_auto_gets_the_low_latency_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use(monkeypatch, _FakeOnset)

    onset = _fake(create_onset("superflux", "auto", 1024, HOP, MIC_RATE))

    # superflux never runs with a window shorter than SUPERFLUX_MIN_WINDOW.
    assert onset.params == (SUPERFLUX_MIN_WINDOW, HOP, MIC_RATE)
    assert onset.low_latency_calls == []
    assert onset.threshold == LOW_LATENCY_THRESHOLDS[SUPERFLUX_MIN_WINDOW]["superflux"]


def test_default_picker_takes_the_given_threshold_for_the_built_method(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The caller's per-method thresholds (for aubio's default picker) are
    looked up by the method built."""
    _use(monkeypatch, _FakeOnset)
    thresholds = {"hfc": 0.5, "superflux": 0.7}

    hfc = _fake(create_onset("hfc", "off", 1024, HOP, MIC_RATE, thresholds))
    superflux = _fake(create_onset("superflux", "off", 1024, HOP, MIC_RATE, thresholds))

    assert hfc.threshold == 0.5
    assert superflux.method == "superflux"
    assert superflux.threshold == 0.7


class _FakeOnsetPickerOn(_FakeOnset):
    """aubio-ledfx 0.6's default: the low-latency picker on for every method."""

    def __init__(self, method: str, *params: int) -> None:
        super().__init__(method, *params)
        self.low_latency = 1


@pytest.mark.parametrize(("method", "calls"), [("hfc", [0]), ("superflux", [])])
def test_auto_follows_the_method_whatever_aubios_default(
    monkeypatch: pytest.MonkeyPatch, method: str, calls: list[int]
) -> None:
    _use(monkeypatch, _FakeOnsetPickerOn)

    onset = _fake(create_onset(method, "auto", *FFT_PARAMS))

    assert onset.low_latency_calls == calls
    assert onset.get_low_latency() == int(method == "superflux")


def test_default_picker_without_thresholds_keeps_aubios(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use(monkeypatch, _FakeOnset)

    assert _fake(create_onset("hfc", "auto", *FFT_PARAMS)).threshold is None
    assert _fake(create_onset("hfc", "off", *FFT_PARAMS)).threshold is None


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
