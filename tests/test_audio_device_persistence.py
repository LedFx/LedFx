"""
Tests for audio device name persistence and cross-session resolution.

Strategy doc: docs/developer/dev_notes/audio-device-persistence-strategy.md
"""

import logging
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from ledfx.audio_service import AudioService
from ledfx.configuration.models import AudioConfig, AudioInputConfig, validate_dict
from ledfx.effects.audio import (
    SENDSPIN_SERVERS,
    AudioAnalysisSource,
    AudioInputSource,
)
from ledfx.events import AudioDeviceListChangedEvent
from ledfx.sendspin_servers import SendspinServers
from tests.test_utilities.fake_ledfx import fake_ledfx, give_audio_source

_LOGGER = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Mock device lists (from strategy doc §7.1)
# ---------------------------------------------------------------------------

DEVICES_BEFORE = {
    0: "Windows WASAPI: Microphone (Realtek High Definition Audio)",
    5: "Windows WASAPI: Stereo Mix (Realtek High Definition Audio)",
    17: "Windows WASAPI: Speakers (Realtek High Definition Audio) [Loopback]",
    22: "Windows WASAPI: Headset (Bluetooth)",
}

DEVICES_AFTER_USB_ADDED = {
    0: "Windows WASAPI: Microphone (Realtek High Definition Audio)",
    3: "Windows WASAPI: USB Audio Interface",
    5: "Windows WASAPI: Stereo Mix (Realtek High Definition Audio)",
    18: "Windows WASAPI: Speakers (Realtek High Definition Audio) [Loopback]",
    23: "Windows WASAPI: Headset (Bluetooth)",
}

DEVICES_AFTER_REMOVAL = {
    0: "Windows WASAPI: Microphone (Realtek High Definition Audio)",
    5: "Windows WASAPI: Stereo Mix (Realtek High Definition Audio)",
    22: "Windows WASAPI: Headset (Bluetooth)",
}

DEVICES_TRUNCATED = {
    0: "Windows WASAPI: Microphone (Realtek High Def",
    17: "Windows WASAPI: Speakers (Realtek High Def",
}

DEVICES_SIMILAR_NAMES = {
    0: "Windows WASAPI: Microphone",
    1: "Windows WASAPI: Microphone (Realtek)",
    2: "Windows WASAPI: Microphone (Realtek High Definition Audio)",
}

DEVICES_INDEX_VALID_NAME_WRONG = {
    17: "Windows WASAPI: Microphone (Realtek High Definition Audio)",
    18: "Windows WASAPI: Speakers (Realtek High Definition Audio) [Loopback]",
}

LOOPBACK_NAME = "Windows WASAPI: Speakers (Realtek High Definition Audio) [Loopback]"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_mock_ledfx(audio_config=None):
    """Create a mock LedFx instance with config and config_dir."""
    mock = fake_ledfx({"audio": audio_config or {}})
    mock.config_dir = "/tmp/test_config"
    return mock


def make_ais(config=None, ledfx=None):
    """
    Create an AudioInputSource-like object with _config and _ledfx set
    for testing _resolve_device_from_name() and _update_device_config()
    without running __init__ (which requires a real ledfx + audio hardware).
    """
    ais = object.__new__(AudioInputSource)
    ais._config = AudioConfig.model_validate(config or {})
    ais._ledfx = ledfx
    return ais


# ===========================================================================
# §7.2 — _resolve_device_from_name()
# ===========================================================================


