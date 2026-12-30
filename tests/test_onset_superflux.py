"""The superflux onset method and the low-latency peak picker."""

import typing

import pytest
from pydantic import ValidationError

from ledfx.configuration.models import AudioAnalysisConfig, AudioConfig
from ledfx.configuration.permitted_keys import PERMITTED_KEYS
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import (
    ONSET_THRESHOLDS,
    SUPERFLUX_MIN_WINDOW,
    AudioAnalysisSource,
    create_onset,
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
        # The picker that aubio chose for the method.
        self.low_latency = 0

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


class _FakeOnsetPickerOn(_FakeOnset):
    """An aubio whose own default is the low-latency picker for every method."""

    def __init__(self, method: str, *params: int) -> None:
        super().__init__(method, *params)
        self.low_latency = 1


ONSET_METHODS: tuple[str, ...] = typing.get_args(
    AudioAnalysisConfig.model_fields["onset_method"].annotation
)


@pytest.mark.parametrize(("fake", "picker"), [(_FakeOnset, 0), (_FakeOnsetPickerOn, 1)])
@pytest.mark.parametrize("method", ONSET_METHODS)
def test_auto_keeps_the_picker_that_aubio_chose(
    monkeypatch: pytest.MonkeyPatch, method: str, fake: type[_FakeOnset], picker: int
) -> None:
    """Which methods gain from the low-latency picker differs between versions of
    aubio, so LedFx has no list of its own."""
    _use(monkeypatch, fake)

    onset = _fake(create_onset(method, "auto", *FFT_PARAMS))

    assert onset.method == method
    assert onset.low_latency_calls == []
    assert onset.get_low_latency() == picker


@pytest.mark.parametrize("fake", [_FakeOnset, _FakeOnsetPickerOn])
@pytest.mark.parametrize(("low_latency", "enable"), [("on", 1), ("off", 0)])
@pytest.mark.parametrize("method", ONSET_METHODS)
def test_an_explicit_setting_overrides_auto(
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    low_latency: str,
    enable: int,
    fake: type[_FakeOnset],
) -> None:
    _use(monkeypatch, fake)

    onset = _fake(create_onset(method, low_latency, *FFT_PARAMS))

    assert onset.low_latency_calls == [enable]
    assert onset.get_low_latency() == enable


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


@pytest.mark.parametrize("window", [1024, 2048, 4096, 8192])
@pytest.mark.parametrize("low_latency", ["auto", "on"])
@pytest.mark.parametrize("method", ONSET_METHODS)
def test_ledfx_sets_no_threshold_for_the_low_latency_picker(
    monkeypatch: pytest.MonkeyPatch, method: str, low_latency: str, window: int
) -> None:
    """aubio has one for each method and window, and tunes them: a copy in LedFx
    would undo what a newer aubio does better."""
    _use(monkeypatch, _FakeOnsetPickerOn)
    thresholds = {**ONSET_THRESHOLDS, method: 9.0}

    onset = _fake(create_onset(method, low_latency, window, HOP, MIC_RATE, thresholds))

    assert onset.get_low_latency() == 1
    assert onset.threshold is None


@pytest.mark.parametrize("low_latency", ["auto", "on", "off"])
@pytest.mark.parametrize(
    ("window", "built"), [(1024, SUPERFLUX_MIN_WINDOW), (4096, 4096), (8192, 8192)]
)
def test_superflux_never_runs_with_a_short_window(
    monkeypatch: pytest.MonkeyPatch, low_latency: str, window: int, built: int
) -> None:
    _use(monkeypatch, _FakeOnset)

    onset = _fake(create_onset("superflux", low_latency, window, HOP, MIC_RATE))

    assert onset.params == (built, HOP, MIC_RATE)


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


@pytest.mark.parametrize("low_latency", ["auto", "off"])
def test_default_picker_without_thresholds_keeps_aubios(
    monkeypatch: pytest.MonkeyPatch, low_latency: str
) -> None:
    _use(monkeypatch, _FakeOnset)

    assert _fake(create_onset("hfc", low_latency, *FFT_PARAMS)).threshold is None
