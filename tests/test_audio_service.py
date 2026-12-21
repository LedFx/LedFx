"""AudioService (ledfx/audio_service.py): the audio source's public face."""

import re
import threading
from collections.abc import Iterator
from typing import cast
from unittest.mock import MagicMock, patch

import aubio
import numpy as np
import pytest

from ledfx.api.audio_devices import AudioDevicesEndpoint
from ledfx.audio_service import AudioService
from ledfx.configuration.models import AudioConfig, MelbanksConfig
from ledfx.effects.audio import (
    AudioAnalysisSource,
    AudioInputSource,
    SilenceObserver,
)
from ledfx.effects.math import ExpFilter
from ledfx.errors import Invalid, SafeMode
from tests.test_api_validation_responses import _call, _reason
from tests.test_utilities.fake_ledfx import fake_ledfx, give_audio_source


class _BeatTracker:
    """Stands in for aubio's tempo tracker: a fixed tempo and confidence."""

    def get_bpm(self) -> float:
        return 128.0

    def get_confidence(self) -> float:
        return 0.75


SPECTRUM = aubio.cvec(1024)


def _source(min_volume: float) -> AudioAnalysisSource:
    """An analysis source that never opens a stream (no __init__)."""
    source = object.__new__(AudioAnalysisSource)
    source._config = AudioConfig.model_validate({"min_volume": min_volume})
    source._tempo = cast(aubio.tempo, _BeatTracker())
    source._frequency_domain = SPECTRUM
    return source


@pytest.fixture
def core() -> Iterator[MagicMock]:
    yield fake_ledfx({"audio": {"min_volume": 0.3}})