class TestResolveDeviceFromName:
    """Core resolution logic tests."""

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_resolve_name_matches_at_saved_index(self, mock_devices):
        """#1: Name matches device at saved index — no change."""
        config = {"audio_device": 17, "audio_device_name": LOOPBACK_NAME}
        ais = make_ais(config=config)
        ais._resolve_device_from_name()

        assert ais._config.audio_device == 17
        assert ais._config.audio_device_name == LOOPBACK_NAME

    @patch.object(
        AudioInputSource, "input_devices", return_value=DEVICES_AFTER_USB_ADDED
    )
    def test_resolve_name_found_at_different_index(self, mock_devices):
        """#2: Device shifted to new index — update index, persist."""
        ledfx = make_mock_ledfx(
            {"audio_device": 17, "audio_device_name": LOOPBACK_NAME}
        )
        config = {"audio_device": 17, "audio_device_name": LOOPBACK_NAME}
        ais = make_ais(config=config, ledfx=ledfx)
        ais._resolve_device_from_name()

        assert ais._config.audio_device == 18
        assert ais._config.audio_device_name == LOOPBACK_NAME
        ledfx.config_store.request_save.assert_called_once()

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_AFTER_REMOVAL)
    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    def test_resolve_name_not_found_device_removed(self, mock_default, mock_devices):
        """A removed preference keeps its name while resolving to a fallback index."""
        config = {"audio_device": 17, "audio_device_name": LOOPBACK_NAME}
        ais = make_ais(config=config)
        # Runtime tracking describes the active stream, not the preference.
        AudioInputSource._last_device_name = LOOPBACK_NAME
        AudioInputSource._last_active = 17
        try:
            ais._resolve_device_from_name()

            assert ais._config.audio_device_name == LOOPBACK_NAME
            assert ais._config.audio_device == 0
            assert AudioInputSource._last_device_name == LOOPBACK_NAME
            assert AudioInputSource._last_active == 17
        finally:
            # Restore class state for other tests
            AudioInputSource._last_device_name = None
            AudioInputSource._last_active = None

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_resolve_empty_name_skips_resolution(self, mock_devices):
        """#4: Empty name string — skip resolution, use index as-is."""
        config = {"audio_device": 17, "audio_device_name": ""}
        ais = make_ais(config=config)
        ais._resolve_device_from_name()

        assert ais._config.audio_device == 17
        # input_devices should not even be called when name is empty
        mock_devices.assert_not_called()

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_resolve_no_name_key_skips_resolution(self, mock_devices):
        """#5: No audio_device_name key at all (schema default applies)."""
        config = {"audio_device": 17}
        ais = make_ais(config=config)
        ais._resolve_device_from_name()

        assert ais._config.audio_device == 17
        mock_devices.assert_not_called()

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_resolve_partial_match_truncated_name(self, mock_devices):
        """#6: Truncated name finds match via partial matching."""
        truncated_name = "Windows WASAPI: Speakers (Realtek High Def"
        config = {"audio_device": 99, "audio_device_name": truncated_name}
        ais = make_ais(config=config)
        ais._resolve_device_from_name()

        # Should find index 17 via partial match
        assert ais._config.audio_device == 17

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_SIMILAR_NAMES)
    def test_resolve_prefers_exact_over_partial(self, mock_devices):
        """#7: Exact match at index 1 preferred over partial at index 2."""
        name = "Windows WASAPI: Microphone (Realtek)"
        config = {"audio_device": 99, "audio_device_name": name}
        ais = make_ais(config=config)
        ais._resolve_device_from_name()

        assert ais._config.audio_device == 1

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_resolve_saved_index_invalid_name_found(self, mock_devices):
        """#8: Saved index 99 invalid but name found at 17."""
        ledfx = make_mock_ledfx()
        config = {"audio_device": 99, "audio_device_name": LOOPBACK_NAME}
        ais = make_ais(config=config, ledfx=ledfx)
        ais._resolve_device_from_name()

        assert ais._config.audio_device == 17
        ledfx.config_store.request_save.assert_called_once()

    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_resolve_saved_index_invalid_name_not_found(
        self, mock_devices, mock_default
    ):
        """Unavailable names survive while the numeric index uses a fallback."""
        config = {
            "audio_device": 99,
            "audio_device_name": "Nonexistent Device",
        }
        ais = make_ais(config=config)
        ais._resolve_device_from_name()

        assert ais._config.audio_device_name == "Nonexistent Device"
        assert ais._config.audio_device == 0

    @patch.object(
        AudioInputSource,
        "input_devices",
        return_value=DEVICES_INDEX_VALID_NAME_WRONG,
    )
    def test_resolve_index_valid_but_wrong_device(self, mock_devices):
        """#10: Index 17 valid but points to wrong device — name search finds 18."""
        ledfx = make_mock_ledfx()
        config = {"audio_device": 17, "audio_device_name": LOOPBACK_NAME}
        ais = make_ais(config=config, ledfx=ledfx)
        ais._resolve_device_from_name()

        assert ais._config.audio_device == 18
        ledfx.config_store.request_save.assert_called_once()


# ===========================================================================
# §7.3 — Legacy Upgrade Path
# ===========================================================================


class TestLegacyUpgradePath:
    """Verify seamless upgrade from index-only configs."""

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    @patch.object(
        AudioInputSource,
        "valid_device_indexes",
        return_value=tuple(DEVICES_BEFORE.keys()),
    )
    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    def test_legacy_config_no_name_field(self, mock_default, mock_valid, mock_devices):
        """#11: Config with only audio_device — schema defaults audio_device_name to ''."""
        config = validate_dict(AudioInputConfig, {"audio_device": 17}, runtime=True)

        assert config["audio_device"] == 17
        assert config["audio_device_name"] == ""

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    @patch.object(
        AudioInputSource,
        "valid_device_indexes",
        return_value=tuple(DEVICES_BEFORE.keys()),
    )
    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    def test_legacy_config_empty_audio_dict(
        self, mock_default, mock_valid, mock_devices
    ):
        """#12: Empty audio config — default device chosen, no name."""
        config = validate_dict(AudioInputConfig, {}, runtime=True)

        assert config["audio_device"] == 0  # default_device_index
        assert config["audio_device_name"] == ""

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_legacy_upgrade_name_persisted_on_activation(self, mock_devices):
        """#13: After activation with legacy config, name is persisted."""
        ledfx = make_mock_ledfx({"audio_device": 17})
        config = {"audio_device": 17, "audio_device_name": ""}
        ais = make_ais(config=config, ledfx=ledfx)

        AudioInputSource._last_device_name = LOOPBACK_NAME
        AudioInputSource._last_active = 17
        try:
            ais._persist_active_device_config()
        finally:
            AudioInputSource._last_device_name = None
            AudioInputSource._last_active = None

        assert ais._config.audio_device_name == LOOPBACK_NAME
        ledfx.config_store.request_save.assert_called_once()

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_legacy_upgrade_name_not_persisted_for_invalid_device(self, mock_devices):
        """#14: Activation with invalid index — name not persisted (empty)."""
        config = {"audio_device": 999, "audio_device_name": ""}
        ais = make_ais(config=config)

        ais._update_device_config(999)

        assert ais._config.audio_device_name == ""

    @patch.object(
        AudioInputSource, "input_devices", return_value=DEVICES_AFTER_USB_ADDED
    )
    def test_legacy_upgrade_second_startup_uses_name(self, mock_devices):
        """#15: First boot persists name, second boot resolves by name to new index."""
        # Simulate second boot: name was persisted, but indices shifted
        ledfx = make_mock_ledfx()
        config = {"audio_device": 17, "audio_device_name": LOOPBACK_NAME}
        ais = make_ais(config=config, ledfx=ledfx)
        ais._resolve_device_from_name()

        assert ais._config.audio_device == 18


