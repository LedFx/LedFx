"""Home Assistant starts while LedFx is connected to the broker: it says
"online" on its status topic, and LedFx announces its entities again."""

import asyncio
from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import pytest

import ledfx.integrations.mqtt_hass as hass_module
from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.plugin import PluginConfig
from ledfx.effects.audio import AudioInputSource
from ledfx.integrations.mqtt_hass import MQTT_HASS
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.mqtt_message import mqtt_message
from tests.test_utilities.virtuals_core import (
    add_virtual,
    deliver_events,
    install_virtuals,
)


@pytest.fixture(autouse=True)
def no_audio_devices(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(hass_module, "extract_ip", lambda: "127.0.0.1")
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
    assert "homeassistant/light/second/set" in topics_subscribed(client)


async def test_the_broker_keeps_the_states_only() -> None:
    """Home Assistant subscribes to a state a moment after the announcement,
    and gets it then. Entities of a LedFx that is gone are not kept."""
    _core, integration, client = connected("homeassistant")
    integration._handle_message(
        client, mqtt_message("ledfx/state", b"HomeAssistant initialized")
    )
    kept: set[str] = set()
    not_kept: set[str] = set()
    for call in client.publish.call_args_list:
        kind = call.args[0].rpartition("/")[2]
        if call.kwargs.get("retain"):
            kept.add(kind)
        else:
            not_kept.add(call.args[0])
    assert kept == {"state", "meta"}
    assert [topic for topic in not_kept if not topic.endswith("/config")] == [
        "ledfx/state"
    ]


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
