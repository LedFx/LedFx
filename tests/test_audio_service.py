"""AudioService (ledfx/audio_service.py): the audio source's public face."""

import re
from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import aubio
import numpy as np
import pytest

from ledfx.api.audio_devices import AudioDevicesEndpoint
from ledfx.audio_service import AudioService
from ledfx.configuration.models import AudioConfig
from ledfx.effects.audio import AudioAnalysisSource, AudioInputSource
from ledfx.effects.math import ExpFilter
from ledfx.errors import Invalid, SafeMode
from tests.test_api_validation_responses import _call, _reason
from tests.test_utilities.fake_ledfx import fake_ledfx


class _BeatTracker:
    """Stands in for aubio's tempo tracker: a fixed tempo and confidence."""

    def get_bpm(self) -> float:
        return 128.0

    def get_confidence(self) -> float:
        return 0.75


SPECTRUM = aubio.cvec(1024)  # pyrefly: ignore[missing-attribute]


def _source(min_volume: float) -> AudioAnalysisSource:
    """An analysis source that never opens a stream (no __init__)."""
    source = object.__new__(AudioAnalysisSource)
    source._config = AudioConfig.model_validate({"min_volume": min_volume})
    source._tempo = _BeatTracker()
    source._frequency_domain = SPECTRUM
    return source


@pytest.fixture
def core() -> Iterator[MagicMock]:
    ledfx = fake_ledfx({"audio": {"min_volume": 0.3}})
    ledfx.audio = None
    yield ledfx