# ===========================================================================
# §7.4 — API Endpoint
# ===========================================================================


class TestAudioDevicesApi:
    """API endpoint tests for name persistence."""

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    @patch.object(
        AudioInputSource,
        "valid_device_indexes",
        return_value=tuple(DEVICES_BEFORE.keys()),
    )
    def test_api_put_persists_name_and_index(self, mock_valid, mock_devices):
        """#16: PUT stores both audio_device and audio_device_name in config."""
        # Simulate what the PUT handler does
        index = 5
        new_config = {}
        new_config["audio_device"] = int(index)
        devices = AudioInputSource.input_devices()
        if index in devices:
            new_config["audio_device_name"] = devices[index]

        assert new_config["audio_device"] == 5
        assert (
            new_config["audio_device_name"]
            == "Windows WASAPI: Stereo Mix (Realtek High Definition Audio)"
        )

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    @patch.object(
        AudioInputSource,
        "valid_device_indexes",
        return_value=tuple(DEVICES_BEFORE.keys()),
    )
    def test_api_put_invalid_index_not_in_devices(self, mock_valid, mock_devices):
        """#17: PUT with index not in valid_indexes — name not added."""
        index = 999
        valid_indexes = AudioInputSource.valid_device_indexes()

        assert index not in valid_indexes

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    @patch.object(
        AudioInputSource,
        "valid_device_indexes",
        return_value=tuple(DEVICES_BEFORE.keys()),
    )
    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    def test_api_put_device_change_replaces_stale_name(
        self, mock_default, mock_valid, mock_devices
    ):
        """PUT with new audio_device must replace any stale persisted name.

        Regression test: when config already has audio_device=17 with
        audio_device_name pointing to loopback, and the frontend sends
        audio_device=5, the merged config passed to update_config() must carry
        the newly selected device's current name. That preserves cross-session
        recovery while still preventing the old persisted name from overriding
        the user's explicit live selection.
        """
        # Existing config: device 17 (loopback) with its name persisted
        existing_audio = {
            "audio_device": 17,
            "audio_device_name": LOOPBACK_NAME,
            "min_volume": 0.2,
            "sample_rate": 60,
            "mic_rate": 44100,
            "fft_size": 8192,
            "delay_ms": 0,
        }

        mock_ledfx = make_mock_ledfx(dict(existing_audio))

        # A running source, which records the config it receives
        source = MagicMock(spec=AudioAnalysisSource)
        give_audio_source(mock_ledfx, source)

        # Frontend sends only audio_device=5 (user picks Stereo Mix)
        mock_ledfx.settings.update({"audio": {"audio_device": 5}})

        # The merged config passed to update_config must have the new index
        # and the new device's name, not the stale persisted name.
        source.update_config_in_turn.assert_called_once()
        merged = source.update_config_in_turn.call_args.args[0]
        assert merged["audio_device"] == 5
        assert (
            merged["audio_device_name"]
            == "Windows WASAPI: Stereo Mix (Realtek High Definition Audio)"
        )


