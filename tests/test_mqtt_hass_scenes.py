"""Home Assistant's scene selector (select/ledfxsceneselect) shows the scenes
by name, as a user knows them, and follows the scenes as they change."""

import asyncio
import json
from unittest.mock import MagicMock, patch

import pytest

from ledfx.configuration.models import Scene
from ledfx.configuration.plugin import PluginConfig
from ledfx.devices import Device
from ledfx.effects.audio import AudioInputSource
from ledfx.events import Events, SceneActivatedEvent
from ledfx.integrations.mqtt_hass import MQTT_HASS
from ledfx.playlists import PlaylistManager
from ledfx.scenes import SceneManager
from ledfx.virtuals import Virtual
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.mqtt_message import mqtt_message

SELECTOR = "ha/select/ledfxsceneselect"


def connected_core(scenes: dict[str, str]) -> tuple[MagicMock, MQTT_HASS, MagicMock]:
    """A core with these scenes (id to name), and an integration that is
    connected to Home Assistant through the client returned last."""
    core = fake_ledfx(
        {"scenes": {scene_id: {"name": name} for scene_id, name in scenes.items()}}
    )
    core.loop = asyncio.get_running_loop()
    core.events = Events(core)
    core.scenes = SceneManager(core)
    core.playlists = PlaylistManager(core)
    core.virtuals.values.return_value = list[Virtual]()
    core.devices.values.return_value = list[Device]()
    config = MQTT_HASS.config_model().model_validate({"name": "HA", "topic": "ha"})
    assert isinstance(config, PluginConfig)
    integration = MQTT_HASS(core, config, False, None)
    client = MagicMock()
    with patch.object(AudioInputSource, "input_devices", return_value={}):
        integration._handle_connect(client)
    return core, integration, client


def published(client: MagicMock, topic: str) -> list[str]:
    """The payloads published to the topic since the last reset."""
    return [
        call.args[1] for call in client.publish.call_args_list if call.args[0] == topic
    ]


def offered(client: MagicMock) -> list[list[str]]:
    """The options of each selector config published since the last reset."""
    return [
        json.loads(payload)["options"]
        for payload in published(client, f"{SELECTOR}/config")
    ]


async def select(core: MagicMock, integration: MQTT_HASS, option: bytes) -> list[str]:
    """Choose an option in Home Assistant; the ids of the scenes activated."""
    activated: list[str] = []

    def remember(event: SceneActivatedEvent) -> None:
        activated.append(event.scene_id)

    core.events.add_listener(remember, SceneActivatedEvent.SCENE_ACTIVATED)
    integration._handle_message(MagicMock(), mqtt_message(f"{SELECTOR}/set", option))
    await asyncio.sleep(0)
    return activated


async def test_the_selector_offers_the_scenes_names() -> None:
    _core, _integration, client = connected_core(
        {"movie-night": "Movie Night", "party": "Party"}
    )
    assert offered(client) == [["Movie Night", "Party"]]


async def test_the_selectors_state_is_the_active_scenes_name() -> None:
    core, _integration, client = connected_core({"movie-night": "Movie Night"})
    client.reset_mock()
    core.scenes.activate("movie-night")
    await asyncio.sleep(0)
    assert published(client, f"{SELECTOR}/state") == ["Movie Night"]


def selector_messages(client: MagicMock) -> list[tuple[str, str | list[str]]]:
    """What was published to the selector since the last reset, in order: its
    options ("config") and its state."""
    messages: list[tuple[str, str | list[str]]] = []
    for call in client.publish.call_args_list:
        topic, payload = call.args
        if topic == f"{SELECTOR}/config":
            messages.append(("config", json.loads(payload)["options"]))
        elif topic == f"{SELECTOR}/state":
            messages.append(("state", payload))
    return messages


async def test_renaming_the_active_scene_moves_the_state_to_its_new_name() -> None:
    """The options come first: Home Assistant refuses a state that is not one
    of them."""
    core, _integration, client = connected_core(
        {"party": "Party", "movie-night": "Movie Night"}
    )
    core.scenes.activate("party")
    await asyncio.sleep(0)

    client.reset_mock()
    core.scenes.rename("party", "Disco")
    await asyncio.sleep(0)
    assert selector_messages(client) == [
        ("config", ["Disco", "Movie Night"]),
        ("state", "Disco"),
    ]


async def test_deleting_the_active_scene_leaves_no_option_chosen() -> None:
    """Home Assistant's MQTT select reads "None" as no option."""
    core, _integration, client = connected_core(
        {"party": "Party", "movie-night": "Movie Night"}
    )
    core.scenes.activate("party")
    await asyncio.sleep(0)

    client.reset_mock()
    await core.scenes.destroy("party")
    await asyncio.sleep(0)
    assert selector_messages(client) == [
        ("config", ["Movie Night"]),
        ("state", "None"),
    ]

    # A new scene with the same name, and so the same id, is not active.
    client.reset_mock()
    core.scenes.create(Scene(name="Party"))
    await asyncio.sleep(0)
    assert selector_messages(client) == [
        ("config", ["Movie Night", "Party"]),
        ("state", "None"),
    ]


