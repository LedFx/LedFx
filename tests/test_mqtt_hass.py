"""Tests for the MQTT Home Assistant integration."""

import asyncio
import json
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import ledfx.integrations.mqtt_hass as hass_module
from ledfx.errors import SafeMode
from ledfx.events import EffectSetEvent
from ledfx.integrations.mqtt_hass import MQTT_HASS


def _integration(effects: dict[str, object]) -> MQTT_HASS:
    integration = MQTT_HASS.__new__(MQTT_HASS)
    integration._active = False  # Integration.__del__ reads it
    integration._pending_republish = None
    integration._pending_state = None
    integration._deleted = False
    integration._command_subscriptions = set()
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
    integration._listeners = []
    client = MagicMock()
    client.subscribe.return_value = (0, 1)
    integration._handle_connect(client, 0)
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
    integration._client = MagicMock()
    integration._ledfx.scenes.activate.side_effect = SafeMode("read-only")
    msg = SimpleNamespace(topic="ha/select/ledfxsceneselect/set", payload=b"party")
    integration._config = SimpleNamespace(topic="ha")

    with caplog.at_level(logging.DEBUG):
        integration._handle_message(msg)

    integration._ledfx.scenes.activate.assert_called_once_with("party")
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("safe mode" in r.getMessage() for r in caplog.records)


def test_connect_subscribes_to_the_home_assistant_status_topic() -> None:
    integration = _integration({})
    integration._listeners = []
    client = MagicMock()
    client.subscribe.return_value = (0, 1)

    integration._handle_connect(client, 0)

    subscribed = [call.args[0] for call in client.subscribe.call_args_list]
    assert "ledfx/status" in subscribed


@pytest.fixture
def birth_integration(monkeypatch: pytest.MonkeyPatch) -> MQTT_HASS:
    monkeypatch.setattr(
        hass_module.AudioInputSource,
        "input_devices",
        staticmethod(lambda: {0: "Mic"}),
    )
    integration = _integration({})
    integration._active = True
    integration._ledfx.config.audio.audio_device = 0
    integration._ledfx.scenes._scenes = {"party": SimpleNamespace()}
    integration._ledfx.scenes.is_active.return_value = True
    return integration


def test_an_online_birth_message_republishes_discovery_and_state(
    birth_integration: MQTT_HASS,
) -> None:
    client = MagicMock()
    client.subscribe.return_value = (0, 1)
    birth_integration._client = client

    birth_integration._handle_message(
        SimpleNamespace(topic="ledfx/status", payload=b"online")
    )

    # The republish is scheduled after a short random delay, as Home
    # Assistant's MQTT guide recommends, not sent immediately.
    client.publish.assert_not_called()
    delay, callback, scheduled_client = (
        birth_integration._ledfx.loop.call_later.call_args.args
    )
    assert 0 <= delay <= 10
    callback(scheduled_client)

    published = [(call.args[0], call.args[1]) for call in client.publish.call_args_list]
    topics = [topic for topic, _payload in published]
    # Discovery configs, so Home Assistant recreates the entities
    assert "ledfx/select/ledfxsceneselect/config" in topics
    assert "ledfx/switch/ledfxplay/config" in topics
    # Current state, including the scene selector
    assert ("ledfx/select/ledfxsceneselect/state", "party") in published
    assert "ledfx/switch/ledfxplay/state" in topics
    assert "ledfx/sensor/ledfxpixelsensor/state" in topics

    # The state is scheduled a second time a few seconds later: Home
    # Assistant may still be subscribing when the first copy arrives,
    # and the messages are not retained.
    delay, callback, scheduled_client = (
        birth_integration._ledfx.loop.call_later.call_args.args
    )
    assert delay == 5
    assert callback == birth_integration._publish_state_after_republish
    callback(scheduled_client)

    published = [(call.args[0], call.args[1]) for call in client.publish.call_args_list]
    assert published.count(("ledfx/select/ledfxsceneselect/state", "party")) == 2
    assert [t for t, _p in published].count("ledfx/select/ledfxsceneselect/config") == 1


def test_publish_state_survives_a_missing_audio_device(
    birth_integration: MQTT_HASS,
) -> None:
    # The configured device is gone (unplugged, or its index shifted):
    # indexing the device map raised KeyError here, which cut the state
    # publish short before the pixel sensor and the virtuals.
    birth_integration._ledfx.config.audio.audio_device = 99
    client = MagicMock()

    birth_integration.publish_state(client)

    published = [(call.args[0], call.args[1]) for call in client.publish.call_args_list]
    topics = [topic for topic, _payload in published]
    assert ("ledfx/select/ledfxaudio/state", "") in published
    assert "ledfx/sensor/ledfxpixelsensor/state" in topics
    assert "ledfx/switch/ledfxplay/state" in topics