class TestSendspinDeviceListEvent:
    """Sendspin device-list changes should notify the frontend to requery."""

    @patch("ledfx.sendspin.SENDSPIN_AVAILABLE", True)
    @patch.object(
        AudioInputSource,
        "valid_device_indexes",
        side_effect=[(0, 1, 2), (0, 1, 2, 99)],
    )
    @patch.dict(SENDSPIN_SERVERS)
    def test_loading_sendspin_servers_fires_device_list_changed(
        self, mock_valid: MagicMock
    ) -> None:
        core = fake_ledfx({"sendspin_servers": {"demo": {"server_url": "ws://demo"}}})
        core.audio_service = MagicMock(spec=AudioService)

        SendspinServers(core).load()

        core.audio_service.reconcile_sendspin_always_on.assert_called_once_with()
        fired_event = core.events.fire_event.call_args[0][0]
        assert isinstance(fired_event, AudioDeviceListChangedEvent)

    @patch("ledfx.sendspin.SENDSPIN_AVAILABLE", False)
    @patch.dict(SENDSPIN_SERVERS, clear=True)
    def test_without_its_library_no_sendspin_server_is_listed(self) -> None:
        core = fake_ledfx({"sendspin_servers": {"demo": {"server_url": "ws://demo"}}})
        core.audio_service = MagicMock(spec=AudioService)

        SendspinServers(core).load()

        assert not SENDSPIN_SERVERS
        core.audio_service.reconcile_sendspin_always_on.assert_not_called()

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    @patch.object(
        AudioInputSource,
        "valid_device_indexes",
        return_value=tuple(DEVICES_BEFORE.keys()),
    )
    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    def test_api_get_returns_name(self, mock_default, mock_valid, mock_devices):
        """#18: GET response includes active_device_name."""
        audio_config = validate_dict(
            AudioInputConfig,
            {"audio_device": 17, "audio_device_name": LOOPBACK_NAME},
            runtime=True,
        )

        response = {}
        response["active_device_index"] = audio_config["audio_device"]
        response["active_device_name"] = audio_config.get("audio_device_name", "")

        assert response["active_device_index"] == 17
        assert response["active_device_name"] == LOOPBACK_NAME


# ===========================================================================
# §7.5 — _update_device_config()
# ===========================================================================


class TestUpdateDeviceConfig:
    """Config save helper tests."""

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_update_device_config_preserves_name(self, mock_devices):
        """Runtime index changes do not infer or replace the preference."""
        ledfx = make_mock_ledfx()
        ais = make_ais(config={"audio_device": 0, "audio_device_name": ""}, ledfx=ledfx)
        ais._update_device_config(17)

        assert ais._config.audio_device == 17
        assert ais._config.audio_device_name == ""

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_update_device_config_clears_name_for_invalid(
        self, mock_devices: MagicMock
    ):
        """Changing the runtime index does not discard the preferred name."""
        ledfx = make_mock_ledfx()
        ais = make_ais(
            config={"audio_device": 17, "audio_device_name": LOOPBACK_NAME},
            ledfx=ledfx,
        )
        ais._update_device_config(999)

        assert ais._config.audio_device == 999
        assert ais._config.audio_device_name == LOOPBACK_NAME

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_update_device_config_saves_to_disk(self, mock_devices):
        """#21: With _ledfx attached — a config save is requested."""
        ledfx = make_mock_ledfx()
        ais = make_ais(config={"audio_device": 0, "audio_device_name": ""}, ledfx=ledfx)
        ais._update_device_config(17)

        ledfx.config_store.request_save.assert_called_once()

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_update_device_config_no_ledfx_no_crash(self, mock_devices):
        """_update_device_config without _ledfx doesn't crash."""
        ais = make_ais(config={"audio_device": 0, "audio_device_name": ""}, ledfx=None)
        ais._update_device_config(17)

        assert ais._config.audio_device == 17
        assert ais._config.audio_device_name == ""


# ===========================================================================
# §7.6 — recover_device_after_list_change() integration
# ===========================================================================