async def test_a_scene_deleted_before_its_activation_is_published() -> None:
    core, _integration, client = connected_core({"party": "Party"})
    client.reset_mock()
    core.scenes.activate("party")
    await core.scenes.destroy("party")
    await asyncio.sleep(0)
    assert selector_messages(client) == [
        ("state", "None"),
        ("config", []),
        ("state", "None"),
    ]


async def test_a_reconnect_publishes_the_active_scenes_name_again() -> None:
    """A change published while the broker was away is lost."""
    core, integration, client = connected_core({"party": "Party"})
    core.scenes.activate("party")
    await asyncio.sleep(0)

    client.reset_mock()
    with patch.object(AudioInputSource, "input_devices", return_value={}):
        integration._handle_connect(client)
    assert selector_messages(client) == [("config", ["Party"]), ("state", "Party")]


async def test_the_state_follows_the_discovery_like_the_other_states() -> None:
    """Home Assistant subscribes to the state once it knows the entity, so a
    state sent right after the first config can come too early. LedFx sends
    the states again when its own message has come back from the broker."""
    core, integration, client = connected_core({"party": "Party"})
    core.scenes.activate("party")
    await asyncio.sleep(0)

    client.reset_mock()
    with patch.object(AudioInputSource, "input_devices", return_value={}):
        integration._handle_message(
            client, mqtt_message("ledfx/state", b"HomeAssistant initialized")
        )
    assert selector_messages(client) == [("state", "Party")]


async def test_no_option_is_chosen_before_a_scene_is_activated() -> None:
    _core, _integration, client = connected_core({"party": "Party"})
    assert selector_messages(client) == [("config", ["Party"]), ("state", "None")]


async def test_a_scene_activated_while_disconnected_is_the_state_afterwards() -> None:
    """Nothing was listening when "movie-night" was activated."""
    core, integration, client = connected_core(
        {"party": "Party", "movie-night": "Movie Night"}
    )
    core.scenes.activate("party")
    await asyncio.sleep(0)
    integration._remove_listeners()
    core.scenes.activate("movie-night")
    await asyncio.sleep(0)

    client.reset_mock()
    with patch.object(AudioInputSource, "input_devices", return_value={}):
        integration._handle_connect(client)
    assert published(client, f"{SELECTOR}/state") == ["Movie Night"]


@pytest.mark.parametrize(
    ("option", "scene_id"),
    [
        (b"Movie Night", "movie-night"),
        # An id, as older versions offered it: a script may still send one.
        (b"movie-night", "movie-night"),
        # A name comes first, since names are what the selector offers.
        (b"party", "disco"),
        # JSON reads these as a number and a boolean.
        (b"1.0", "1-0"),
        (b"true", "true"),
        # Quotes are part of this name, and around the next ones a script's.
        (b'"Encore"', "encore"),
        (b'"Movie Night"', "movie-night"),
        (b'"movie-night"', "movie-night"),
    ],
)
async def test_choosing_a_name_activates_the_scene(
    option: bytes, scene_id: str
) -> None:
    core, integration, _client = connected_core(
        {
            "movie-night": "Movie Night",
            "party": "Old Party",
            "disco": "party",
            "1-0": "1.0",
            "true": "true",
            "encore": '"Encore"',
        }
    )
    assert await select(core, integration, option) == [scene_id]


async def test_the_selector_follows_the_scenes() -> None:
    core, _integration, client = connected_core({"party": "Party"})
    client.reset_mock()

    scene_id = core.scenes.create(Scene(name="Movie Night"))
    await asyncio.sleep(0)
    assert offered(client) == [["Party", "Movie Night"]]

    client.reset_mock()
    core.scenes.rename("party", "Disco")
    await asyncio.sleep(0)
    assert offered(client) == [["Disco", "Movie Night"]]

    client.reset_mock()
    core.scenes.replace("party", Scene(name="Club"))
    await asyncio.sleep(0)
    assert offered(client) == [["Club", "Movie Night"]]

    client.reset_mock()
    await core.scenes.destroy(scene_id)
    await asyncio.sleep(0)
    assert offered(client) == [["Club"]]


async def test_the_selector_stays_when_no_name_changed() -> None:
    core, _integration, client = connected_core({"party": "Party"})
    client.reset_mock()
    core.scenes.replace("party", Scene(name="Party", scene_tags="loud"))
    core.scenes.rename("party", "Party")
    await asyncio.sleep(0)
    assert offered(client) == []
