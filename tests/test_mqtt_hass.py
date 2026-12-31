"""Tests for the MQTT Home Assistant integration."""

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from ledfx import audio_devices
from ledfx.effects.audio import AudioAnalysisSource
from ledfx.errors import SafeMode
from ledfx.events import Event, GlobalPauseEvent, Resource, ResourceChangedEvent
from ledfx.integrations.mqtt_hass import MQTT_HASS, SWITCHES
from ledfx.virtuals import VirtualManager
from tests.test_utilities.fake_ledfx import fake_ledfx, give_audio_source
from tests.test_utilities.logged import logged
from tests.test_utilities.mqtt_message import mqtt_message

HASS_LOGGER = "ledfx.integrations.mqtt_hass"


def _integration() -> MQTT_HASS:
    config = MQTT_HASS.Config(name="HA", topic="ledfx")
    return MQTT_HASS(MagicMock(), config, False, None)


@pytest.mark.parametrize("publish", ["publish_virtual_config", "publish_light_state"])
def test_virtual_listeners_ignore_a_virtual_deleted_since(publish: str) -> None:
    integration = _integration()
    integration._ledfx.virtuals.get.return_value = None
    client = MagicMock()

    getattr(integration, publish)("gone", client)

    client.publish.assert_not_called()


def test_the_pause_listener_ignores_a_virtual_deleted_since() -> None:
    from ledfx.events import Event

    integration = _integration()
    integration._ledfx.virtuals.get.return_value = None
    integration._ledfx.scenes.names.return_value = list[str]()  # published as JSON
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
    integration = _integration()
    integration._ledfx.scenes.id_of_name.return_value = None
    integration._ledfx.scenes.id_of_typed.return_value = None
    integration._ledfx.scenes.activate.side_effect = SafeMode("read-only")
    msg = mqtt_message("ha/select/ledfxsceneselect/set", b"party")
    integration._config = SimpleNamespace(topic="ha")

    with caplog.at_level(logging.DEBUG):
        integration._handle_message(MagicMock(), msg)

    integration._ledfx.scenes.activate.assert_called_once_with("party")
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    [_incoming, refused] = logged(caplog, HASS_LOGGER, logging.DEBUG)
    assert "party" in refused.getMessage()


def _playing_integration() -> tuple[MQTT_HASS, MagicMock]:
    """An integration whose virtuals are not paused. The manager is a stand-in
    with the VirtualManager class's surface: only its public paused property gives
    the answer; its private _paused reads as a Mock, which is truthy."""
    integration = _integration()
    integration._config = SimpleNamespace(topic="ha")
    integration._ledfx.virtuals = MagicMock(spec=VirtualManager)
    integration._ledfx.virtuals.paused = False
    client = MagicMock()
    return integration, client


def _switch_play(paused: bool, payload: bytes) -> tuple[bool, MagicMock, MagicMock]:
    """Send payload to the switch ledfxplay while the lights are paused or not.
    Whether they are paused then, the client, and the manager's set_paused."""
    integration, client = _playing_integration()
    virtuals = integration._ledfx.virtuals
    virtuals.paused = paused

    def set_paused(value: bool) -> bool:
        virtuals.paused = value
        return value

    virtuals.set_paused.side_effect = set_paused
    integration._handle_message(
        client, mqtt_message("ha/switch/ledfxplay/set", payload)
    )
    return virtuals.paused, client, virtuals.set_paused


@pytest.mark.parametrize("paused", [True, False])
@pytest.mark.parametrize("payload", [b"ON", b"OFF", b'"ON"', b'"OFF"'])
def test_the_play_switch_does_what_it_is_told(paused: bool, payload: bytes) -> None:
    """ON plays and OFF pauses, however often it is sent. Home Assistant sends the
    bare word."""
    off = b"OFF" in payload
    paused_now, client, set_paused = _switch_play(paused, payload)

    assert paused_now is off
    assert set_paused.call_count == (paused != off)
    # Also when nothing changed, so that Home Assistant shows what is so.
    client.publish.assert_called_once_with(
        "ha/switch/ledfxplay/state", "OFF" if off else "ON", retain=True
    )


def test_a_command_arrives_with_a_slash_in_the_discovery_prefix() -> None:
    integration, client = _playing_integration()
    integration._config = SimpleNamespace(topic="home/ha")

    integration._handle_message(
        client, mqtt_message("home/ha/switch/ledfxplay/set", b"OFF")
    )

    integration._ledfx.virtuals.set_paused.assert_called_once_with(True)
    client.publish.assert_called_once_with(
        "home/ha/switch/ledfxplay/state", "OFF", retain=True
    )