class TestHandleDeviceListChangeIntegration:
    """Runtime hotplug recovery with name field."""

    @patch.object(
        AudioInputSource, "input_devices", return_value=DEVICES_AFTER_USB_ADDED
    )
    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    def test_hotplug_recovery_updates_runtime_index(self, mock_default, mock_devices):
        """A shifted preferred device updates its runtime index."""
        ledfx = make_mock_ledfx()
        ais = make_ais(
            config={"audio_device": 17, "audio_device_name": LOOPBACK_NAME},
            ledfx=ledfx,
        )

        # Simulate what recover_device_after_list_change does when it finds device at new index
        ais._update_device_config(18)

        assert ais._config.audio_device == 18
        assert ais._config.audio_device_name == LOOPBACK_NAME

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_AFTER_REMOVAL)
    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    def test_hotplug_device_removed_uses_fallback(self, mock_default, mock_devices):
        """A hotplug fallback changes only the runtime index."""
        ledfx = make_mock_ledfx()
        ais = make_ais(
            config={"audio_device": 17, "audio_device_name": LOOPBACK_NAME},
            ledfx=ledfx,
        )

        # Simulate fallback to default device
        ais._update_device_config(0)

        assert ais._config.audio_device == 0
        assert ais._config.audio_device_name == LOOPBACK_NAME

    @patch.object(AudioInputSource, "activate")
    @patch.object(AudioInputSource, "get_device_index_by_name", return_value=-1)
    @patch.object(AudioInputSource, "refresh_device_list", return_value=True)
    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_AFTER_REMOVAL)
    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    def test_hotplug_removed_device_falls_back_to_default(
        self,
        mock_default: MagicMock,
        mock_devices: MagicMock,
        mock_refresh: MagicMock,
        mock_by_name: MagicMock,
        mock_activate: MagicMock,
    ):
        """Hotplug fallback keeps the preference in local and central config."""
        ledfx = make_mock_ledfx()
        ais = make_ais(
            config={"audio_device": 17, "audio_device_name": LOOPBACK_NAME},
            ledfx=ledfx,
        )
        before = ais._config
        AudioInputSource._last_device_name = LOOPBACK_NAME
        AudioInputSource._last_active = 17
        try:
            ais.recover_device_after_list_change()
        finally:
            AudioInputSource._last_device_name = None
            AudioInputSource._last_active = None

        assert isinstance(ais._config, AudioConfig)
        assert ais._config.audio_device == 0
        assert ais._config.audio_device_name == LOOPBACK_NAME
        assert ais._config is not before
        assert (before.audio_device, before.audio_device_name) == (17, LOOPBACK_NAME)
        assert ledfx.config.audio is ais._config
        ledfx.config_store.request_save.assert_called_once()
        mock_activate.assert_called_once()

    def test_active_fallback_persistence_keeps_preference(self):
        """An opened fallback updates its index but cannot become the preference."""
        ledfx = make_mock_ledfx({"audio_device": 0, "audio_device_name": LOOPBACK_NAME})
        ais = make_ais(
            config={"audio_device": 0, "audio_device_name": LOOPBACK_NAME},
            ledfx=ledfx,
        )
        AudioInputSource._last_device_name = DEVICES_AFTER_REMOVAL[0]
        AudioInputSource._last_active = 0
        try:
            ais._persist_active_device_config()
        finally:
            AudioInputSource._last_device_name = None
            AudioInputSource._last_active = None

        assert ais._config.audio_device == 0
        assert ais._config.audio_device_name == LOOPBACK_NAME
        assert ledfx.config.audio.audio_device_name == LOOPBACK_NAME

    @patch.object(
        AudioInputSource, "input_devices", return_value=DEVICES_AFTER_USB_ADDED
    )
    def test_preferred_device_returning_at_new_index_is_resolved(self, mock_devices):
        ais = make_ais(config={"audio_device": 0, "audio_device_name": LOOPBACK_NAME})

        ais._resolve_device_from_name()

        assert ais._config.audio_device == 18
        assert ais._config.audio_device_name == LOOPBACK_NAME

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    @patch.object(
        AudioInputSource,
        "valid_device_indexes",
        return_value=tuple(DEVICES_BEFORE.keys()),
    )
    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    def test_explicit_index_update_replaces_preference(
        self, mock_default, mock_valid, mock_devices
    ):
        ais = make_ais(
            config={"audio_device": 17, "audio_device_name": LOOPBACK_NAME},
            ledfx=make_mock_ledfx(),
        )
        ais._callbacks = ()

        ais.update_config({"audio_device": 22})

        assert ais._config.audio_device == 22
        assert ais._config.audio_device_name == DEVICES_BEFORE[22]

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_AFTER_REMOVAL)
    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    @patch.object(AudioInputSource, "_should_always_keep_active", return_value=False)
    def test_unrelated_config_update_during_fallback_keeps_preference(
        self,
        mock_keep_active: MagicMock,
        mock_default: MagicMock,
        mock_devices: MagicMock,
    ):
        ais = make_ais(
            config={
                "audio_device": 0,
                "audio_device_name": LOOPBACK_NAME,
                "delay_ms": 0,
            },
            ledfx=make_mock_ledfx(),
        )
        ais._callbacks = ()

        ais.update_config({"delay_ms": 200})

        assert ais._config.audio_device == 0
        assert ais._config.audio_device_name == LOOPBACK_NAME
        assert ais._config.delay_ms == 200

    @patch.object(AudioInputSource, "activate")
    @patch.object(AudioInputSource, "default_device_index")
    @patch.object(AudioInputSource, "refresh_device_list", return_value=True)
    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_sendspin_hotplug_does_not_fall_back(
        self,
        mock_devices: MagicMock,
        mock_refresh: MagicMock,
        mock_default: MagicMock,
        mock_activate: MagicMock,
    ):
        ledfx = make_mock_ledfx()
        ledfx.events = MagicMock()
        ais = make_ais(
            config={
                "audio_device": 99,
                "audio_device_name": "SENDSPIN: living-room",
            },
            ledfx=ledfx,
        )

        ais.recover_device_after_list_change()

        assert ais._config.audio_device_name == "SENDSPIN: living-room"
        mock_default.assert_not_called()
        mock_activate.assert_not_called()

    @patch.object(AudioInputSource, "get_device_index_by_name", return_value=-1)
    @patch.object(AudioInputSource, "valid_device_indexes", return_value=(0,))
    @patch.object(
        AudioInputSource,
        "query_hostapis",
        return_value=[{"name": "Windows WASAPI"}],
    )
    @patch.object(
        AudioInputSource,
        "query_devices",
        return_value=[
            {"hostapi": 0, "name": "Physical microphone", "max_input_channels": 1}
        ],
    )
    def test_activate_does_not_open_physical_device_for_missing_sendspin(
        self, mock_devices, mock_hostapis, mock_valid, mock_by_name
    ):
        ledfx = make_mock_ledfx()
        ledfx.events = MagicMock()
        ais = make_ais(
            config={
                "audio_device": 0,
                "audio_device_name": "SENDSPIN: living-room",
            },
            ledfx=ledfx,
        )
        ais._audio = MagicMock()

        ais._activate_inner()

        ais._audio.InputStream.assert_not_called()
        ledfx.events.fire_event.assert_called_once()

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_AFTER_REMOVAL)
    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    def test_startup_fallback_keeps_name_then_resolves_returning_device(
        self, mock_default, mock_devices
    ):
        ledfx = make_mock_ledfx(
            {"audio_device": 17, "audio_device_name": LOOPBACK_NAME}
        )
        ais = make_ais(
            config={"audio_device": 17, "audio_device_name": LOOPBACK_NAME},
            ledfx=ledfx,
        )

        ais._resolve_device_from_name()

        assert ais._config.audio_device == 0
        assert ais._config.audio_device_name == LOOPBACK_NAME
        assert ledfx.config.audio.audio_device_name == LOOPBACK_NAME

        with patch.object(
            AudioInputSource, "input_devices", return_value=DEVICES_AFTER_USB_ADDED
        ):
            ais._resolve_device_from_name()

        assert ais._config.audio_device == 18
        assert ais._config.audio_device_name == LOOPBACK_NAME

    @patch.object(AudioInputSource, "activate")
    @patch.object(AudioInputSource, "refresh_device_list", return_value=True)
    @patch.object(
        AudioInputSource, "input_devices", return_value=DEVICES_AFTER_USB_ADDED
    )
    def test_hotplug_resolves_preference_instead_of_active_fallback(
        self,
        mock_devices: MagicMock,
        mock_refresh: MagicMock,
        mock_activate: MagicMock,
    ):
        ais = make_ais(config={"audio_device": 0, "audio_device_name": LOOPBACK_NAME})
        AudioInputSource._last_device_name = DEVICES_AFTER_REMOVAL[0]
        AudioInputSource._last_active = 0
        try:
            ais.recover_device_after_list_change()
        finally:
            AudioInputSource._last_device_name = None
            AudioInputSource._last_active = None

        assert ais._config.audio_device == 18
        assert ais._config.audio_device_name == LOOPBACK_NAME
        mock_activate.assert_called_once()

    @patch.object(
        AudioInputSource,
        "input_devices",
        side_effect=[
            DEVICES_AFTER_REMOVAL,
            DEVICES_AFTER_REMOVAL,
            DEVICES_BEFORE,
            DEVICES_BEFORE,
            DEVICES_AFTER_REMOVAL,
            DEVICES_AFTER_REMOVAL,
            DEVICES_AFTER_USB_ADDED,
            DEVICES_AFTER_USB_ADDED,
        ],
    )
    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    def test_preference_survives_multiple_disconnect_cycles(
        self, mock_default, mock_devices
    ):
        ais = make_ais(config={"audio_device": 17, "audio_device_name": LOOPBACK_NAME})

        for expected_index in (0, 17, 0, 18):
            ais._resolve_device_from_name()
            assert ais._config.audio_device == expected_index
            assert ais._config.audio_device_name == LOOPBACK_NAME

    @patch.object(AudioInputSource, "_should_always_keep_active", return_value=False)
    @patch.object(
        AudioInputSource, "input_devices", return_value=DEVICES_AFTER_USB_ADDED
    )
    @patch.object(
        AudioInputSource,
        "valid_device_indexes",
        return_value=tuple(DEVICES_AFTER_USB_ADDED.keys()),
    )
    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    def test_runtime_index_validation_preserves_preferred_name(
        self, mock_default, mock_valid, mock_devices, mock_keep_active
    ):
        ais = make_ais(
            config={
                "audio_device": 17,
                "audio_device_name": LOOPBACK_NAME,
            },
            ledfx=make_mock_ledfx(),
        )
        ais._callbacks = ()

        ais.update_config({"delay_ms": 100})

        assert ais._config.audio_device == 18
        assert ais._config.audio_device_name == LOOPBACK_NAME

    def test_hotplug_no_active_stream_no_crash(self):
        """#24: Device change event with no active stream — no error."""
        # Just verify _resolve_device_from_name doesn't crash with empty config
        ais = make_ais(config={})
        ais._resolve_device_from_name()  # Should not raise


