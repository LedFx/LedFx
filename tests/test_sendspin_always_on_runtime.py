"""Runtime behavior tests for Sendspin always-on startup paths."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from ledfx.api.config import ConfigEndpoint
from ledfx.configuration.models import AudioConfig, LedFxConfig
from ledfx.core import LedFxCore
from ledfx.effects.audio import AudioInputSource
from ledfx.sendspin.config import eager_start
from tests.test_utilities.fake_ledfx import fake_ledfx


class _CoreWithAudio(LedFxCore):
    audio: MagicMock | None


def test_sendspin_always_on_default_true():
    assert LedFxConfig().sendspin_always_on is True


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
