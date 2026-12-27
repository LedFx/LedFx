"""Home Assistant starts while LedFx is connected to the broker: it says
"online" on its status topic, and LedFx announces its entities again."""

import asyncio
import copy
import json
from collections.abc import Callable, Iterator, Mapping
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import ledfx.integrations.mqtt_hass as hass_module
from ledfx import audio_devices
from ledfx.audio_inputs import AudioInput
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import (
    AudioInputConfig,
    Segment,
    VirtualConfig,
    replace_model,
)
from ledfx.configuration.plugin import PluginConfig
from ledfx.devices import SubVirtual
from ledfx.effect_builder.description import read_description
from ledfx.events import (
    AudioDeviceChangeEvent,
    AudioDeviceListChangedEvent,
    Resource,
    ResourceChangedEvent,
)
from ledfx.integrations.mqtt_hass import MQTT_HASS, answer_delay
from ledfx.virtuals import Virtual
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.mqtt_message import mqtt_message
from tests.test_utilities.virtuals_core import (
    add_virtual,
    another_light,
    cfg,
    deliver_events,
    install_virtuals,
    no_render,
    stop_virtuals,
)

FIRST = VirtualId("first")


@pytest.fixture(autouse=True)
def no_audio_devices(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(hass_module, "get_primary_ip", lambda: "127.0.0.1")
    monkeypatch.setattr(Virtual, "draw_frame", no_render)
    # Answer Home Assistant's "online" without a wait.
    monkeypatch.setattr(hass_module, "answer_delay", lambda: 0.0)
    with patch.object(audio_devices, "input_devices", return_value={}):
        yield


def connected(
    prefix: str, data: dict[str, object] | None = None
) -> tuple[MagicMock, MQTT_HASS, MagicMock]:
    """A core with one virtual, "First", and an integration with this
    discovery prefix and stored data, connected through the client returned
    last."""
    core = fake_ledfx()
    deliver_events(core)
    install_virtuals(core)
    source = core.audio_service.source
    assert source is not None

    # The stub finds the chosen input as a real source does when none is open.
    def find_chosen(audio: AudioInputConfig) -> AudioInput | None:
        return audio_devices.find_stored_input(
            audio.audio_device_name, audio.audio_device_id, audio.audio_device
        )

    source.find_chosen_by.side_effect = find_chosen
    core.scenes.names.return_value = list[str]()  # published as JSON
    core.scenes.last_activated.return_value = None
    add_virtual(core, "first", "First", [["strip", 0, 9, False]])
    config = MQTT_HASS.config_model().model_validate({"name": "HA", "topic": prefix})
    assert isinstance(config, PluginConfig)
    integration = MQTT_HASS(core, config, False, data)
    integration._id = "int_0000000001"
    client = MagicMock()
    integration._handle_connect(client)
    return core, integration, client


async def answer_online(
    integration: MQTT_HASS, client: MagicMock, topic: str = "homeassistant/status"
) -> None:
    """Home Assistant says "online", and LedFx answers after its wait."""
    integration._handle_message(client, mqtt_message(topic, b"online"))
    # A timer due later than the answer's fires after it.
    await asyncio.sleep(0.001)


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
    await answer_online(integration, client, status_topic)
    assert topics_published(client) == announcement


async def test_a_virtual_made_since_is_announced_and_can_be_switched() -> None:
    core, integration, client = connected("homeassistant")
    add_virtual(core, "second", "Second", [["strip", 10, 19, False]])

    client.reset_mock()
    await answer_online(integration, client)
    assert "homeassistant/light/second/config" in topics_published(client)
    assert topics_subscribed(client) == ["homeassistant/light/second/set"]


async def test_a_start_of_home_assistant_subscribes_to_nothing_again() -> None:
    """The broker sends a topic's retained message with each subscription:
    a command kept on the broker would be carried out again at each start
    of Home Assistant."""
    _core, integration, client = connected("homeassistant")
    client.reset_mock()
    await answer_online(integration, client)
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


async def test_a_light_comes_back_with_its_color() -> None:
    core, integration, client = connected("homeassistant")
    core.virtuals.set_effect(FIRST, "single_color", cfg({"color": "#0000ff"}))
    core.virtuals.set_active(FIRST, False)
    await asyncio.sleep(0)  # the states these send, before the answer's
    client.reset_mock()
    await answer_online(integration, client)
    stop_virtuals(core)
    assert light_states(client) == [{"state": "OFF", "color": [0, 0, 255]}]


async def test_a_light_has_a_color_only_while_single_color_runs() -> None:
    core, _integration, client = connected("homeassistant")
    client.reset_mock()
    core.virtuals.set_effect(FIRST, "single_color", cfg({"color": "#0000ff"}))
    await asyncio.sleep(0)
    in_blue = light_states(client)[-1]
    core.virtuals.set_effect(FIRST, "rainbow", cfg({}))
    await asyncio.sleep(0)
    in_rainbow = light_states(client)[-1]
    stop_virtuals(core)
    assert in_blue == {"state": "ON", "color": [0, 0, 255]}
    assert in_rainbow == {"state": "ON"}


async def test_a_cleared_effect_takes_the_color_along() -> None:
    core, _integration, client = connected("homeassistant")
    core.virtuals.set_effect(FIRST, "single_color", cfg({"color": "#0000ff"}))
    await asyncio.sleep(0)
    client.reset_mock()
    core.virtuals.clear_effect(FIRST)
    await asyncio.sleep(0)
    states = light_states(client)
    stop_virtuals(core)
    assert states != []
    assert "color" not in states[-1]


async def test_home_assistant_can_read_a_state_without_a_color() -> None:
    """It logs an error for each template that names what isn't there. "None"
    for all three parts says that the light has no color."""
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
    core.virtuals.remove(FIRST)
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


def published(client: MagicMock, topic: str) -> list[str]:
    return [
        call.args[1] for call in client.publish.call_args_list if call.args[0] == topic
    ]


def light_names(client: MagicMock, virtual_id: str) -> list[str]:
    """The name in each announcement of the virtual's light."""
    announcements = published(client, f"homeassistant/light/{virtual_id}/config")
    return [json.loads(announcement)["name"] for announcement in announcements]


async def test_an_added_virtual_gets_its_light_at_once() -> None:
    core, _integration, client = connected("homeassistant")
    client.reset_mock()
    virtual = core.virtuals.add(VirtualConfig(name="Second"))
    await asyncio.sleep(0)
    assert light_names(client, virtual.id) == ["⮑ Second"]
    light = f"homeassistant/light/{virtual.id}"
    assert topics_subscribed(client) == [f"{light}/set"]
    assert published(client, f"{light}/state") == ['{"state": "OFF"}']
    assert published(client, f"{light}/meta") != []


async def test_an_added_device_gets_a_light_for_each_of_its_virtuals() -> None:
    core, _integration, client = connected("homeassistant")
    client.reset_mock()
    part = SubVirtual(
        part="0", name="Left", icon_name=None, pixel_ranges=[(0, 9)], rows=1
    )
    strip = core.devices.get("strip")
    strip.config = SimpleNamespace(icon_name="mdi:led-strip", rows=1)
    core.virtuals.add_for_device(strip, [part])
    await asyncio.sleep(0)
    added = [virtual for virtual in core.virtuals.values() if virtual.id != "first"]
    assert len(added) == 2
    for virtual in added:
        assert light_names(client, virtual.id) == [f"⮑ {virtual.name}"]
        assert published(client, f"homeassistant/light/{virtual.id}/state") != []
        assert published(client, f"homeassistant/light/{virtual.id}/meta") != []


async def test_a_renamed_virtual_renames_its_light() -> None:
    """The unique id stays, so Home Assistant keeps the entity."""
    core, _integration, client = connected("homeassistant")
    client.reset_mock()
    core.virtuals.rename(FIRST, "Shelf")
    await asyncio.sleep(0)
    [announcement] = published(client, "homeassistant/light/first/config")
    light = json.loads(announcement)
    assert (light["name"], light["unique_id"]) == ("⮑ Shelf", "first")
    assert topics_subscribed(client) == []


async def test_a_new_icon_goes_to_the_light() -> None:
    core, _integration, client = connected("homeassistant")
    client.reset_mock()
    config = replace_model(core.virtuals.get("first").config, icon_name="mdi:lamp")
    core.virtuals.set_config(FIRST, config)
    await asyncio.sleep(0)
    [announcement] = published(client, "homeassistant/light/first/config")
    assert json.loads(announcement)["icon"] == "mdi:lamp"


def effect_lists(client: MagicMock) -> list[list[str]]:
    """The effects in each announcement of the first virtual's light."""
    announcements = published(client, "homeassistant/light/first/config")
    return [json.loads(announcement)["effect_list"] for announcement in announcements]


async def test_saved_effects_are_offered_by_their_names() -> None:
    core, integration, client = connected("homeassistant")
    [built_in] = effect_lists(client)
    client.reset_mock()
    nothing = read_description({"version": 1, "nodes": [], "output": None})
    effect_id = core.saved_effects.create("My wave", nothing).id
    await asyncio.sleep(0)
    core.saved_effects.update(effect_id, name="Our wave")
    await asyncio.sleep(0)
    assert effect_lists(client) == [[*built_in, "My wave"], [*built_in, "Our wave"]]

    # A light that offers the presets of an effect goes on doing so.
    chosen = mqtt_message(
        "homeassistant/light/first/set", b'{"state": "on", "effect": "single_color"}'
    )
    integration._handle_message(client, chosen)
    client.reset_mock()
    core.saved_effects.delete(effect_id)
    await asyncio.sleep(0)
    stop_virtuals(core)
    assert effect_lists(client) == []


async def test_other_settings_announce_no_light_again() -> None:
    core, _integration, client = connected("homeassistant")
    client.reset_mock()
    config = replace_model(core.virtuals.get("first").config, max_brightness=0.5)
    core.virtuals.set_config(FIRST, config)
    core.virtuals.set_segments(FIRST, [Segment("strip", 0, 4, False)])
    await asyncio.sleep(0)
    assert published(client, "homeassistant/light/first/meta") != []
    assert light_names(client, "first") == []


async def test_a_renamed_light_keeps_the_presets_it_offers() -> None:
    core, integration, client = connected("homeassistant")
    integration._handle_message(
        client, mqtt_message("homeassistant/light/first/set", b'{"effect": "rainbow"}')
    )
    offered = json.loads(published(client, "homeassistant/light/first/config")[-1])
    assert offered["effect_list"][0] == "back"
    client.reset_mock()
    core.virtuals.rename(FIRST, "Shelf")
    await asyncio.sleep(0)
    stop_virtuals(core)
    [announcement] = published(client, "homeassistant/light/first/config")
    assert json.loads(announcement)["effect_list"] == offered["effect_list"]


@pytest.mark.parametrize("name", ["TV-background", "TV-mask", "TV-foreground"])
async def test_a_light_is_there_whatever_its_name_is(name: str) -> None:
    core, integration, client = connected("homeassistant")
    client.reset_mock()
    core.virtuals.rename(FIRST, name)
    await asyncio.sleep(0)
    assert light_names(client, "first") == [f"⮑ {name}"]
    client.reset_mock()
    await answer_online(integration, client)
    assert light_names(client, "first") == [f"⮑ {name}"]


MATRIX = VirtualId("matrix")
MASK = {"mask": another_light("first")}
BLENDER: dict[str, object] = {"type": "blender", "config": {}, "parts": MASK}


def with_matrix(
    effect: Mapping[str, object] | None = None,
) -> tuple[MagicMock, MQTT_HASS, MagicMock]:
    """As connected(), but "First" is on a dummy device, as the page of LedFx 2 makes
    helpers, and there is a second virtual with this stored effect."""
    core, integration, client = connected("homeassistant")
    core.devices.get("strip").type = "dummy"
    add_virtual(core, MATRIX, "Matrix", [["matrix", 0, 63, False]], effect=effect)
    integration._handle_connect(client)
    client.reset_mock()
    return core, integration, client


async def changed_lights(integration: MQTT_HASS, client: MagicMock) -> dict[str, bool]:
    """The virtuals whose light went (False) or came (True), once no change of
    the helpers is waiting any more."""
    await asyncio.sleep(0)  # the events, which may start or end that wait
    while integration._waiting_change is not None:
        await asyncio.sleep(0)
    changed = {
        call.args[0].split("/")[2]: call.args[1] != ""
        for call in client.publish.call_args_list
        if call.args[0].startswith("homeassistant/light/")
        and call.args[0].endswith("/config")
    }
    client.reset_mock()
    return changed


@pytest.fixture
def no_wait_for_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hass_module, "HELPERS_WAIT", 0)


