"""Home Assistant starts while LedFx is connected to the broker: it says
"online" on its status topic, and LedFx announces its entities again."""

import asyncio
import json
from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import pytest

import ledfx.integrations.mqtt_hass as hass_module
from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.plugin import PluginConfig
from ledfx.effects.audio import AudioInputSource
from ledfx.integrations.mqtt_hass import MQTT_HASS
from ledfx.virtuals import Virtual
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.mqtt_message import mqtt_message
from tests.test_utilities.virtuals_core import (
    add_virtual,
    cfg,
    deliver_events,
    install_virtuals,
    no_render,
    stop_virtuals,
)


@pytest.fixture(autouse=True)
def no_audio_devices(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(hass_module, "extract_ip", lambda: "127.0.0.1")
    monkeypatch.setattr(Virtual, "thread_function", no_render)
    with patch.object(AudioInputSource, "input_devices", return_value={}):
        yield


def connected(prefix: str) -> tuple[MagicMock, MQTT_HASS, MagicMock]:
    """A core with one virtual, "First", and an integration with this
    discovery prefix, connected through the client returned last."""
    core = fake_ledfx()
    deliver_events(core)
    install_virtuals(core)
    core.scenes.names.return_value = list[str]()  # published as JSON
    core.scenes.last_activated.return_value = None
    add_virtual(core, "first", "First", [["strip", 0, 9, False]])
    config = MQTT_HASS.config_model().model_validate({"name": "HA", "topic": prefix})
    assert isinstance(config, PluginConfig)
    integration = MQTT_HASS(core, config, False, None)
    client = MagicMock()
    integration._handle_connect(client)
    return core, integration, client


def topics_published(client: MagicMock) -> list[str]:
    return [call.args[0] for call in client.publish.call_args_list]


def topics_subscribed(client: MagicMock) -> list[str]:
    return [call.args[0] for call in client.subscribe.call_args_list]


@pytest.mark.parametrize(
    ("prefix", "status_topic"),
    [
        ("homeassistant", "homeassistant/status"),
        ("ha", "homeassistant/status"),
        ("ha", "ha/status"),
    ],
)
async def test_every_entity_is_announced_again(prefix: str, status_topic: str) -> None:
    """Home Assistant's default status topic does not follow its prefix."""
    _core, integration, client = connected(prefix)
    assert status_topic in topics_subscribed(client)
    announcement = topics_published(client)
    assert f"{prefix}/light/first/config" in announcement

    client.reset_mock()
    integration._handle_message(client, mqtt_message(status_topic, b"online"))
    assert topics_published(client) == announcement


async def test_a_virtual_made_since_is_announced_and_can_be_switched() -> None:
    core, integration, client = connected("homeassistant")
    add_virtual(core, "second", "Second", [["strip", 10, 19, False]])

    client.reset_mock()
    integration._handle_message(client, mqtt_message("homeassistant/status", b"online"))
    assert "homeassistant/light/second/config" in topics_published(client)
    assert topics_subscribed(client) == ["homeassistant/light/second/set"]


async def test_a_start_of_home_assistant_subscribes_to_nothing_again() -> None:
    """The broker sends a topic's retained message with each subscription:
    a command kept on the broker would be carried out again at each start
    of Home Assistant."""
    _core, integration, client = connected("homeassistant")
    client.reset_mock()
    integration._handle_message(client, mqtt_message("homeassistant/status", b"online"))
    assert topics_published(client) != []
    assert topics_subscribed(client) == []


async def test_a_new_connection_subscribes_to_everything_again() -> None:
    """The broker forgets a client's subscriptions when it disconnects."""
    _core, integration, client = connected("homeassistant")
    subscribed = topics_subscribed(client)
    assert "homeassistant/switch/ledfxplay/set" in subscribed
    client.reset_mock()
    integration._handle_connect(client)
    assert topics_subscribed(client) == subscribed


async def test_the_broker_keeps_the_states_only() -> None:
    """Home Assistant subscribes to a state a moment after the announcement,
    and gets it then. Entities of a LedFx that is gone are not kept."""
    _core, _integration, client = connected("homeassistant")
    kept: set[str] = set()
    not_kept: set[str] = set()
    for call in client.publish.call_args_list:
        kind = call.args[0].rpartition("/")[2]
        if call.kwargs.get("retain"):
            kept.add(kind)
        else:
            not_kept.add(kind)
    assert kept == {"state", "meta"}
    assert not_kept == {"config"}


def light_states(client: MagicMock) -> list[dict[str, object]]:
    """The states published for the light "first"."""
    return [
        json.loads(call.args[1])
        for call in client.publish.call_args_list
        if call.args[0] == "homeassistant/light/first/state"
    ]


async def test_a_light_comes_back_with_its_colour() -> None:
    core, integration, client = connected("homeassistant")
    first = VirtualIdStr("first")
    core.virtuals.set_effect(first, "singleColor", cfg({"color": "#0000ff"}))
    core.virtuals.set_active(first, False)
    client.reset_mock()
    integration._handle_message(client, mqtt_message("homeassistant/status", b"online"))
    stop_virtuals(core)
    assert light_states(client) == [{"state": "OFF", "color": [0, 0, 255]}]


async def test_a_light_has_a_colour_only_while_single_color_runs() -> None:
    core, _integration, client = connected("homeassistant")
    first = VirtualIdStr("first")
    client.reset_mock()
    core.virtuals.set_effect(first, "singleColor", cfg({"color": "#0000ff"}))
    await asyncio.sleep(0)
    in_blue = light_states(client)[-1]
    core.virtuals.set_effect(first, "rainbow", cfg({}))
    await asyncio.sleep(0)
    in_rainbow = light_states(client)[-1]
    stop_virtuals(core)
    assert in_blue == {"state": "ON", "color": [0, 0, 255]}
    assert in_rainbow == {"state": "ON"}


async def test_a_cleared_effect_takes_the_colour_along() -> None:
    core, _integration, client = connected("homeassistant")
    first = VirtualIdStr("first")
    core.virtuals.set_effect(first, "singleColor", cfg({"color": "#0000ff"}))
    await asyncio.sleep(0)
    client.reset_mock()
    core.virtuals.clear_effect(first)
    await asyncio.sleep(0)
    states = light_states(client)
    stop_virtuals(core)
    assert states != []
    assert "color" not in states[-1]


async def test_home_assistant_can_read_a_state_without_a_colour() -> None:
    """It logs an error for each template that names what isn't there. "None"
    for all three parts says that the light has no colour."""
    _core, _integration, client = connected("homeassistant")
    [announcement] = [
        json.loads(call.args[1])
        for call in client.publish.call_args_list
        if call.args[0] == "homeassistant/light/first/config"
    ]
    for position, part in enumerate(("red", "green", "blue")):
        assert announcement[f"{part}_template"] == (
            f"{{{{ value_json.color[{position}]"
            " if value_json.color is defined else none }}"
        )
    assert "effect_template" not in announcement


async def test_a_deleted_virtual_takes_its_light_along() -> None:
    core, _integration, client = connected("homeassistant")
    client.reset_mock()
    core.virtuals.remove(VirtualIdStr("first"))
    await asyncio.sleep(0)
    published = [
        (call.args[0], call.args[1], call.kwargs.get("retain", False))
        for call in client.publish.call_args_list
        if call.args[0].startswith("homeassistant/light/first/")
    ]
    assert published == [
        ("homeassistant/light/first/config", "", False),
        ("homeassistant/light/first/state", "", True),
        ("homeassistant/light/first/meta", "", True),
    ]


@pytest.mark.parametrize("payload", [b"offline", b"", b"\xff"])
async def test_another_status_is_ignored(payload: bytes) -> None:
    _core, integration, client = connected("homeassistant")
    client.reset_mock()
    integration._handle_message(client, mqtt_message("homeassistant/status", payload))
    assert topics_published(client) == []