def test_a_republish_does_not_subscribe_again(
    birth_integration: MQTT_HASS,
) -> None:
    birth_integration._listeners = []
    client = MagicMock()
    client.subscribe.return_value = (0, 1)
    birth_integration._client = client

    # The connection subscribes to every command topic once.
    birth_integration._handle_connect(client, 0)
    assert client.subscribe.call_args_list
    client.reset_mock()

    birth_integration._handle_message(
        SimpleNamespace(topic="ledfx/status", payload=b"online")
    )
    _delay, callback, scheduled_client = (
        birth_integration._ledfx.loop.call_later.call_args.args
    )
    callback(scheduled_client)

    # The republish subscribes to nothing again: re-subscribing to the
    # status topic would make the broker resend a retained "online" and
    # loop, and re-subscribing to a command topic would make it resend
    # any retained command, which the dispatcher would execute again as
    # a fresh command.
    client.subscribe.assert_not_called()


def test_a_republish_subscribes_only_to_virtuals_created_since_connect(
    birth_integration: MQTT_HASS,
) -> None:
    birth_integration._listeners = []
    strip = SimpleNamespace(
        id="strip",
        active=False,
        config=SimpleNamespace(name="Strip", icon_name="mdi:led-strip"),
    )
    birth_integration._ledfx.virtuals.values.return_value = [strip]
    birth_integration._ledfx.effects = MagicMock()
    birth_integration._ledfx.effects.classes.return_value.keys.return_value = [
        "rainbow"
    ]
    client = MagicMock()
    client.subscribe.return_value = (0, 1)
    birth_integration._client = client

    birth_integration._handle_connect(client, 0)
    client.reset_mock()

    # A virtual created while the connection stays up: the next
    # republish publishes its config, and it must subscribe to just
    # that virtual's command topic, or the light shows up in Home
    # Assistant but ignores commands until the next reconnect.
    desk = SimpleNamespace(
        id="desk",
        active=False,
        config=SimpleNamespace(name="Desk", icon_name="mdi:led-strip"),
    )
    birth_integration._ledfx.virtuals.values.return_value = [strip, desk]

    birth_integration.publish_discovery(client)

    subscribed = [call.args[0] for call in client.subscribe.call_args_list]
    assert subscribed == ["ledfx/light/desk/set"]


def test_connect_subscribes_to_the_command_topics() -> None:
    integration = _integration({})
    integration._listeners = []
    strip = SimpleNamespace(
        id="strip",
        active=False,
        config=SimpleNamespace(name="Strip", icon_name="mdi:led-strip"),
    )
    gap = SimpleNamespace(
        id="gap1",
        active=False,
        config=SimpleNamespace(name="gap-1", icon_name="mdi:led-strip"),
    )
    integration._ledfx.virtuals.values.return_value = [strip, gap]
    integration._ledfx.effects = MagicMock()
    integration._ledfx.effects.classes.return_value.keys.return_value = ["rainbow"]
    client = MagicMock()
    client.subscribe.return_value = (0, 1)

    integration._handle_connect(client, 0)

    subscribed = [call.args[0] for call in client.subscribe.call_args_list]
    assert "ledfx/sensor/ledfxpixelsensor/set" in subscribed
    assert "ledfx/select/ledfxsceneselect/set" in subscribed
    assert "ledfx/select/ledfxaudio/set" in subscribed
    assert "ledfx/select/ledfxtransitiontype/set" in subscribed
    assert "ledfx/number/ledfxtransitiontime/set" in subscribed
    assert "ledfx/switch/ledfxplay/set" in subscribed
    assert "ledfx/light/strip/set" in subscribed
    # Gap virtuals get no Home Assistant light, so no subscription either.
    assert "ledfx/light/gap1/set" not in subscribed


def test_on_delete_cancels_a_pending_republish(
    birth_integration: MQTT_HASS, monkeypatch: pytest.MonkeyPatch
) -> None:
    def uniform(_low: float, _high: float) -> float:
        return 0.05

    monkeypatch.setattr(hass_module, "random", SimpleNamespace(uniform=uniform))
    loop = asyncio.new_event_loop()
    birth_integration._ledfx.loop = loop
    no_virtuals: list[object] = []
    birth_integration._ledfx.virtuals.values.return_value = no_virtuals
    client = MagicMock()
    client.subscribe.return_value = (0, 1)
    birth_integration._client = client
    try:
        birth_integration._handle_message(
            SimpleNamespace(topic="ledfx/status", payload=b"online")
        )
        assert birth_integration._pending_republish is not None

        loop.run_until_complete(birth_integration.on_delete())
        assert birth_integration._pending_republish is None

        client.reset_mock()
        loop.run_until_complete(asyncio.sleep(0.2))
        # The scheduled republish was cancelled, so it never fires and
        # cannot recreate the entities on_delete just removed.
        client.publish.assert_not_called()
    finally:
        loop.close()