@pytest.mark.usefixtures("no_wait_for_helpers")
async def test_the_helpers_of_a_blender_have_no_light() -> None:
    core, integration, client = with_matrix()
    second = core.virtuals.add(VirtualConfig(name="Second")).id
    third = core.virtuals.add(VirtualConfig(name="Third")).id
    assert await changed_lights(integration, client) == {second: True, third: True}

    lights = {"mask": FIRST, "foreground": second, "background": third}
    parts = {name: another_light(light) for name, light in lights.items()}
    core.virtuals.set_effect(MATRIX, "blender", cfg({}), parts=parts)
    assert await changed_lights(integration, client) == {
        FIRST: False,
        second: False,
        third: False,
    }
    core.virtuals.patch_part(MATRIX, "mask", cfg({"virtual_id": second}))
    assert await changed_lights(integration, client) == {FIRST: True}
    await answer_online(integration, client)
    assert await changed_lights(integration, client) == {
        FIRST: True,
        MATRIX: True,
        second: False,
        third: False,
    }
    core.virtuals.set_active(MATRIX, False)
    assert await changed_lights(integration, client) == {}
    core.virtuals.clear_effect(MATRIX)
    assert await changed_lights(integration, client) == {second: True, third: True}
    stop_virtuals(core)


@pytest.mark.usefixtures("no_wait_for_helpers")
async def test_a_helper_gets_a_light_when_the_light_with_the_blender_goes() -> None:
    core, integration, client = with_matrix(BLENDER)
    core.virtuals.remove(MATRIX)
    assert await changed_lights(integration, client) == {MATRIX: False, FIRST: True}
    stop_virtuals(core)


