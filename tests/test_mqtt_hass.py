"""Tests for the MQTT Home Assistant integration."""

import json
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from ledfx.effects.audio import AudioAnalysisSource, AudioInputSource
from ledfx.errors import SafeMode
from ledfx.events import EffectSetEvent, Event, GlobalPauseEvent
from ledfx.integrations.mqtt_hass import MQTT_HASS
from ledfx.virtuals import VirtualManager
from tests.test_utilities.fake_ledfx import fake_ledfx, give_audio_source
from tests.test_utilities.mqtt_message import mqtt_message


def _integration(effects: dict[str, object]) -> MQTT_HASS:
    integration = MQTT_HASS.__new__(MQTT_HASS)
    integration._active = False  # Integration.__del__ reads it
    integration._config = SimpleNamespace(topic="ledfx")
    integration._ledfx = MagicMock()
    integration._ledfx.effects = effects
    # By the time the listener runs, a scene change has replaced the
    # virtual's active effect with one that has no colour.
    integration._ledfx.virtuals.get.return_value.active_effect = SimpleNamespace(
        config=SimpleNamespace()
    )
    return integration


def _event() -> EffectSetEvent:
    return EffectSetEvent(
        "Single Color", "singleColor", "strip", "singleColor", True, False
    )


def test_single_color_publishes_the_event_effect_colour() -> None:
    effect = SimpleNamespace(config=SimpleNamespace(color="#ff0000"))
    client = MagicMock()

    _integration({"singleColor": effect}).publish_single_color(client, _event())

    topic, payload = client.publish.call_args.args
    assert topic == "ledfx/light/strip/state"
    assert json.loads(payload) == {
        "state": "on",
        "color": [255, 0, 0],
        "effect": "#ff0000",
    }


@pytest.mark.parametrize(
    "effects",
    [{}, {"singleColor": SimpleNamespace(config=SimpleNamespace())}],
    ids=["effect-gone", "no-color"],
)
def test_single_color_skips_effect_without_colour(effects: dict[str, object]) -> None:
    client = MagicMock()

    _integration(effects).publish_single_color(client, _event())

    client.publish.assert_not_called()


@pytest.mark.parametrize(
    "publish", ["publish_virtual_config", "publish_virtual_paused"]
)
def test_virtual_listeners_ignore_a_virtual_deleted_since(publish: str) -> None:
    integration = _integration({})
    integration._ledfx.virtuals.get.return_value = None
    client = MagicMock()

    getattr(integration, publish)("gone", client)

    client.publish.assert_not_called()


def test_the_pause_listener_ignores_a_virtual_deleted_since() -> None:
    from ledfx.events import Event

    integration = _integration({})
    integration._ledfx.virtuals.get.return_value = None
    integration._ledfx.scenes.names.return_value = list[str]()  # published as JSON
    integration._listeners = []
    integration._ledfx.scenes.last_activated.return_value = None
    client = MagicMock()
    integration._handle_connect(client)
    listener = next(
        call.args[0]
        for call in integration._ledfx.events.add_listener.call_args_list
        if call.args[1] == Event.VIRTUAL_PAUSE
    )
    client.reset_mock()

    listener(SimpleNamespace(virtual_id="gone"))

    client.publish.assert_not_called()


def test_scene_select_in_safe_mode_is_logged_at_debug(
    caplog: pytest.LogCaptureFixture,
) -> None:
    integration = _integration({})
    integration._ledfx.scenes.id_of_name.return_value = None
    integration._ledfx.scenes.activate.side_effect = SafeMode("read-only")
    msg = mqtt_message("ha/select/ledfxsceneselect/set", b"party")
    integration._config = SimpleNamespace(topic="ha")

    with caplog.at_level(logging.DEBUG):
        integration._handle_message(MagicMock(), msg)

    integration._ledfx.scenes.activate.assert_called_once_with("party")
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("safe mode" in r.getMessage() for r in caplog.records)


def _playing_integration() -> tuple[MQTT_HASS, MagicMock]:
    """An integration whose virtuals are not paused. The manager is a stand-in
    with the VirtualManager class's surface: only its public paused property gives
    the answer; its private _paused reads as a Mock, which is truthy."""
    integration = _integration({})
    integration._config = SimpleNamespace(topic="ha")
    integration._ledfx.virtuals = MagicMock(spec=VirtualManager)
    integration._ledfx.virtuals.paused = False
    client = MagicMock()
    return integration, client


def test_the_play_switch_reports_the_global_pause() -> None:
    integration, client = _playing_integration()

    integration._handle_message(
        client, mqtt_message("ha/switch/ledfxplay/set", b'"OFF"')
    )

    integration._ledfx.virtuals.pause_all.assert_called_once_with()
    client.publish.assert_called_once_with("ha/switch/ledfxplay/state", "ON")