def test_without_a_source_it_reads_the_config_and_reports_no_audio(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", False)
    monkeypatch.setattr(AudioInputSource, "_last_device_name", None)
    service = AudioService(core)

    assert service.min_volume == 0.3
    assert service.frequency_domain() is None
    assert service.tempo_bpm() == 0.0
    assert service.tempo_confidence() == 0.0
    assert service.stream_active is False
    assert service.active_device_name is None


def test_with_a_source_it_reads_that_source(core: MagicMock) -> None:
    core.audio = _source(min_volume=0.6)
    service = AudioService(core)

    assert service.min_volume == 0.6
    assert service.frequency_domain() is SPECTRUM
    assert service.tempo_bpm() == 128.0
    assert service.tempo_confidence() == 0.75


def test_it_follows_the_source_core_audio_holds_now(core: MagicMock) -> None:
    service = AudioService(core)
    core.audio = _source(min_volume=0.6)
    assert service.min_volume == 0.6

    core.audio = _source(min_volume=0.1)
    assert service.min_volume == 0.1


def test_the_stream_and_device_are_shared_by_every_source(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", True)
    monkeypatch.setattr(AudioInputSource, "_last_device_name", "SENDSPIN: kitchen")
    service = AudioService(core)

    assert service.stream_active is True
    assert service.active_device_name == "SENDSPIN: kitchen"


class _VolumeLog:
    """A silence observer that keeps every volume it is told."""

    def __init__(self) -> None:
        self.volumes: list[float | None] = []

    def report_volume(self, volume: float | None) -> None:
        self.volumes.append(volume)


def _silent_input(core: MagicMock) -> AudioInputSource:
    """An input source holding one silent sample, ready to pre-process."""
    source = object.__new__(AudioInputSource)
    source._ledfx = core
    source._config = AudioConfig.model_validate({})
    source._raw_audio_sample = np.zeros(735, dtype=np.float32)
    source._volume_filter = ExpFilter(0.0, alpha_decay=0.99, alpha_rise=0.99)
    source._frequency_domain_null = SPECTRUM
    return source


def test_the_audio_reports_each_volume_to_the_attached_silence_observer(
    core: MagicMock,
) -> None:
    core.audio_service = AudioService(core)
    core.silence_scene = None  # the source no longer looks it up on the core
    source = _silent_input(core)
    source.pre_process_audio()  # nothing attached yet: nobody to tell

    observer = _VolumeLog()
    core.audio_service.attach_silence_observer(observer)
    source.pre_process_audio()

    assert observer.volumes == [0.0]


# ---- select_device: the one way to choose the audio input device ----

INPUT_DEVICES = {0: "ALSA: mic", 1: "ALSA: loopback", 2: "WEB AUDIO: phone"}
SAFE_MODE_ERROR = "config.json is not valid JSON"


@pytest.fixture
def input_devices() -> Iterator[None]:
    with patch.object(AudioInputSource, "input_devices", return_value=INPUT_DEVICES):
        yield


@pytest.mark.usefixtures("input_devices")
def test_select_device_stores_the_device_switches_the_source_and_saves(
    core: MagicMock,
) -> None:
    core.audio = MagicMock(spec=AudioAnalysisSource)

    AudioService(core).select_device(2)

    assert core.config.audio.audio_device == 2
    assert core.config.audio.audio_device_name == "WEB AUDIO: phone"
    core.audio.update_config.assert_called_once_with(core.config.audio.model_dump())
    core.config_store.request_save.assert_called_once_with()


@pytest.mark.usefixtures("input_devices")
def test_select_device_without_a_source_stores_the_device_for_the_next_one(
    core: MagicMock,
) -> None:
    AudioService(core).select_device(1)

    assert core.config.audio.audio_device == 1
    assert core.config.audio.audio_device_name == "ALSA: loopback"
    core.config_store.request_save.assert_called_once_with()


@pytest.mark.usefixtures("input_devices")
@pytest.mark.parametrize("index", [7, True], ids=["not-an-input", "a-bool"])
def test_select_device_refuses_an_index_that_is_not_an_input_device(
    core: MagicMock, index: int
) -> None:
    core.audio = MagicMock(spec=AudioAnalysisSource)
    before = core.config.audio

    with pytest.raises(Invalid, match=re.escape(f"Invalid device index [{index}]")):
        AudioService(core).select_device(index)

    assert core.config.audio is before
    core.audio.update_config.assert_not_called()
    core.config_store.request_save.assert_not_called()


@pytest.mark.usefixtures("input_devices")
def test_select_device_refuses_in_safe_mode_before_checking_the_index(
    core: MagicMock,
) -> None:
    core.config_store.error = SAFE_MODE_ERROR
    core.audio = MagicMock(spec=AudioAnalysisSource)
    before = core.config.audio

    with pytest.raises(SafeMode):
        AudioService(core).select_device(7)

    assert core.config.audio is before
    core.audio.update_config.assert_not_called()


@pytest.mark.usefixtures("input_devices")
async def test_the_devices_endpoint_refuses_a_device_change_in_safe_mode() -> None:
    """It changed the device in memory and answered success, like a saved
    change; every other v1 command refuses in safe mode."""
    ledfx = fake_ledfx({"audio": {"audio_device": 1}})
    ledfx.config_store.error = SAFE_MODE_ERROR
    ledfx.audio = MagicMock(spec=AudioAnalysisSource)

    _, response = await _call(AudioDevicesEndpoint(ledfx), "PUT", {"audio_device": 2})

    assert _reason(response) == (
        f"Config changes are disabled in safe mode: {SAFE_MODE_ERROR}"
    )
    assert ledfx.config.audio.audio_device == 1
    ledfx.audio.update_config.assert_not_called()


@pytest.mark.usefixtures("input_devices")
async def test_the_devices_endpoint_switches_to_the_chosen_device() -> None:
    ledfx = fake_ledfx({"audio": {"audio_device": 1}})
    ledfx.audio = MagicMock(spec=AudioAnalysisSource)

    _, response = await _call(AudioDevicesEndpoint(ledfx), "PUT", {"audio_device": 2})

    assert response["status"] == "success"
    assert ledfx.config.audio.audio_device == 2
    assert ledfx.config.audio.audio_device_name == "WEB AUDIO: phone"
    ledfx.audio.update_config.assert_called_once_with(ledfx.config.audio.model_dump())
    ledfx.config_store.request_save.assert_called_once_with()