@pytest.mark.usefixtures("no_wait_for_helpers")
async def test_a_light_with_leds_stays_while_a_blender_uses_it() -> None:
    core, integration, client = with_matrix(BLENDER)
    core.virtuals.set_segments(FIRST, [Segment("matrix", 0, 9, False)])
    assert await changed_lights(integration, client) == {FIRST: True}
    core.virtuals.set_part(MATRIX, "background", another_light(FIRST))
    assert await changed_lights(integration, client) == {}
    stop_virtuals(core)


@pytest.mark.usefixtures("no_wait_for_helpers")
async def test_a_temporary_effect_gives_helpers_no_light() -> None:
    core, integration, client = with_matrix(BLENDER)
    core.virtuals.set_effect(MATRIX, "rainbow", cfg({}), fallback=60)
    assert await changed_lights(integration, client) == {}
    stop_virtuals(core)


@pytest.mark.usefixtures("no_wait_for_helpers")
async def test_a_light_that_mixes_itself_stays() -> None:
    core, integration, client = with_matrix()
    core.devices.get("matrix").type = "dummy"
    itself = {"background": another_light(MATRIX)}
    core.virtuals.set_effect(MATRIX, "blender", cfg({}), parts=itself)
    assert await changed_lights(integration, client) == {}
    stop_virtuals(core)


