"""Runtime behavior tests for Sendspin always-on startup paths."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from ledfx.api.audio_devices import AudioDevicesEndpoint
from ledfx.api.config import ConfigEndpoint
from ledfx.configuration.models import AudioConfig, LedFxConfig
from ledfx.core import LedFxCore
from ledfx.effects.audio import AudioAnalysisSource, AudioInputSource
from ledfx.sendspin.config import eager_start
from tests.test_utilities.fake_ledfx import fake_ledfx


class _CoreWithAudio(LedFxCore):
    audio: MagicMock | None


def test_sendspin_always_on_default_true():
    assert LedFxConfig().sendspin_always_on is True


async def test_core_restart_closes_always_on_stream(monkeypatch: pytest.MonkeyPatch):
    source = object.__new__(AudioAnalysisSource)
    source._ledfx = fake_ledfx(
        {"audio": {"audio_device": 0, "audio_device_name": "SENDSPIN: music"}}
    )
    source._config = source._ledfx.config.audio
    monkeypatch.setattr(source, "_callbacks", [])
    timer = MagicMock()
    source._timer = timer
    stream = MagicMock()
    monkeypatch.setattr(AudioInputSource, "_stream", stream)
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", True)

    core = object.__new__(LedFxCore)
    core.audio = source
    core.loop = MagicMock()
    core.events = MagicMock()
    core.preview_sampler = MagicMock()
    core.audio_device_monitor = None
    core._smtc_now_playing = None
    core._mpris_now_playing = None
    core.http = MagicMock(stop=AsyncMock())
    core.devices = MagicMock(async_shutdown_devices=AsyncMock())
    core.thread_executor = MagicMock()
    core.exit_code = None
    core.config_store = MagicMock()

    assert source._should_always_keep_active()
    assert await core.async_stop(4) == 4
    assert core.exit_code == 4
    timer.cancel.assert_called_once_with()
    stream.stop.assert_called_once_with()
    stream.close.assert_called_once_with()
    assert AudioInputSource._stream is None
    assert not AudioInputSource._audio_stream_active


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
    monkeypatch.setattr("ledfx.effects.audio.SENDSPIN_ONLY", only)
    monkeypatch.setattr("ledfx.effects.audio.sd", None)
    monkeypatch.setattr("ledfx.effects.audio.WEB_AUDIO_CLIENTS", set())
    monkeypatch.setattr("ledfx.effects.audio.SENDSPIN_AVAILABLE", True)
    monkeypatch.setattr(
        "ledfx.effects.audio.SENDSPIN_SERVERS", {"music-room": {}, "other": {}}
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


def test_saved_local_input_is_not_a_sendspin_selection(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("ledfx.effects.audio.SENDSPIN_ONLY", True)
    monkeypatch.setattr("ledfx.effects.audio.sd", None)
    monkeypatch.setattr("ledfx.effects.audio.SENDSPIN_AVAILABLE", True)
    monkeypatch.setattr("ledfx.effects.audio.SENDSPIN_SERVERS", {"test": {}})
    core = fake_ledfx({"audio": {"audio_device": 0, "audio_device_name": "ALSA: Mic"}})
    core.audio = None
    assert AudioInputSource.input_devices() == {0: "SENDSPIN: test"}
    with patch("ledfx.effects.audio.AudioAnalysisSource") as create:
        eager_start(core)
        create.assert_not_called()
        source = object.__new__(AudioInputSource)
        source._ledfx = core
        source._config = core.config.audio
        assert not source._should_always_keep_active()
        core.config.audio = AudioConfig(audio_device=0, audio_device_name="")
        source._config = core.config.audio
        assert not source._should_always_keep_active()
        eager_start(core)
        create.assert_not_called()
        core.config.audio = AudioConfig(
            audio_device=0, audio_device_name="SENDSPIN: test"
        )
        eager_start(core)
        create.assert_called_once()


def test_audio_should_keep_active_for_sendspin_name_even_if_index_invalid():
    ais = object.__new__(AudioInputSource)
    ais._ledfx = SimpleNamespace(config=fake_ledfx({"sendspin_always_on": True}).config)
    ais._config = AudioConfig(
        audio_device=999, audio_device_name="SENDSPIN: living-room"
    )

    assert ais._should_always_keep_active() is True


def test_handle_base_configuration_update_reconciles_when_enabled():
    core = object.__new__(_CoreWithAudio)
    core.audio = None
    core.config_store = fake_ledfx({"sendspin_always_on": True}).config_store
    core.reconcile_sendspin_always_on_runtime = MagicMock()

    with patch("ledfx.core.sendspin_eager_start"):
        LedFxCore.handle_base_configuration_update(
            core, SimpleNamespace(config={"sendspin_always_on": True})
        )

    core.reconcile_sendspin_always_on_runtime.assert_called_once_with(
        "base_config_update"
    )


def test_eager_start_reuses_existing_audio_instance():
    ledfx = SimpleNamespace(
        config=fake_ledfx(
            {
                "sendspin_always_on": True,
                "audio": {
                    "audio_device": 0,
                    "audio_device_name": "SENDSPIN: living-room",
                },
            }
        ).config,
        audio=MagicMock(),
    )

    with (
        patch(
            "ledfx.effects.audio.AudioInputSource.query_devices",
            return_value=({},),
        ),
        patch(
            "ledfx.effects.audio.AudioInputSource.query_hostapis",
            return_value=({},),
        ),
    ):
        eager_start(ledfx)

    ledfx.audio.update_config.assert_called_once_with(ledfx.config.audio.model_dump())


def test_reconcile_sendspin_always_on_runtime_deactivates_when_disabled():
    core = object.__new__(_CoreWithAudio)
    core.config_store = fake_ledfx({"sendspin_always_on": False}).config_store
    core.audio = MagicMock()

    with patch("ledfx.core.sendspin_eager_start") as mock_eager_start:
        LedFxCore.reconcile_sendspin_always_on_runtime(core, "unit_test")

    mock_eager_start.assert_not_called()
    core.audio.check_and_deactivate.assert_called_once_with()


@patch.object(
    AudioInputSource,
    "input_devices",
    return_value={0: "SENDSPIN: living-room"},
)
def test_config_update_audio_triggers_core_sendspin_reconcile(_mock_devices):
    ledfx = SimpleNamespace(
        config=fake_ledfx(
            {
                "audio": {
                    "audio_device": 0,
                    "audio_device_name": "",
                },
                "melbanks": {},
                "wled_preferences": {},
                "sendspin_always_on": True,
            }
        ).config,
        audio=None,
        reconcile_sendspin_always_on_runtime=MagicMock(),
        events=SimpleNamespace(fire_event=MagicMock()),
    )

    endpoint = object.__new__(ConfigEndpoint)
    endpoint._ledfx = ledfx

    endpoint.apply_patch({"audio": {"audio_device": 0}})

    ledfx.reconcile_sendspin_always_on_runtime.assert_called_once_with(
        "audio_config_updated"
    )