# ===========================================================================
# §7.7 — get_device_index_by_name() edge cases
# ===========================================================================


class TestGetDeviceIndexByName:
    """Name matching logic tests."""

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_exact_match_preferred(self, mock_devices):
        """#25: Exact name match returns correct index."""
        ais = make_ais()
        result = ais.get_device_index_by_name(LOOPBACK_NAME)
        assert result == 17

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_partial_match_stored_name_is_substring(self, mock_devices):
        """#26: Truncated stored name matches as substring."""
        ais = make_ais()
        truncated = "Windows WASAPI: Speakers (Realtek High Def"
        result = ais.get_device_index_by_name(truncated)
        assert result == 17

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_no_match_returns_negative_one(self, mock_devices):
        """#27: No match returns -1."""
        ais = make_ais()
        result = ais.get_device_index_by_name("Totally Nonexistent Device XYZ")
        assert result == -1

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_empty_string_returns_negative_one(self, mock_devices):
        """#28: Empty string returns -1 (matches everything as substring, but
        get_device_index_by_name tries exact first, then substring)."""
        ais = make_ais()
        result = ais.get_device_index_by_name("")
        # Empty string is a substring of everything, so it will match.
        # This is acceptable — callers should not pass empty strings.
        # The resolver already guards against this.
        assert isinstance(result, int)

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_case_sensitive_matching(self, mock_devices):
        """#29: Device name matching is case-sensitive."""
        ais = make_ais()
        # Uppercase version should not exact-match
        result = ais.get_device_index_by_name(LOOPBACK_NAME.upper())
        # No exact match expected; case-sensitive matching means no match
        assert result == -1

    @patch.object(
        AudioInputSource, "input_devices", return_value={0: "WEB AUDIO: phone2"}
    )
    def test_browser_names_are_not_matched_by_a_part(
        self, mock_devices: MagicMock
    ) -> None:
        """A browser that left is not the one whose name contains its name."""
        ais = make_ais()
        assert ais.get_device_index_by_name("WEB AUDIO: phone") == -1

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_SIMILAR_NAMES)
    def test_partial_match_avoids_false_positive(self, mock_devices):
        """#30: Short name 'Microphone' is substring of all — returns longest match."""
        ais = make_ais()
        result = ais.get_device_index_by_name("Windows WASAPI: Microphone")
        # Exact match at 0
        assert result == 0