@pytest.mark.usefixtures("no_wait_for_helpers")
async def test_a_helper_of_ledfx_2s_page_has_no_light_without_a_blender() -> None:
    core, integration, client = with_matrix()
    helper = VirtualConfig(name="Matrix-mask", icon_name="mdi:guy-fawkes-mask")
    core.virtuals.set_config(FIRST, helper)
    assert (await changed_lights(integration, client))[FIRST] is False
    core.virtuals.set_config(FIRST, replace_model(helper, icon_name="mdi:lamp"))
    assert await changed_lights(integration, client) == {FIRST: True}
    core.virtuals.set_config(FIRST, helper)
    assert (await changed_lights(integration, client))[FIRST] is False
    core.virtuals.rename(FIRST, "Lamp")
    assert await changed_lights(integration, client) == {FIRST: True}
    stop_virtuals(core)


async def test_another_effect_for_a_moment_changes_no_light() -> None:
    core, integration, client = with_matrix(BLENDER)
    core.virtuals.set_effect(MATRIX, "rainbow", cfg({}))
    await asyncio.sleep(0)
    assert integration._waiting_change is not None
    core.virtuals.set_effect(MATRIX, "blender", cfg({}), parts=MASK)
    await asyncio.sleep(0)
    assert integration._waiting_change is None
    assert await changed_lights(integration, client) == {}
    stop_virtuals(core)