def test_the_global_pause_listener_reports_the_pause() -> None:
    integration, client = _playing_integration()
    integration._ledfx.scenes.names.return_value = list[str]()  # published as JSON
    integration._listeners = []
    integration._ledfx.scenes.last_activated.return_value = None
    integration._handle_connect(client)
    listener = next(
        call.args[0]
        for call in integration._ledfx.events.add_listener.call_args_list
        if call.args[1] == Event.GLOBAL_PAUSE
    )
    client.reset_mock()

    listener(GlobalPauseEvent(paused=False))

    client.publish.assert_called_once_with("ha/switch/ledfxplay/state", "ON")


# ---- the audio device selector (select/ledfxaudio) ----

INPUT_DEVICES = {0: "ALSA: mic", 1: "ALSA: loopback", 2: "WEB AUDIO: phone"}


def _audio_selector(ledfx: MagicMock) -> MQTT_HASS:
    """An integration over ledfx, whose audio selector gets messages."""
    integration = _integration({})
    integration._ledfx = ledfx
    integration._config = SimpleNamespace(topic="ha")
    return integration


def _choose_audio_device(integration: MQTT_HASS, name: str) -> None:
    msg = mqtt_message("ha/select/ledfxaudio/set", name.encode())
    with patch.object(AudioInputSource, "input_devices", return_value=INPUT_DEVICES):
        integration._handle_message(MagicMock(), msg)


def test_the_audio_selector_switches_to_the_named_device() -> None:
    ledfx = fake_ledfx({"audio": {"audio_device": 0}})
    source = MagicMock(spec=AudioAnalysisSource)
    give_audio_source(ledfx, source)

    _choose_audio_device(_audio_selector(ledfx), "WEB AUDIO: phone")

    assert ledfx.config.audio.audio_device == 2
    assert ledfx.config.audio.audio_device_name == "WEB AUDIO: phone"
    source.update_config_in_turn.assert_called_once_with(
        ledfx.config.audio.model_dump()
    )
    ledfx.config_store.request_save.assert_called_once_with()


def _home_assistant_initialized(ledfx: MagicMock) -> MagicMock:
    """The client the integration published its state through."""
    client = MagicMock()
    msg = mqtt_message("ledfx/state", b'"HomeAssistant initialized"')
    with patch.object(AudioInputSource, "input_devices", return_value=INPUT_DEVICES):
        _audio_selector(ledfx)._handle_message(client, msg)
    return client


def test_the_audio_selector_state_is_the_configured_device() -> None:
    client = _home_assistant_initialized(fake_ledfx({"audio": {"audio_device": 2}}))

    client.publish.assert_any_call("ha/select/ledfxaudio/state", "WEB AUDIO: phone")


@pytest.mark.parametrize("audio_device", [None, 7], ids=["none-set", "not-an-input"])
def test_the_audio_selector_state_is_none_without_an_input_device(
    audio_device: int | None,
) -> None:
    """HA's MQTT select reads the payload "None" as no option selected."""
    ledfx = fake_ledfx({"audio": {"audio_device": audio_device}})

    client = _home_assistant_initialized(ledfx)

    client.publish.assert_any_call("ha/select/ledfxaudio/state", "None")


def test_the_audio_selector_ignores_a_name_no_device_has() -> None:
    ledfx = fake_ledfx({"audio": {"audio_device": 0}})
    source = MagicMock(spec=AudioAnalysisSource)
    give_audio_source(ledfx, source)

    _choose_audio_device(_audio_selector(ledfx), "ALSA: gone")

    assert ledfx.config.audio.audio_device == 0
    source.update_config_in_turn.assert_not_called()
    ledfx.config_store.request_save.assert_not_called()


def test_the_audio_selector_changes_nothing_in_safe_mode(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """It changed the device in memory, as the API's selection now refuses to."""
    ledfx = fake_ledfx({"audio": {"audio_device": 0}})
    ledfx.config_store.error = "config.json is not valid JSON"
    source = MagicMock(spec=AudioAnalysisSource)
    give_audio_source(ledfx, source)

    with caplog.at_level(logging.DEBUG):
        _choose_audio_device(_audio_selector(ledfx), "WEB AUDIO: phone")

    assert ledfx.config.audio.audio_device == 0
    source.update_config_in_turn.assert_not_called()
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("safe mode" in r.getMessage() for r in caplog.records)


def test_the_audio_selector_stores_the_device_while_no_audio_runs() -> None:
    """It did nothing without a running source; the API's selection stores
    the device for the next source, and so does this one now."""
    ledfx = fake_ledfx({"audio": {"audio_device": 0}})

    _choose_audio_device(_audio_selector(ledfx), "ALSA: loopback")

    assert ledfx.config.audio.audio_device == 1
    assert ledfx.config.audio.audio_device_name == "ALSA: loopback"
    ledfx.config_store.request_save.assert_called_once_with()