@pytest.mark.parametrize("prefix", ["ha", "home/ha"])
def test_a_command_for_an_id_with_a_slash_is_for_that_light(prefix: str) -> None:
    integration, client = _playing_integration()
    integration._config = SimpleNamespace(topic=prefix)

    integration._handle_message(
        client, mqtt_message(f"{prefix}/light/hall/lamp/set", b'{"state": "on"}')
    )

    integration._ledfx.virtuals.set_active.assert_called_once_with("hall/lamp", True)


@pytest.mark.parametrize("payload", [b"", b"toggle", b"null", b"[1]"])
def test_the_play_switch_ignores_what_it_does_not_know(
    payload: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    paused_now, _client, set_paused = _switch_play(False, payload)

    assert paused_now is False
    set_paused.assert_not_called()
    (warning,) = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert SWITCHES["ledfxplay"] in warning.getMessage()


@pytest.mark.parametrize("were_off", [True, False])
@pytest.mark.parametrize("payload", [b"ON", b"OFF", b'"ON"', b'"OFF"'])
def test_the_lights_switch_does_what_it_is_told(were_off: bool, payload: bytes) -> None:
    integration, client = _playing_integration()
    devices = integration._ledfx.devices
    devices.lights_off = were_off

    def set_lights_off(off: bool) -> None:
        devices.lights_off = off

    devices.set_lights_off.side_effect = set_lights_off
    integration._handle_message(
        client, mqtt_message("ha/switch/ledfxlights/set", payload)
    )

    off = b"OFF" in payload
    assert devices.lights_off is off
    client.publish.assert_called_once_with(
        "ha/switch/ledfxlights/state", "OFF" if off else "ON", retain=True
    )


@pytest.mark.parametrize("payload", [b"", b"toggle", b"null", b"[1]"])
def test_the_lights_switch_ignores_what_it_does_not_know(
    payload: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    integration, client = _playing_integration()
    integration._handle_message(
        client, mqtt_message("ha/switch/ledfxlights/set", payload)
    )
    integration._ledfx.devices.set_lights_off.assert_not_called()
    (warning,) = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert SWITCHES["ledfxlights"] in warning.getMessage()


def test_home_assistant_hears_that_somebody_turned_the_lights_off() -> None:
    integration, client = _playing_integration()
    integration._ledfx.scenes.names.return_value = list[str]()  # published as JSON
    integration._ledfx.scenes.last_activated.return_value = None
    integration._handle_connect(client)
    listener = next(
        call.args[0]
        for call in integration._ledfx.events.add_listener.call_args_list
        if call.args[1] == Event.RESOURCE_CHANGED
    )
    client.reset_mock()

    integration._ledfx.devices.lights_off = True
    listener(ResourceChangedEvent(Resource.SYSTEM, None))

    client.publish.assert_called_once_with(
        "ha/switch/ledfxlights/state", "OFF", retain=True
    )


@pytest.mark.parametrize(
    "topic",
    [
        "ha/switch/ledfxplay/set",
        "ha/select/ledfxsceneselect/set",
        "ha/light/strip/set",
    ],
)
def test_a_payload_that_is_no_text_changes_nothing(
    topic: str, caplog: pytest.LogCaptureFixture
) -> None:
    integration, client = _playing_integration()
    integration._handle_message(client, mqtt_message(topic, b"\xff\xfe"))
    ledfx = integration._ledfx
    assert ledfx.virtuals.method_calls == []
    ledfx.scenes.activate.assert_not_called()
    client.publish.assert_not_called()
    (warning,) = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert topic in warning.getMessage()


@pytest.mark.parametrize(
    ("payload", "text"),
    [
        (b"\xef\xbb\xbfParty", "Party"),
        (b'\xef\xbb\xbf{"state":"on"}', '{"state":"on"}'),
        (b"\x00a\x00b\x00", "\x00a\x00b\x00"),
    ],
)
def test_text_with_a_mark_or_zeros_in_it_is_text(
    payload: bytes, text: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Some programs begin UTF-8 with a byte order mark. Bytes with zeros, given to
    json.loads, look like UTF-16 to it."""
    integration, _client = _playing_integration()
    scenes = integration._ledfx.scenes
    scenes.id_of_name.return_value = "scn-1"
    integration._handle_message(
        MagicMock(), mqtt_message("ha/select/ledfxsceneselect/set", payload)
    )
    scenes.id_of_name.assert_called_once_with(text)
    scenes.activate.assert_called_once_with("scn-1")
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


@pytest.mark.parametrize(
    "payload", [b"1" * 5000, b"[" * 200_000], ids=["digits", "nested lists"]
)
@pytest.mark.usefixtures("collects_no_garbage")
def test_json_that_python_refuses_is_text(payload: bytes) -> None:
    """A number with too many digits, and lists nested too deep."""
    integration, client = _playing_integration()
    scenes = integration._ledfx.scenes
    scenes.id_of_name.return_value = None
    scenes.id_of_typed.return_value = None
    integration._handle_message(
        client, mqtt_message("ha/select/ledfxsceneselect/set", payload)
    )
    scenes.activate.assert_called_once_with(payload.decode())


def test_the_global_pause_listener_reports_the_pause() -> None:
    integration, client = _playing_integration()
    integration._ledfx.scenes.names.return_value = list[str]()  # published as JSON
    integration._ledfx.scenes.last_activated.return_value = None
    integration._handle_connect(client)
    listener = next(
        call.args[0]
        for call in integration._ledfx.events.add_listener.call_args_list
        if call.args[1] == Event.GLOBAL_PAUSE
    )
    client.reset_mock()

    listener(GlobalPauseEvent(paused=False))

    client.publish.assert_called_once_with(
        "ha/switch/ledfxplay/state", "ON", retain=True
    )


# ---- the audio device selector (select/ledfxaudio) ----

INPUT_DEVICES = {0: "ALSA: mic", 1: "ALSA: loopback", 2: "WEB AUDIO: phone"}


def _audio_selector(ledfx: MagicMock) -> MQTT_HASS:
    """An integration over ledfx, whose audio selector gets messages."""
    integration = _integration()
    integration._ledfx = ledfx
    integration._config = SimpleNamespace(topic="ha")
    return integration


def _choose_audio_device(integration: MQTT_HASS, name: str) -> None:
    msg = mqtt_message("ha/select/ledfxaudio/set", name.encode())
    with patch.object(audio_devices, "input_devices", return_value=INPUT_DEVICES):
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


def _connected_client(
    ledfx: MagicMock, inputs: dict[int, str] = INPUT_DEVICES
) -> MagicMock:
    """The client the integration published its states through."""
    ledfx.scenes.names.return_value = list[str]()  # published as JSON
    client = MagicMock()
    with patch.object(audio_devices, "input_devices", return_value=inputs):
        _audio_selector(ledfx)._handle_connect(client)
    return client


def test_the_audio_selector_state_is_the_configured_device() -> None:
    client = _connected_client(fake_ledfx({"audio": {"audio_device": 2}}))

    client.publish.assert_any_call(
        "ha/select/ledfxaudio/state", "WEB AUDIO: phone", retain=True
    )


@pytest.mark.parametrize("audio_device", [None, 7], ids=["none-set", "not-an-input"])
def test_the_audio_selector_state_is_none_without_an_input_device(
    audio_device: int | None,
) -> None:
    """HA's MQTT select reads the payload "None" as no option selected."""
    ledfx = fake_ledfx({"audio": {"audio_device": audio_device}})

    client = _connected_client(ledfx)

    client.publish.assert_any_call("ha/select/ledfxaudio/state", "None", retain=True)


@pytest.mark.parametrize(
    ("chosen", "state"),
    [("SENDSPIN: den", "SENDSPIN: den"), ("SENDSPIN: kitchen", "None")],
    ids=["moved", "removed"],
)
def test_the_audio_selector_goes_by_the_name_of_a_server(
    chosen: str, state: str
) -> None:
    """A server before it, or the chosen one itself, was removed: attic has its
    index now."""
    inputs = {0: "ALSA: mic", 1: "SENDSPIN: den", 2: "SENDSPIN: attic"}
    audio = {"audio_device": 2, "audio_device_name": chosen}

    client = _connected_client(fake_ledfx({"audio": audio}), inputs)

    client.publish.assert_any_call("ha/select/ledfxaudio/state", state, retain=True)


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
    ledfx.config_store.error = "read-only"
    source = MagicMock(spec=AudioAnalysisSource)
    give_audio_source(ledfx, source)

    with caplog.at_level(logging.DEBUG):
        _choose_audio_device(_audio_selector(ledfx), "WEB AUDIO: phone")

    assert ledfx.config.audio.audio_device == 0
    source.update_config_in_turn.assert_not_called()
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    # The message, the choice in it and the refusal.
    assert len(logged(caplog, HASS_LOGGER, logging.DEBUG)) == 3


def test_the_audio_selector_stores_the_device_while_no_audio_runs() -> None:
    """It did nothing without a running source; the API's selection stores
    the device for the next source, and so does this one now."""
    ledfx = fake_ledfx({"audio": {"audio_device": 0}})

    _choose_audio_device(_audio_selector(ledfx), "ALSA: loopback")

    assert ledfx.config.audio.audio_device == 1
    assert ledfx.config.audio.audio_device_name == "ALSA: loopback"
    ledfx.config_store.request_save.assert_called_once_with()