async def test_a_helper_with_a_light_from_before_loses_it_when_ledfx_starts() -> None:
    """LedFx announced it before it stopped, and Home Assistant ran on."""
    core, integration, client = with_matrix(BLENDER)
    again = MQTT_HASS(core, integration._config, False, None)
    again._handle_connect(client)
    assert await changed_lights(again, client) == {FIRST: False, MATRIX: True}
    stop_virtuals(core)


async def test_a_disconnect_ends_the_wait_for_helpers() -> None:
    core, integration, _client = with_matrix()
    core.virtuals.set_effect(MATRIX, "blender", cfg({}), parts=MASK)
    await asyncio.sleep(0)
    assert integration._waiting_change is not None
    await integration.disconnect()
    assert integration._waiting_change is None
    stop_virtuals(core)


async def test_a_virtual_deleted_right_after_it_was_added_gets_no_light() -> None:
    core, _integration, client = connected("homeassistant")
    client.reset_mock()
    virtual = core.virtuals.add(VirtualConfig(name="Second"))
    core.virtuals.remove(virtual.id)
    await asyncio.sleep(0)
    assert set(published(client, f"homeassistant/light/{virtual.id}/config")) == {""}


@pytest.mark.parametrize("reconnects", [True, False])
async def test_a_virtual_deleted_while_the_broker_is_away_takes_its_light_along(
    reconnects: bool,
) -> None:
    """At the next connection, or when Home Assistant starts after it."""
    core, integration, client = connected("homeassistant")
    client.is_connected.return_value = False
    core.virtuals.remove(FIRST)
    await asyncio.sleep(0)

    client.reset_mock()
    client.is_connected.return_value = True
    if reconnects:
        integration._handle_connect(client)
    else:
        await answer_online(integration, client)
    light = "homeassistant/light/first"
    for topic in ("config", "state", "meta"):
        assert published(client, f"{light}/{topic}") == [""]

    client.reset_mock()
    await answer_online(integration, client)
    assert published(client, f"{light}/config") == []


async def test_a_helper_since_the_broker_went_has_no_light_when_it_is_back() -> None:
    core, integration, client = with_matrix()
    client.is_connected.return_value = False
    core.virtuals.set_effect(MATRIX, "blender", cfg({}), parts=MASK)
    await asyncio.sleep(0)

    client.reset_mock()
    client.is_connected.return_value = True
    integration._handle_connect(client)
    assert published(client, "homeassistant/light/first/config") == [""]
    stop_virtuals(core)


OLD_LIGHTS: dict[str, object] = {"pending_retractions": ["desk", "dj bird"]}
REMOVED_OLD_LIGHTS = [
    ("homeassistant/light/desk/config", "", False),
    ("homeassistant/light/desk/state", "", True),
    ("homeassistant/light/desk/meta", "", True),
    ("homeassistant/light/dj bird/config", "", False),
    ("homeassistant/light/dj bird/state", "", True),
    ("homeassistant/light/dj bird/meta", "", True),
]


def without_announcements(client: MagicMock) -> list[tuple[str, str, bool]]:
    """What was published empty: the things that are removed."""
    return [
        (call.args[0], call.args[1], call.kwargs.get("retain", False))
        for call in client.publish.call_args_list
        if call.args[1] == ""
    ]


async def test_lights_of_old_ids_go_before_the_new_ones_come() -> None:
    """So that Home Assistant can give the new light the old entity id. It
    removes only what it has seen announced, so each is announced first."""
    _core, _integration, client = connected("homeassistant", copy.deepcopy(OLD_LIGHTS))
    assert without_announcements(client) == REMOVED_OLD_LIGHTS
    topics = topics_published(client)
    announced = json.loads(client.publish.call_args_list[0].args[1])
    assert topics[:2] == ["homeassistant/light/desk/config"] * 2
    assert announced["unique_id"] == "desk"
    last_removal = topics.index("homeassistant/light/dj bird/meta")
    assert topics.index("homeassistant/light/first/config") > last_removal