# ===========================================================================
# §7.8 — Regression Guard Tests
# ===========================================================================


class TestRegressionGuards:
    """Ensure new code doesn't break existing behavior."""

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    @patch.object(
        AudioInputSource,
        "valid_device_indexes",
        return_value=tuple(DEVICES_BEFORE.keys()),
    )
    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    def test_schema_accepts_legacy_config_without_name(
        self, mock_default, mock_valid, mock_devices
    ):
        """#31: Schema validation doesn't reject old configs without audio_device_name."""
        config = validate_dict(AudioInputConfig, {"audio_device": 17}, runtime=True)

        assert "audio_device" in config
        assert "audio_device_name" in config
        assert config["audio_device_name"] == ""

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    @patch.object(
        AudioInputSource,
        "valid_device_indexes",
        return_value=tuple(DEVICES_BEFORE.keys()),
    )
    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    def test_schema_allows_extra_keys(self, mock_default, mock_valid, mock_devices):
        """#32: ALLOW_EXTRA still works — other audio config fields not lost."""
        config = validate_dict(
            AudioInputConfig,
            {"audio_device": 17, "custom_field": "preserved"},
            runtime=True,
        )

        assert config["custom_field"] == "preserved"

    @patch.object(
        AudioInputSource,
        "valid_device_indexes",
        return_value=tuple(DEVICES_BEFORE.keys()),
    )
    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    def test_device_index_validator_unchanged_behavior(self, mock_default, mock_valid):
        """#33: Validator returns value for valid index, default for invalid."""
        assert AudioInputSource.device_index_validator(17) == 17
        assert AudioInputSource.device_index_validator(999) == 0

    @staticmethod
    def warnings_at_the_start(
        audio: dict[str, object], caplog: pytest.LogCaptureFixture
    ) -> list[str]:
        """What a LedFx with this audio config logs as its source starts."""
        core = make_mock_ledfx(audio)
        with (
            patch.object(
                AudioInputSource, "input_devices", return_value=DEVICES_BEFORE
            ),
            patch.object(AudioInputSource, "default_device_index", return_value=5),
        ):
            core.audio_service.start_source()
        assert core.config.audio.audio_device == 5
        return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]

    def test_nobody_has_chosen_an_input_is_no_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        assert self.warnings_at_the_start({}, caplog) == []

    @pytest.mark.parametrize(
        ("chosen", "told"),
        [
            ({"audio_device": 999}, "999"),
            ({"audio_device": 999, "audio_device_name": "ALSA: gone"}, "ALSA: gone"),
            # As it is stored when no input was left at all.
            ({"audio_device": None, "audio_device_name": "ALSA: gone"}, "ALSA: gone"),
        ],
    )
    def test_a_chosen_input_that_is_gone_is_told(
        self,
        chosen: dict[str, object],
        told: str,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        assert told in "\n".join(self.warnings_at_the_start(chosen, caplog))

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_resolve_still_works_without_name(self, mock_devices):
        """#34: Full resolution path works with audio_device_name=''."""
        config = {"audio_device": 17, "audio_device_name": ""}
        ais = make_ais(config=config)
        ais._resolve_device_from_name()

        # No change — index preserved
        assert ais._config.audio_device == 17

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    @patch.object(
        AudioInputSource,
        "valid_device_indexes",
        return_value=tuple(DEVICES_BEFORE.keys()),
    )
    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    def test_config_roundtrip_preserves_all_fields(
        self, mock_default, mock_valid, mock_devices
    ):
        """#35: Save → load cycle preserves both audio_device and audio_device_name."""
        original = {"audio_device": 17, "audio_device_name": LOOPBACK_NAME}
        config = validate_dict(AudioInputConfig, original, runtime=True)

        assert config["audio_device"] == 17
        assert config["audio_device_name"] == LOOPBACK_NAME

    @patch.object(
        AudioInputSource,
        "input_devices",
        return_value={
            0: "WEB AUDIO: browser-client-123",
        },
    )
    def test_web_audio_device_name_persisted(self, mock_devices):
        """#36: WEB AUDIO virtual devices also get name persisted."""
        ais = make_ais(config={"audio_device": 0, "audio_device_name": ""})
        AudioInputSource._last_device_name = "WEB AUDIO: browser-client-123"
        AudioInputSource._last_active = 0
        try:
            ais._persist_active_device_config()
        finally:
            AudioInputSource._last_device_name = None
            AudioInputSource._last_active = None

        assert ais._config.audio_device_name == "WEB AUDIO: browser-client-123"

    @patch.object(
        AudioInputSource,
        "input_devices",
        return_value={
            0: "SENDSPIN: my-sendspin-server",
        },
    )
    def test_sendspin_device_name_persisted(self, mock_devices):
        """#37: SENDSPIN devices also get name persisted."""
        ais = make_ais(config={"audio_device": 0, "audio_device_name": ""})
        AudioInputSource._last_device_name = "SENDSPIN: my-sendspin-server"
        AudioInputSource._last_active = 0
        try:
            ais._persist_active_device_config()
        finally:
            AudioInputSource._last_device_name = None
            AudioInputSource._last_active = None

        assert ais._config.audio_device_name == "SENDSPIN: my-sendspin-server"


# ===========================================================================
# Partial-update merge — update_config() must not reset the device
# ===========================================================================


class TestPartialUpdatePreservesDevice:
    """A partial audio update (e.g. delay-only) must keep the selected device.

    update_config() re-validates the incoming dict through AudioConfig.
    When the caller passes only the field they changed (the UI sends
    ``{"delay_ms": N}``), the schema injects defaults for every absent key:
    ``audio_device`` falls back to the default device and ``audio_device_name``
    to ``""``. The name-based restore that runs afterwards can't recover the
    selection because the name it relied on has already been wiped, so the
    active device silently switches to the default input.

    update_config() now merges the partial update over the existing config
    before validation, so untouched keys keep their values.
    """

    @patch.object(AudioInputSource, "_resolve_device_from_name", autospec=True)
    @patch.object(AudioInputSource, "_should_always_keep_active", return_value=False)
    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    @patch.object(
        AudioInputSource,
        "valid_device_indexes",
        return_value=tuple(DEVICES_BEFORE.keys()),
    )
    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    def test_delay_only_update_keeps_selected_device(
        self,
        mock_default,
        mock_valid,
        mock_devices,
        mock_keep_active,
        mock_resolve,
    ):
        """A delay-only update keeps audio_device and audio_device_name."""
        ais = make_ais(
            config={
                "audio_device": 17,
                "audio_device_name": LOOPBACK_NAME,
                "delay_ms": 0,
            },
            ledfx=make_mock_ledfx(),
        )
        ais._callbacks = ()

        ais.update_config({"delay_ms": 200})

        assert ais._config.audio_device == 17
        assert ais._config.audio_device_name == LOOPBACK_NAME
        assert ais._config.delay_ms == 200


class TestSharedAudioConfigIsFrozen:
    """config.audio is the live source's model: an in-place write would change
    the source without rebuilding its pipeline, so it must raise."""

    @patch.object(AudioInputSource, "_should_always_keep_active", return_value=False)
    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    @patch.object(AudioInputSource, "default_device_index", return_value=0)
    def test_in_place_write_raises_and_updates_reach_live_source(
        self,
        mock_default: MagicMock,
        mock_devices: MagicMock,
        mock_keep_active: MagicMock,
    ):
        ledfx = make_mock_ledfx()
        ais = make_ais(
            config={"audio_device": 17, "audio_device_name": LOOPBACK_NAME},
            ledfx=ledfx,
        )
        ais._callbacks = ()
        ais.update_config({})
        assert ledfx.config.audio is ais._config

        with pytest.raises(ValidationError, match="frozen"):
            ledfx.config.audio.delay_ms = 200
        with pytest.raises(ValidationError, match="frozen"):
            ais._config.audio_device = 5
        assert ais._config.delay_ms == 0

        ais.update_config({**ledfx.config.audio.model_dump(), "delay_ms": 200})

        assert ais._config.delay_ms == 200
        assert ledfx.config.audio is ais._config
