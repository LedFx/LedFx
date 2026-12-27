"""Sendspin's always-on: the audio service opens the stream at startup and
on config changes, with no effect listening."""

import json
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from ledfx import audio_devices
from ledfx.api.audio_devices import AudioDevicesEndpoint
from ledfx.api.config import ConfigEndpoint
from ledfx.audio_service import AudioService
from ledfx.configuration.models import AudioConfig, LedFxConfig
from ledfx.core import LedFxCore
from ledfx.effects.audio import (
    AudioAnalysisSource,
    AudioInputSource,
    PortAudioDevices,
)
from tests.test_utilities.fake_ledfx import fake_ledfx, give_audio_source

SENDSPIN_DEVICE = {"audio_device": 0, "audio_device_name": "SENDSPIN: living-room"}
MICROPHONE = {"audio_device": 0, "audio_device_name": "ALSA: mic"}


@pytest.fixture
def no_local_inputs(monkeypatch: pytest.MonkeyPatch) -> None:
    """LedFx as it is when PortAudio did not start."""
    monkeypatch.setattr("ledfx.effects.audio.sd", None)
    monkeypatch.setattr(audio_devices, "_portaudio_devices", PortAudioDevices())


def test_sendspin_always_on_default_true():
    assert LedFxConfig().sendspin_always_on is True


@pytest.mark.usefixtures("no_local_inputs")
@pytest.mark.parametrize(
    ("only", "saved_index", "saved_name", "active_index", "active_name"),
    [
        (True, None, "", None, ""),
        (True, 0, "", None, ""),
        (True, 0, "ALSA: Mic", None, ""),
        (True, 0, "SENDSPIN: music", None, ""),
        (True, 0, "SENDSPIN: other", 1, "SENDSPIN: other"),
        (True, 1, "SENDSPIN: music-room", 0, "SENDSPIN: music-room"),
        (False, None, "", 0, ""),
        (False, 0, "SENDSPIN: music", 0, "SENDSPIN: music"),
    ],
)
async def test_audio_api_reports_selected_sendspin_server(
    monkeypatch: pytest.MonkeyPatch,
    only: bool,
    saved_index: int | None,
    saved_name: str,
    active_index: int | None,
    active_name: str,
):
    monkeypatch.setattr("ledfx.audio_devices.SENDSPIN_ONLY", only)
    monkeypatch.setattr("ledfx.effects.audio.SENDSPIN_ONLY", only)
    monkeypatch.setattr("ledfx.audio_devices.WEB_AUDIO_CLIENTS", {})
    monkeypatch.setattr("ledfx.audio_devices.SENDSPIN_AVAILABLE", True)
    monkeypatch.setattr("ledfx.effects.audio.SENDSPIN_AVAILABLE", True)
    monkeypatch.setattr(
        "ledfx.audio_devices.SENDSPIN_SERVERS", {"music-room": {}, "other": {}}
    )
    core = fake_ledfx(
        {"audio": {"audio_device": saved_index, "audio_device_name": saved_name}}
    )
    request = MagicMock(can_read_body=True, json=AsyncMock(return_value="audio"))

    devices_text = (await AudioDevicesEndpoint(core).get()).text
    assert devices_text is not None
    devices = json.loads(devices_text)
    assert devices["devices"] == {"0": "SENDSPIN: music-room", "1": "SENDSPIN: other"}
    assert devices["active_device_index"] == active_index
    assert devices["active_device_name"] == active_name
    config_text = (await ConfigEndpoint(core).get(request)).text
    assert config_text is not None
    config = json.loads(config_text)["audio"]
    assert config["audio_device"] == active_index
    assert config["audio_device_name"] == saved_name
    assert core.config.audio.audio_device == saved_index
    assert core.config.audio.audio_device_name == saved_name