async def test_old_ids_are_kept_until_home_assistant_has_started() -> None:
    """It may have been off when LedFx connected: then nobody removed them."""
    core, integration, client = connected("homeassistant", copy.deepcopy(OLD_LIGHTS))
    assert integration.stored_data == OLD_LIGHTS
    core.integrations.store_data.assert_not_called()

    client.reset_mock()
    await answer_online(integration, client)
    assert without_announcements(client) == REMOVED_OLD_LIGHTS
    assert integration.stored_data == {}
    core.integrations.store_data.assert_called_once_with("int_0000000001")

    client.reset_mock()
    await answer_online(integration, client)
    assert without_announcements(client) == []
    core.integrations.store_data.assert_called_once()


async def test_without_old_ids_nothing_is_stored() -> None:
    core, integration, client = connected("homeassistant")
    await answer_online(integration, client)
    core.integrations.store_data.assert_not_called()


async def test_old_ids_are_kept_when_ledfx_stops_during_the_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The next start of LedFx removes the lights."""
    core, integration, client = connected("homeassistant", copy.deepcopy(OLD_LIGHTS))
    monkeypatch.setattr(hass_module, "answer_delay", lambda: 0.001)
    client.reset_mock()
    integration._handle_message(client, mqtt_message("homeassistant/status", b"online"))
    await integration.disconnect()
    await asyncio.sleep(0.01)
    assert topics_published(client) == []
    assert integration.stored_data == OLD_LIGHTS
    core.integrations.store_data.assert_not_called()


async def test_old_ids_are_kept_when_the_broker_goes_during_the_wait() -> None:
    """paho drops what is published without a connection. The next one
    announces everything, and removes the lights."""
    core, integration, client = connected("homeassistant", copy.deepcopy(OLD_LIGHTS))
    client.is_connected.return_value = False
    client.reset_mock()
    await answer_online(integration, client)
    assert topics_published(client) == []
    assert integration.stored_data == OLD_LIGHTS
    core.integrations.store_data.assert_not_called()


@pytest.mark.parametrize("payload", [b"offline", b"", b"\xff"])
async def test_another_status_is_ignored(payload: bytes) -> None:
    _core, integration, client = connected("homeassistant")
    client.reset_mock()
    integration._handle_message(client, mqtt_message("homeassistant/status", payload))
    await asyncio.sleep(0.001)
    assert topics_published(client) == []


class Timers:
    """Stands in for the loop's call_later: a test runs a timer when it
    chooses, whatever the clock says."""

    def __init__(self) -> None:
        self.set: list[tuple[float, MagicMock, Callable[[], None]]] = []

    def call_later(
        self, delay: float, callback: Callable[..., None], *args: object
    ) -> MagicMock:
        handle = MagicMock()
        self.set.append((delay, handle, lambda: callback(*args)))
        return handle


def timed(monkeypatch: pytest.MonkeyPatch, core: MagicMock, *delays: float) -> Timers:
    """From now on, the core's timers are set by hand, and the answers to
    "online" wait these delays in turn."""
    timers = Timers()
    monkeypatch.setattr(core.loop, "call_later", timers.call_later)
    waits = iter(delays)
    monkeypatch.setattr(hass_module, "answer_delay", lambda: next(waits))
    return timers


async def test_the_answer_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    """Home Assistant's MQTT guide asks a device to answer its "online" after
    a random wait, so that the broker isn't flooded by every device at once."""
    core, integration, client = connected("homeassistant")
    timers = timed(monkeypatch, core, 7.0)
    client.reset_mock()
    integration._handle_message(client, mqtt_message("homeassistant/status", b"online"))
    [(delay, _handle, answer)] = timers.set
    assert delay == 7.0
    assert topics_published(client) == []
    answer()
    assert "homeassistant/light/first/config" in topics_published(client)


def test_the_wait_is_up_to_ten_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    drawn: list[tuple[float, float]] = []

    def uniform(low: float, high: float) -> float:
        drawn.append((low, high))
        return 3.0

    monkeypatch.setattr(hass_module.random, "uniform", uniform)
    assert answer_delay() == 3.0
    assert drawn == [(0, 10)]


async def test_another_start_replaces_the_answer_waiting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two starts of Home Assistant close together get one answer, after the
    second one's wait."""
    core, integration, client = connected("homeassistant")
    announcement = topics_published(client)
    timers = timed(monkeypatch, core, 7.0, 3.0)
    client.reset_mock()
    integration._handle_message(client, mqtt_message("homeassistant/status", b"online"))
    integration._handle_message(client, mqtt_message("homeassistant/status", b"online"))
    [(first_delay, first, _), (second_delay, second, answer)] = timers.set
    assert (first_delay, second_delay) == (7.0, 3.0)
    first.cancel.assert_called_once_with()
    second.cancel.assert_not_called()
    answer()
    assert topics_published(client) == announcement