def test_a_birth_message_after_on_delete_republishes_nothing(
    birth_integration: MQTT_HASS,
) -> None:
    client = MagicMock()
    client.subscribe.return_value = (0, 1)
    birth_integration._client = client
    no_virtuals: list[object] = []
    birth_integration._ledfx.virtuals.values.return_value = no_virtuals

    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(birth_integration.on_delete())
    finally:
        loop.close()
    client.reset_mock()

    # The client is never disconnected on delete, so a later birth
    # message still arrives here; it must not schedule a republish.
    birth_integration._handle_message(
        SimpleNamespace(topic="ledfx/status", payload=b"online")
    )
    birth_integration._ledfx.loop.call_later.assert_not_called()
    client.publish.assert_not_called()

    # And a republish timer that somehow survived the delete must not
    # publish either: the entities are gone for good.
    birth_integration._republish_for_home_assistant(client)
    client.publish.assert_not_called()


def test_a_birth_message_while_deactivated_republishes_nothing(
    birth_integration: MQTT_HASS,
) -> None:
    client = MagicMock()
    client.subscribe.return_value = (0, 1)
    birth_integration._client = client
    # The user turned the integration off. It has no disconnect(), so
    # the client stays connected and a later birth message still
    # arrives here; it must not schedule a republish, or Home
    # Assistant would show the entities again.
    birth_integration._active = False

    birth_integration._handle_message(
        SimpleNamespace(topic="ledfx/status", payload=b"online")
    )
    birth_integration._ledfx.loop.call_later.assert_not_called()
    client.publish.assert_not_called()

    # And a republish scheduled before the integration was turned off
    # must not publish when it fires either.
    birth_integration._republish_for_home_assistant(client)
    client.publish.assert_not_called()


def test_a_second_birth_message_replaces_the_pending_republish(
    birth_integration: MQTT_HASS, monkeypatch: pytest.MonkeyPatch
) -> None:
    def uniform(_low: float, _high: float) -> float:
        return 0.05

    monkeypatch.setattr(hass_module, "random", SimpleNamespace(uniform=uniform))
    loop = asyncio.new_event_loop()
    birth_integration._ledfx.loop = loop
    no_virtuals: list[object] = []
    birth_integration._ledfx.virtuals.values.return_value = no_virtuals
    client = MagicMock()
    client.subscribe.return_value = (0, 1)
    birth_integration._client = client
    try:
        birth_integration._handle_message(
            SimpleNamespace(topic="ledfx/status", payload=b"online")
        )
        first = birth_integration._pending_republish
        assert first is not None

        birth_integration._handle_message(
            SimpleNamespace(topic="ledfx/status", payload=b"online")
        )
        # Only the newest schedule survives: two quick Home Assistant
        # restarts become one republish, not two.
        assert first.cancelled()
        assert birth_integration._pending_republish is not first

        loop.run_until_complete(asyncio.sleep(0.2))
        published = [call.args[0] for call in client.publish.call_args_list]
        assert published.count("ledfx/select/ledfxsceneselect/config") == 1
    finally:
        loop.close()


def test_on_delete_cancels_the_pending_state_followup(
    birth_integration: MQTT_HASS,
) -> None:
    loop = asyncio.new_event_loop()
    birth_integration._ledfx.loop = loop
    no_virtuals: list[object] = []
    birth_integration._ledfx.virtuals.values.return_value = no_virtuals
    client = MagicMock()
    client.subscribe.return_value = (0, 1)
    birth_integration._client = client
    try:
        # A republish that already ran leaves the delayed second state
        # publish pending; on_delete must cancel that too.
        birth_integration._republish_for_home_assistant(client)
        assert birth_integration._pending_state is not None

        loop.run_until_complete(birth_integration.on_delete())
        assert birth_integration._pending_state is None

        client.reset_mock()
        loop.run_until_complete(asyncio.sleep(0.2))
        # The follow-up was cancelled, so nothing is published after
        # the delete. (Its 5 s delay outlasts this window either way;
        # the cancelled handle above is the real assertion.)
        client.publish.assert_not_called()
    finally:
        loop.close()


def test_the_state_followup_does_not_publish_after_deactivation(
    birth_integration: MQTT_HASS,
) -> None:
    client = MagicMock()
    client.subscribe.return_value = (0, 1)
    birth_integration._client = client

    # A republish runs while the integration is on, and schedules the
    # delayed second state publish a few seconds later.
    birth_integration._republish_for_home_assistant(client)
    delay, callback, scheduled_client = (
        birth_integration._ledfx.loop.call_later.call_args.args
    )
    assert delay == 5

    # The user turns the integration off inside that window. Nothing
    # cancels the timer on deactivate, so when it fires it must check
    # again and publish nothing.
    birth_integration._active = False
    client.reset_mock()
    callback(scheduled_client)

    client.publish.assert_not_called()


def test_an_offline_birth_message_republishes_nothing(
    birth_integration: MQTT_HASS,
) -> None:
    client = MagicMock()
    client.subscribe.return_value = (0, 1)
    birth_integration._client = client

    birth_integration._handle_message(
        SimpleNamespace(topic="ledfx/status", payload=b"offline")
    )

    birth_integration._ledfx.loop.call_later.assert_not_called()
    client.publish.assert_not_called()