@pytest.mark.usefixtures("no_local_inputs")
def test_saved_local_input_is_not_a_sendspin_selection(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("ledfx.audio_devices.SENDSPIN_ONLY", True)
    monkeypatch.setattr("ledfx.effects.audio.SENDSPIN_ONLY", True)
    monkeypatch.setattr("ledfx.audio_service.SENDSPIN_ONLY", True)
    monkeypatch.setattr("ledfx.audio_devices.SENDSPIN_AVAILABLE", True)
    monkeypatch.setattr("ledfx.effects.audio.SENDSPIN_AVAILABLE", True)
    monkeypatch.setattr("ledfx.audio_devices.SENDSPIN_SERVERS", {"test": {}})
    core = fake_ledfx({"audio": {"audio_device": 0, "audio_device_name": "ALSA: Mic"}})
    assert audio_devices.input_devices() == {0: "SENDSPIN: test"}
    with patch("ledfx.audio_service.AudioAnalysisSource") as create:
        core.audio_service.reconcile_sendspin_always_on()
        create.assert_not_called()
        source = object.__new__(AudioInputSource)
        source._ledfx = core
        source._config = core.config.audio
        assert not source._should_always_keep_active()
        core.config.audio = AudioConfig(audio_device=0, audio_device_name="")
        source._config = core.config.audio
        assert not source._should_always_keep_active()
        core.audio_service.reconcile_sendspin_always_on()
        create.assert_not_called()
        core.config.audio = AudioConfig(
            audio_device=0, audio_device_name="SENDSPIN: test"
        )
        core.audio_service.reconcile_sendspin_always_on()
        create.assert_called_once()


@pytest.mark.usefixtures("no_local_inputs")
def test_a_stored_local_name_beats_an_index_now_a_sendspin_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Indexes move with the device list: the microphone saved at 0 is still
    the choice when a Sendspin server is listed there."""
    monkeypatch.setattr("ledfx.audio_devices.WEB_AUDIO_CLIENTS", {})
    monkeypatch.setattr("ledfx.audio_devices.SENDSPIN_AVAILABLE", True)
    monkeypatch.setattr("ledfx.effects.audio.SENDSPIN_AVAILABLE", True)
    monkeypatch.setattr("ledfx.audio_devices.SENDSPIN_SERVERS", {"test": {}})
    core = fake_ledfx({"sendspin_always_on": True, "audio": MICROPHONE})
    assert audio_devices.input_devices() == {0: "SENDSPIN: test"}

    with patch("ledfx.audio_service.AudioAnalysisSource") as create:
        core.audio_service.reconcile_sendspin_always_on()
        create.assert_not_called()
        core.config.audio = AudioConfig(audio_device=0, audio_device_name="")
        core.audio_service.reconcile_sendspin_always_on()
        create.assert_called_once()


def test_audio_should_keep_active_for_sendspin_name_even_if_index_invalid():
    ais = object.__new__(AudioInputSource)
    ais._ledfx = SimpleNamespace(config=fake_ledfx({"sendspin_always_on": True}).config)
    ais._config = AudioConfig(
        audio_device=999, audio_device_name="SENDSPIN: living-room"
    )

    assert ais._should_always_keep_active() is True


def test_a_base_config_change_to_always_on_goes_to_the_audio_service():
    core = object.__new__(LedFxCore)
    core.audio_service = MagicMock(spec=AudioService)

    LedFxCore.handle_base_configuration_update(
        core, SimpleNamespace(config={"sendspin_always_on": True})
    )

    core.audio_service.reconcile_sendspin_always_on.assert_called_once_with()


@pytest.fixture
def no_devices() -> Iterator[None]:
    """No PortAudio devices, so a device counts as Sendspin by name only."""
    with (
        patch.object(audio_devices, "query_devices", return_value=()),
        patch.object(audio_devices, "query_hostapis", return_value=()),
    ):
        yield


@pytest.fixture
def sources() -> Iterator[MagicMock]:
    """The analysis source class the service creates: each call is a source
    started, with no stream opened."""
    with patch("ledfx.audio_service.AudioAnalysisSource") as created:
        yield created


@pytest.mark.usefixtures("no_devices")
def test_always_on_with_a_sendspin_device_starts_the_source(
    sources: MagicMock,
) -> None:
    core = fake_ledfx({"sendspin_always_on": True, "audio": SENDSPIN_DEVICE})

    core.audio_service.reconcile_sendspin_always_on()

    sources.assert_called_once_with(
        core, core.config.audio.model_dump(), silence_observer=core.audio_service
    )
    assert core.audio_service.source is sources.return_value


@pytest.mark.usefixtures("no_devices")
def test_always_on_hands_a_running_source_the_config_again(
    sources: MagicMock,
) -> None:
    core = fake_ledfx({"sendspin_always_on": True, "audio": SENDSPIN_DEVICE})
    source = MagicMock(spec=AudioAnalysisSource)
    give_audio_source(core, source)

    core.audio_service.reconcile_sendspin_always_on()

    sources.assert_not_called()
    source.update_config_in_turn.assert_called_once_with(core.config.audio.model_dump())


@pytest.mark.usefixtures("no_devices")
def test_always_on_with_another_device_starts_nothing(sources: MagicMock) -> None:
    core = fake_ledfx({"sendspin_always_on": True, "audio": MICROPHONE})

    core.audio_service.reconcile_sendspin_always_on()

    sources.assert_not_called()
    assert core.audio_service.source is None


@pytest.mark.usefixtures("no_devices")
def test_turning_always_on_off_releases_a_stream_nothing_listens_to(
    sources: MagicMock,
) -> None:
    core = fake_ledfx({"sendspin_always_on": False, "audio": SENDSPIN_DEVICE})
    source = MagicMock(spec=AudioAnalysisSource)
    give_audio_source(core, source)

    core.audio_service.reconcile_sendspin_always_on()

    source.release_unused_stream.assert_called_once_with()
    source.update_config_in_turn.assert_not_called()
    sources.assert_not_called()


@pytest.mark.usefixtures("no_devices")
def test_a_source_that_fails_to_start_leaves_startup_going(
    sources: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    core = fake_ledfx({"sendspin_always_on": True, "audio": SENDSPIN_DEVICE})
    sources.side_effect = OSError("no audio backend")

    core.audio_service.reconcile_sendspin_always_on()

    assert core.audio_service.source is None
    assert "could not start audio: no audio backend" in caplog.text


@patch.object(
    audio_devices,
    "input_devices",
    return_value={0: "SENDSPIN: living-room"},
)
def test_config_update_audio_reconciles_always_on(_mock_devices):
    ledfx = fake_ledfx(
        {
            "audio": {
                "audio_device": 0,
                "audio_device_name": "",
            },
            "melbanks": {},
            "wled_preferences": {},
            "sendspin_always_on": True,
        }
    )

    with patch.object(
        AudioService, "reconcile_sendspin_always_on"
    ) as reconcile_sendspin_always_on:
        ledfx.settings.update({"audio": {"audio_device": 0}})

    reconcile_sendspin_always_on.assert_called_once_with()