def audio_select(client: MagicMock) -> tuple[list[str] | None, str | None]:
    """The options and the state of the audio selector published last."""
    options = state = None
    for call in client.publish.call_args_list:
        if call.args[0] == "ha/select/ledfxaudio/config":
            options = json.loads(call.args[1])["options"]
        elif call.args[0] == "ha/select/ledfxaudio/state":
            state = call.args[1]
    return options, state


async def test_a_new_list_of_inputs_is_published() -> None:
    """The chosen server was missing at the start and is added later."""
    core, _integration, client = connected("ha")
    core.config.audio = core.config.audio.model_copy(
        update={"audio_device": 1, "audio_device_name": "SENDSPIN: den"}
    )
    client.reset_mock()

    inputs = {0: "ALSA: mic", 1: "SENDSPIN: den"}
    with patch.object(audio_devices, "input_devices", return_value=inputs):
        core.events.fire_event(AudioDeviceListChangedEvent())
        await asyncio.sleep(0.001)

    assert audio_select(client) == (["ALSA: mic", "SENDSPIN: den"], "SENDSPIN: den")


async def test_a_choice_that_keeps_the_index_is_published() -> None:
    """With no device change event, the change of the audio device says it."""
    core, _integration, client = connected("ha")
    core.config.audio = core.config.audio.model_copy(
        update={"audio_device": 1, "audio_device_name": "SENDSPIN: attic"}
    )
    client.reset_mock()

    inputs = {0: "ALSA: mic", 1: "SENDSPIN: attic"}
    with patch.object(audio_devices, "input_devices", return_value=inputs):
        core.events.fire_event(ResourceChangedEvent(Resource.AUDIO_DEVICE, None))
        await asyncio.sleep(0.001)

    assert audio_select(client) == (None, "SENDSPIN: attic")


async def test_a_local_input_is_found_by_name_after_its_index_moved() -> None:
    """A sound card before the chosen one was removed, and no audio runs."""
    core, _integration, client = connected("ha")
    core.config.audio = core.config.audio.model_copy(
        update={"audio_device": 1, "audio_device_name": "ALSA: mic"}
    )
    client.reset_mock()

    inputs = {0: "ALSA: mic", 1: "ALSA: line"}
    with patch.object(audio_devices, "input_devices", return_value=inputs):
        core.events.fire_event(AudioDeviceListChangedEvent())
        await asyncio.sleep(0.001)

    assert audio_select(client) == (["ALSA: mic", "ALSA: line"], "ALSA: mic")


async def test_a_device_change_event_publishes_the_chosen_input() -> None:
    """Choosing a busy sound card again names the stand-in in the event."""
    core, _integration, client = connected("ha")
    core.config.audio = core.config.audio.model_copy(
        update={"audio_device": 0, "audio_device_name": "ALSA: mic"}
    )
    client.reset_mock()

    inputs = {0: "ALSA: mic", 1: "ALSA: line"}
    with patch.object(audio_devices, "input_devices", return_value=inputs):
        core.events.fire_event(AudioDeviceChangeEvent("ALSA: line"))
        await asyncio.sleep(0.001)

    assert audio_select(client) == (None, "ALSA: mic")


@pytest.mark.parametrize("other", ["WEB AUDIO: tablet", "WEB AUDIO: phone2"])
async def test_a_browser_that_left_is_not_published_as_another_input(
    other: str,
) -> None:
    """Its stored index now holds the next input of the list."""
    core, _integration, client = connected("ha")
    core.config.audio = core.config.audio.model_copy(
        update={"audio_device": 1, "audio_device_name": "WEB AUDIO: phone"}
    )
    client.reset_mock()

    inputs = {0: "ALSA: mic", 1: other}
    with patch.object(audio_devices, "input_devices", return_value=inputs):
        core.events.fire_event(AudioDeviceListChangedEvent())
        await asyncio.sleep(0.001)

    assert audio_select(client) == (["ALSA: mic", other], "None")