def test_without_a_source_it_reads_the_config_and_reports_no_audio(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", False)
    monkeypatch.setattr(AudioInputSource, "_last_device_name", None)
    service = core.audio_service

    assert service.min_volume == 0.3
    assert service.frequency_domain() is None
    assert service.tempo_bpm() == 0.0
    assert service.tempo_confidence() == 0.0
    assert service.stream_active is False
    assert service.active_device_name is None


def test_with_a_source_it_reads_that_source(core: MagicMock) -> None:
    give_audio_source(core, _source(min_volume=0.6))
    service = core.audio_service

    assert service.min_volume == 0.6
    assert service.frequency_domain() is SPECTRUM
    assert service.tempo_bpm() == 128.0
    assert service.tempo_confidence() == 0.75


def test_it_reads_the_source_as_it_is_now(core: MagicMock) -> None:
    """Nothing is cached: a config the source takes later is what the
    service reads."""
    service = core.audio_service
    source = _source(min_volume=0.6)
    give_audio_source(core, source)
    assert service.min_volume == 0.6

    # The source takes a new config, as update_config stores it.
    source._config = AudioConfig.model_validate({"min_volume": 0.1})
    assert service.min_volume == 0.1


def test_the_stream_and_device_are_shared_by_every_source(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", True)
    monkeypatch.setattr(AudioInputSource, "_last_device_name", "SENDSPIN: kitchen")
    service = core.audio_service

    assert service.stream_active is True
    assert service.active_device_name == "SENDSPIN: kitchen"


def an_effect_callback() -> None:
    """A subscriber, as an audio effect's _audio_data_updated."""


def another_effect_callback() -> None:
    """A second subscriber."""


def test_the_first_subscriber_starts_the_one_source_and_later_ones_share_it(
    core: MagicMock,
) -> None:
    with patch("ledfx.audio_service.AudioAnalysisSource") as sources:
        first = core.audio_service.subscribe(an_effect_callback)
        second = core.audio_service.subscribe(another_effect_callback)

    sources.assert_called_once_with(
        core, core.config.audio.model_dump(), silence_observer=core.audio_service
    )
    assert first is second is core.audio_service.source
    assert first.subscribe.call_args_list == [
        ((an_effect_callback,),),
        ((another_effect_callback,),),
    ]


def test_unsubscribing_reaches_the_source(core: MagicMock) -> None:
    source = MagicMock(spec=AudioAnalysisSource)
    give_audio_source(core, source)

    core.audio_service.unsubscribe(an_effect_callback)

    source.unsubscribe.assert_called_once_with(an_effect_callback)


def test_unsubscribing_before_any_source_does_nothing(core: MagicMock) -> None:
    core.audio_service.unsubscribe(an_effect_callback)

    assert core.audio_service.source is None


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
    source._silence_observer = core.audio_service
    source._config = AudioConfig.model_validate({})
    source._raw_audio_sample = np.zeros(735, dtype=np.float32)
    source._volume_filter = ExpFilter(0.0, alpha_decay=0.99, alpha_rise=0.99)
    source._frequency_domain_null = SPECTRUM
    return source


def test_the_audio_reports_each_volume_to_the_attached_silence_observer(
    core: MagicMock,
) -> None:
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
    source = MagicMock(spec=AudioAnalysisSource)
    give_audio_source(core, source)

    core.audio_service.select_device(2)

    assert core.config.audio.audio_device == 2
    assert core.config.audio.audio_device_name == "WEB AUDIO: phone"
    source.update_config_in_turn.assert_called_once_with(core.config.audio.model_dump())
    core.config_store.request_save.assert_called_once_with()


@pytest.mark.usefixtures("input_devices")
def test_select_device_without_a_source_stores_the_device_for_the_next_one(
    core: MagicMock,
) -> None:
    core.audio_service.select_device(1)

    assert core.config.audio.audio_device == 1
    assert core.config.audio.audio_device_name == "ALSA: loopback"
    core.config_store.request_save.assert_called_once_with()


@pytest.mark.usefixtures("input_devices")
def test_select_device_without_a_source_checks_sendspin_always_on(
    core: MagicMock,
) -> None:
    """With no source yet, Sendspin's always-on decides whether the chosen
    device's stream opens now, as at start-up."""
    with patch.object(
        AudioService, "reconcile_sendspin_always_on", autospec=True
    ) as reconcile:
        core.audio_service.select_device(1)

    reconcile.assert_called_once_with(core.audio_service)


@pytest.mark.usefixtures("input_devices")
def test_select_device_with_a_source_leaves_always_on_to_the_source(
    core: MagicMock,
) -> None:
    source = MagicMock(spec=AudioAnalysisSource)
    give_audio_source(core, source)
    with patch.object(
        AudioService, "reconcile_sendspin_always_on", autospec=True
    ) as reconcile:
        core.audio_service.select_device(1)

    reconcile.assert_not_called()
    source.update_config_in_turn.assert_called_once_with(core.config.audio.model_dump())


@pytest.mark.usefixtures("input_devices")
@pytest.mark.parametrize("index", [7, True], ids=["not-an-input", "a-bool"])
def test_select_device_refuses_an_index_that_is_not_an_input_device(
    core: MagicMock, index: int
) -> None:
    source = MagicMock(spec=AudioAnalysisSource)
    give_audio_source(core, source)
    before = core.config.audio

    with pytest.raises(Invalid, match=re.escape(f"Invalid device index [{index}]")):
        core.audio_service.select_device(index)

    assert core.config.audio is before
    source.update_config_in_turn.assert_not_called()
    core.config_store.request_save.assert_not_called()


@pytest.mark.usefixtures("input_devices")
def test_select_device_refuses_in_safe_mode_before_checking_the_index(
    core: MagicMock,
) -> None:
    core.config_store.error = SAFE_MODE_ERROR
    source = MagicMock(spec=AudioAnalysisSource)
    give_audio_source(core, source)
    before = core.config.audio

    with pytest.raises(SafeMode):
        core.audio_service.select_device(7)

    assert core.config.audio is before
    source.update_config_in_turn.assert_not_called()


@pytest.mark.usefixtures("input_devices")
async def test_the_devices_endpoint_refuses_a_device_change_in_safe_mode() -> None:
    """It changed the device in memory and answered success, like a saved
    change; every other v1 command refuses in safe mode."""
    ledfx = fake_ledfx({"audio": {"audio_device": 1}})
    ledfx.config_store.error = SAFE_MODE_ERROR
    source = MagicMock(spec=AudioAnalysisSource)
    give_audio_source(ledfx, source)

    _, response = await _call(AudioDevicesEndpoint(ledfx), "PUT", {"audio_device": 2})

    assert _reason(response) == (
        f"Config changes are disabled in safe mode: {SAFE_MODE_ERROR}"
    )
    assert ledfx.config.audio.audio_device == 1
    source.update_config_in_turn.assert_not_called()


@pytest.mark.usefixtures("input_devices")
async def test_the_devices_endpoint_switches_to_the_chosen_device() -> None:
    ledfx = fake_ledfx({"audio": {"audio_device": 1}})
    source = MagicMock(spec=AudioAnalysisSource)
    give_audio_source(ledfx, source)

    _, response = await _call(AudioDevicesEndpoint(ledfx), "PUT", {"audio_device": 2})

    assert response["status"] == "success"
    assert ledfx.config.audio.audio_device == 2
    assert ledfx.config.audio.audio_device_name == "WEB AUDIO: phone"
    source.update_config_in_turn.assert_called_once_with(
        ledfx.config.audio.model_dump()
    )
    ledfx.config_store.request_save.assert_called_once_with()


# ---- the stored config changed: the source takes it ----


def test_a_new_audio_config_reaches_the_source(core: MagicMock) -> None:
    """The config the API accepted, not whatever the shared config holds by
    the time this runs: a source starting meanwhile writes its own back."""
    source = MagicMock(spec=AudioAnalysisSource)
    give_audio_source(core, source)
    accepted = AudioConfig.model_validate({"min_volume": 0.5})

    with patch.object(AudioService, "reconcile_sendspin_always_on") as reconcile:
        core.audio_service.apply_audio_config(accepted)

    source.update_config_in_turn.assert_called_once_with(accepted.model_dump())
    reconcile.assert_called_once_with()


def test_a_new_audio_config_without_a_source_may_start_sendspin(
    core: MagicMock,
) -> None:
    """Always-on may want the stream for a newly chosen Sendspin device."""
    with patch.object(AudioService, "reconcile_sendspin_always_on") as reconcile:
        core.audio_service.apply_audio_config(core.config.audio)

    reconcile.assert_called_once_with()
    assert core.audio_service.source is None


def test_new_melbank_settings_rebuild_the_sources_melbanks(core: MagicMock) -> None:
    source = MagicMock(spec=AudioAnalysisSource)
    give_audio_source(core, source)

    accepted = MelbanksConfig.model_validate({"normalization": "pcen"})

    core.audio_service.apply_melbanks_config(accepted)

    source.change_melbanks.assert_called_once_with(accepted)


def test_new_melbank_settings_without_a_source_wait_for_it(core: MagicMock) -> None:
    core.audio_service.apply_melbanks_config(core.config.melbanks)

    assert core.audio_service.source is None


# ---- a Sendspin server's change reaches its stream in turn with the idle stop ----


def _sendspin_source(core: MagicMock, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """A running source whose stream uses the "kitchen" Sendspin server."""
    monkeypatch.setattr(AudioInputSource, "_last_device_name", "SENDSPIN: kitchen")
    source = MagicMock(spec=AudioAnalysisSource)
    give_audio_source(core, source)
    return source


def test_a_changed_server_reopens_its_stream(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _sendspin_source(core, monkeypatch)

    core.audio_service.restart_sendspin_stream("kitchen")
    core.audio_service.restart_sendspin_stream("garage")

    source.reopen_stream.assert_called_once_with()


def test_a_removed_server_closes_its_stream(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _sendspin_source(core, monkeypatch)

    core.audio_service.close_sendspin_stream("garage")
    core.audio_service.close_sendspin_stream("kitchen")

    source.close_stream.assert_called_once_with("SENDSPIN: kitchen")


class ConfigChangeWhileTheSourceStarts:
    """Stands in for AudioAnalysisSource: while the first source is being
    built (from the config as it was), the API applies a new audio config
    from the loop, then the build finishes."""

    def __init__(self, core: MagicMock, accepted: AudioConfig) -> None:
        self.core = core
        self.accepted = accepted
        self.source = MagicMock(spec=AudioAnalysisSource)
        self.loop_thread: threading.Thread | None = None

    def __call__(
        self,
        core: MagicMock,
        config: dict[str, object],
        silence_observer: SilenceObserver,
    ) -> MagicMock:
        self.loop_thread = threading.Thread(
            target=self.core.audio_service.apply_audio_config,
            args=(self.accepted,),
            daemon=True,
        )
        self.loop_thread.start()
        self.loop_thread.join(timeout=0.2)
        return self.source


def test_a_config_applied_while_the_source_starts_reaches_it(core: MagicMock) -> None:
    accepted = AudioConfig.model_validate({"min_volume": 0.5})
    building = ConfigChangeWhileTheSourceStarts(core, accepted)

    with (
        patch("ledfx.audio_service.AudioAnalysisSource", building),
        patch.object(AudioService, "reconcile_sendspin_always_on"),
    ):
        core.audio_service.subscribe(an_effect_callback)
        assert building.loop_thread is not None
        building.loop_thread.join(timeout=5)

    building.source.update_config_in_turn.assert_called_once_with(accepted.model_dump())


class DeviceChoiceWhileTheSourceStarts:
    """Stands in for AudioAnalysisSource: while the first source is being
    built, the user chooses a device from the loop, then the build ends by
    storing the config it was built from, as update_config does."""

    def __init__(self, core: MagicMock, device: int) -> None:
        self.core = core
        self.device = device
        self.source = MagicMock(spec=AudioAnalysisSource)
        self.loop_thread: threading.Thread | None = None

    def __call__(
        self,
        core: MagicMock,
        config: dict[str, object],
        silence_observer: SilenceObserver,
    ) -> MagicMock:
        self.loop_thread = threading.Thread(
            target=self.core.audio_service.select_device,
            args=(self.device,),
            daemon=True,
        )
        self.loop_thread.start()
        self.loop_thread.join(timeout=0.2)
        self.core.config.audio = AudioConfig.model_validate(config)
        return self.source


@pytest.mark.usefixtures("input_devices")
def test_a_device_chosen_while_the_source_starts_reaches_it(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.audio_service.assert_loop_thread", no_loop_check)
    building = DeviceChoiceWhileTheSourceStarts(core, device=2)

    with patch("ledfx.audio_service.AudioAnalysisSource", building):
        core.audio_service.subscribe(an_effect_callback)
        assert building.loop_thread is not None
        building.loop_thread.join(timeout=5)

    [(chosen,)] = [
        call.args for call in building.source.update_config_in_turn.mock_calls
    ]
    assert chosen["audio_device"] == 2
    assert chosen["audio_device_name"] == "WEB AUDIO: phone"
    assert core.config.audio.audio_device == 2


def no_loop_check(loop: object) -> None:
    """Stands in for assert_loop_thread: the test's loop thread is a thread."""


class SubscribeWhileTheNameIsRead:
    """Stands in for AudioService.device_name: while select_device reads the
    chosen device's name, an effect subscribes on a render thread and starts
    the first source."""

    def __init__(self, core: MagicMock) -> None:
        self.core = core
        self.render_thread: threading.Thread | None = None

    def __call__(self, index: int) -> str:
        self.render_thread = threading.Thread(
            target=self.core.audio_service.subscribe,
            args=(an_effect_callback,),
            daemon=True,
        )
        self.render_thread.start()
        self.render_thread.join(timeout=0.2)
        return "WEB AUDIO: phone"


@pytest.mark.usefixtures("input_devices")
def test_a_source_started_during_the_device_choice_starts_on_that_device(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.audio_service.assert_loop_thread", no_loop_check)
    reading = SubscribeWhileTheNameIsRead(core)
    built = MagicMock(spec=AudioAnalysisSource)
    starting = MagicMock(return_value=built)

    with (
        patch("ledfx.audio_service.AudioAnalysisSource", starting),
        patch.object(AudioService, "device_name", reading),
    ):
        core.audio_service.select_device(2)
        assert reading.render_thread is not None
        reading.render_thread.join(timeout=5)

    [(_, started_from)] = [call.args for call in starting.mock_calls if call.args]
    assert started_from["audio_device"] == 2
