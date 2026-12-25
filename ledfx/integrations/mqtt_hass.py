import asyncio
import json
import logging
import random
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from typing import (
    TYPE_CHECKING,
    Annotated,
    ClassVar,
    Literal,
    NamedTuple,
    NotRequired,
    TypedDict,
)

import paho.mqtt.client as mqtt
from pydantic import Field
from typing_extensions import override

from ledfx import messages
from ledfx.api.jsonutil import dumps
from ledfx.audio_inputs import WEB_AUDIO
from ledfx.color import coerce_color, parse_color
from ledfx.configuration.fields import (
    HIDDEN,
    X_REQUIRED,
    CoercedInt,
    InForms,
    Secret,
    VirtualId,
)
from ledfx.configuration.models import replace_model
from ledfx.configuration.plugin import PluginConfig, TypedConfig
from ledfx.consts import PROJECT_VERSION
from ledfx.effects.audio import AudioInputSource, network_audio_source
from ledfx.effects.single_color import SingleColorEffect
from ledfx.errors import Conflict, Invalid, NotFound, SafeMode
from ledfx.events import (
    EffectClearedEvent,
    EffectSetEvent,
    Event,
    Resource,
    ResourceChangedEvent,
    VirtualConfigUpdateEvent,
    VirtualRemovedEvent,
)
from ledfx.integrations import Integration
from ledfx.integrations.mqtt import (
    PUBLISH_CONNECT_TIMEOUT,
    Message,
    MqttClient,
    TlsSettings,
    TlsSettingsError,
    payload_text,
    wildcard_in_topic,
)
from ledfx.messages import Told
from ledfx.names import first_free_name, name_and_id
from ledfx.old_effect_types import current_effect_type
from ledfx.presets import ledfx_presets
from ledfx.trouble import TroubleCode
from ledfx.utilities.security_utils import host_for_people
from ledfx.utils import get_primary_ip

if TYPE_CHECKING:
    from ledfx.virtuals import Virtual

_LOGGER = logging.getLogger(__name__)

# Home Assistant's MQTT guide asks a device to answer its "online" after a
# random wait, so that the broker isn't flooded by every device at once.
ANSWER_DELAY_MAX_SECONDS = 10

# Seconds a new integration waits for the clean-up of a deleted one: as long as
# that tries to reach the broker.
CLEAN_UP_WAIT = PUBLISH_CONNECT_TIMEOUT

# Seconds after which the light of a virtual that became a helper of a Blender goes, and
# comes back once it is none: not when somebody tries another effect for a moment.
HELPERS_WAIT = 30

# The names of the switches, by the id that Home Assistant knows. Each takes ON or
# OFF. The second is LedFx's pause, "Play / Pause" before 3.0.0.
SWITCHES: Mapping[str, str] = {
    "ledfxlights": "Lights",
    "ledfxplay": "Send to the lights",
}

# The first choice while a light offers the presets of an effect.
_BACK = "back"


def answer_delay() -> float:
    """Seconds to wait before answering Home Assistant's "online"."""
    return random.uniform(0, ANSWER_DELAY_MAX_SECONDS)


command_template = """{
    "state": "on"
    {%- if red is defined and green is defined and blue is defined -%}
    , "color": [{{ red }}, {{ green }}, {{ blue }}]
    {%- endif -%}
    {%- if effect is defined -%}
    , "effect": "{{ effect }}"
    {%- endif -%}
}
"""


def _color_template(position: int) -> str:
    """Red, green or blue of a light's state. "None", for a state without a
    color, tells Home Assistant that the light has none."""
    return (
        "{{ value_json.color[" + str(position) + "]"
        " if value_json.color is defined else none }}"
    )


_HassDevice = dict[str, list[str] | str]


class _AnnouncedLight(NamedTuple):
    """What a virtual's light was announced with, and can change."""

    name: str
    icon_name: str
    # The effect type whose presets it offers, or None when it offers the effects.
    presets_of: str | None


class _LightState(TypedDict):
    state: Literal["ON", "OFF"]
    color: NotRequired[list[int]]


class MQTT_HASS(Integration):
    """MQTT HomeAssistant Integration"""

    NAME = "Home Assistant MQTT"
    DESCRIPTION = "MQTT Integration for Home Assistant"
    TITLE = "Home Assistant"
    SUMMARY = "Your lights and scenes appear in Home Assistant."

    class Config(PluginConfig):
        name: Annotated[
            str, InForms(help="What you want to call it.", advanced=True)
        ] = Field(
            "Home Assistant",
            description="Name of this HomeAssistant instance",
            json_schema_extra={X_REQUIRED: True},
        )
        topic: Annotated[
            str,
            InForms(
                title="Discovery prefix",
                help="Change it only if you changed it in Home Assistant.",
                advanced=True,
            ),
        ] = Field(
            "homeassistant",
            description="HomeAssistant's discovery prefix",
            json_schema_extra={X_REQUIRED: True},
        )
        ip_address: Annotated[
            str,
            InForms(
                title="Address",
                help="The host name or IP address of the MQTT broker. With Home "
                "Assistant's own broker, that of Home Assistant. 127.0.0.1 is "
                "the computer LedFx runs on.",
            ),
        ] = Field(
            "127.0.0.1",
            description="MQTT ip address",
            json_schema_extra={X_REQUIRED: True},
        )
        port: Annotated[
            CoercedInt,
            InForms(
                help="Where the broker listens. It is usually 1883, or 8883 over TLS.",
                advanced=True,
            ),
        ] = Field(
            1883,
            description="MQTT port",
            ge=1,
            le=65535,
            json_schema_extra={X_REQUIRED: True},
        )
        username: Annotated[
            str,
            InForms(
                title="Username", help="Leave it empty if the broker asks for none."
            ),
        ] = Field("", description="MQTT username")
        password: Annotated[
            str,
            Secret(),
            InForms(title="Password", help="The one that goes with the username."),
        ] = Field("", description="MQTT password")
        tls: Annotated[
            bool,
            InForms(
                title="Connect over TLS",
                help="The connection is encrypted, and the broker's certificate is checked. The port is then usually 8883.",
            ),
        ] = Field(False, description="Connect to the MQTT broker over TLS")
        ca_certificate: Annotated[
            str,
            InForms(
                title="Certificate authority",
                help="Used only over TLS: the path of a PEM file, on the computer LedFx runs on, with the authority that signed the broker's certificate. Leave it empty to trust the authorities that computer trusts.",
            ),
        ] = Field(
            "",
            description="Path to a PEM file with the certificate authority to trust",
        )
        description: Annotated[str, HIDDEN] = Field(
            "MQTT Integration with auto-discovery", description="Internal Description"
        )

    config = TypedConfig(Config)

    @classmethod
    @override
    def unusable_settings(cls, config: Mapping[str, object]) -> dict[str, Told]:
        return wildcard_in_topic(
            config,
            messages.Message(
                "mqtt_prefix_has_wildcard",
                "The discovery prefix can't have + or # in it: a broker takes no "
                "message for it then",
            ),
        )

    TRANSITION_MAPPING: ClassVar[dict[str, str]] = {
        "ledfxtransitiontype": "transition_mode",
        "ledfxtransitiontime": "transition_time",
    }

    def __init__(self, ledfx, config, active, data):
        super().__init__(ledfx, config, active, data)

        self._ledfx = ledfx
        self._config = config
        self._mqtt = MqttClient(
            ledfx.loop,
            self._handle_connect,
            self._handle_message,
            self._show_connected,
            self._failed,
        )
        # The old ids of the virtuals that got new ones when LedFx was updated
        # (migrations.new_ids), until their lights are out of Home Assistant.
        self._data: dict[str, object] = data if isinstance(data, dict) else {}
        self._listeners = []
        # The virtuals whose states the broker may keep, also those deleted
        # while LedFx wasn't connected: deleting the integration takes them
        # away.
        self._virtuals_with_states: set[str] = set()
        # The lights announced on this connection to the broker, by virtual id.
        self._announced_lights: dict[str, _AnnouncedLight] = {}
        # The topics subscribed to on this connection to the broker.
        self._subscribed: set[str] = set()
        # The answer to Home Assistant's "online" while it waits. Loop only.
        self._waiting_answer: asyncio.TimerHandle | None = None
        # The helpers of Blenders, which have no light.
        self._helpers: set[str] = set()
        # Their next change while it waits. Loop only.
        self._waiting_change: asyncio.TimerHandle | None = None

    @property
    @override
    def address(self) -> str | None:
        return host_for_people(self.config.ip_address)

    def _publish_state(
        self, client: mqtt.Client, topic: str, state: str | float
    ) -> None:
        """Publish a state, for the broker to keep: Home Assistant subscribes
        to an entity's state some time after it has read its announcement.
        LedFx publishes the current one whenever it connects."""
        client.publish(f"{self.config.topic}/{topic}", state, retain=True)

    def _subscribe(self, client: mqtt.Client, topic: str) -> None:
        """Subscribe once a connection: the broker sends a topic's retained
        message with each subscription, and a command kept there would be
        carried out again."""
        if topic in self._subscribed:
            return
        self._subscribed.add(topic)
        client.subscribe(topic)

    def _forget_state(self, topic: str) -> Message:
        """Takes away the state that the broker keeps."""
        return Message(f"{self.config.topic}/{topic}", "", retain=True)

    def _removal_of_light(self, virtual_id: str) -> list[Message]:
        """What takes a virtual's light out of Home Assistant."""
        light = f"light/{virtual_id}"
        return [
            Message(f"{self.config.topic}/{light}/config", ""),
            self._forget_state(f"{light}/state"),
            self._forget_state(f"{light}/meta"),
        ]

    def _publish_virtual_state(
        self, client: mqtt.Client, virtual_id: str, topic: str, state: str
    ) -> None:
        """Publish a virtual's state or meta (topic) for the broker to keep."""
        self._virtuals_with_states.add(virtual_id)
        self._publish_state(client, f"light/{virtual_id}/{topic}", state)

    def _remove_light(self, client: mqtt.Client, virtual_id: str) -> None:
        """Take a virtual's light out of Home Assistant."""
        for message in self._removal_of_light(virtual_id):
            client.publish(message.topic, message.payload, retain=message.retain)
        if client.is_connected():
            # Else paho dropped it all, and the next connection does it again.
            self._virtuals_with_states.discard(virtual_id)
        self._announced_lights.pop(virtual_id, None)

    def _remove_lights_left_over(self, client: mqtt.Client) -> None:
        """Those that went while the broker was away, or LedFx."""
        self._helpers = self._ledfx.virtuals.blender_helpers()
        for virtual_id in sorted(self._virtuals_with_states | self._helpers):
            virtual = self._ledfx.virtuals.get(virtual_id)
            if virtual is None or not self._has_light(virtual):
                self._remove_light(client, virtual_id)

    def _remove_lights_of_old_ids(self, client: mqtt.Client) -> None:
        """Before the new lights are announced, so that those can have the
        same entity ids."""
        old_ids = self._data.get("pending_retractions")
        if not isinstance(old_ids, list):
            return
        _LOGGER.info("Removing %s old lights from Home Assistant", len(old_ids))
        for old_id in old_ids:
            self._announce_light_to_remove(client, old_id)
            self._remove_light(client, old_id)

    def _forget_old_ids(self) -> None:
        """When Home Assistant has started: it was there to remove the lights.
        Whether it is there when LedFx connects, LedFx can't know."""
        if self._data.pop("pending_retractions", None) is not None:
            self._ledfx.integrations.store_data(self.id)

    def _announce_light_to_remove(self, client: mqtt.Client, old_id: str) -> None:
        """Home Assistant removes a light only when it has seen its
        announcement since it last started. A light it doesn't know would
        stay as "unavailable"."""
        topic = f"{self.config.topic}/light/{old_id}"
        client.publish(
            f"{topic}/config",
            json.dumps(
                {
                    "schema": "template",
                    "unique_id": old_id,
                    "cmd_t": f"{topic}/set",
                    "command_on_template": "on",
                    "command_off_template": "off",
                }
            ),
        )

    def publish_virtual_config(self, virtual_id, client):
        virtual = self._ledfx.virtuals.get(virtual_id)
        if virtual is None:  # deleted since the event was fired
            _LOGGER.debug("Virtual %s is gone, not publishing its config", virtual_id)
            return
        self._publish_virtual_state(client, virtual_id, "meta", dumps(virtual.config))

    def publish_light_state(self, virtual_id: str, client: mqtt.Client) -> None:
        """Whether the virtual is on, and its color when it has just one."""
        virtual = self._ledfx.virtuals.get(virtual_id)
        if virtual is None:  # deleted since the event was fired
            _LOGGER.debug("Virtual %s is gone, not publishing its state", virtual_id)
            return
        state: _LightState = {"state": "ON" if virtual.active else "OFF"}
        effect = virtual.active_effect
        if isinstance(effect, SingleColorEffect):
            rgb = parse_color(effect.config.color)
            state["color"] = [rgb.red, rgb.green, rgb.blue]
        self._publish_virtual_state(client, virtual_id, "state", json.dumps(state))

    def publish_audio_input_changed(self, client, event):
        self._publish_state(
            client,
            "select/ledfxaudio/state",
            event.audio_input_device_name,
        )

    def _publish_audio_selector(
        self, client: mqtt.Client, hass_device: _HassDevice
    ) -> None:
        """Tell Home Assistant which inputs there are. Publishing it again
        replaces the options."""
        client.publish(
            f"{self.config.topic}/select/ledfxaudio/config",
            json.dumps(
                {
                    "~": f"{self.config.topic}/select/ledfxaudio",
                    "name": "Audio Selector",
                    "unique_id": "ledfxaudio",
                    "cmd_t": "~/set",
                    "stat_t": "~/state",
                    "icon": "mdi:volume-high",
                    "options": [*AudioInputSource.input_devices().values()],
                    "entity_category": "config",
                    "device": hass_device,
                }
            ),
        )

    def _publish_audio_input(self, client: mqtt.Client) -> None:
        """Tell Home Assistant which input is chosen."""
        # HA's MQTT select reads "None" as no option, for no device set or
        # one that is not an input now.
        audio = self._ledfx.config.audio
        index = AudioInputSource.index_now(audio)
        name = audio.audio_device_name
        if name and network_audio_source(name) is None:
            # A local input's index moves too, and with no audio source running
            # the stored one stays as it was.
            found = AudioInputSource.find_stored_input(
                name, audio.audio_device_id, audio.audio_device
            )
            browser = name.startswith(f"{WEB_AUDIO}:")
            if browser and found is not None and found.full_name != name:
                found = None  # "phone2" is not the "phone" that left
            if found is not None:
                index = found.index
            elif self._ledfx.audio_service.source is None or browser:
                # With a source, a sound card's stored index is that of the
                # stand-in. A browser that left leaves another input there.
                index = None
        device_name = "None"
        if index is not None:
            device_name = AudioInputSource.input_devices().get(index, "None")
        self._publish_state(client, "select/ledfxaudio/state", device_name)

    def _publish_scene_selector(self, client: mqtt.Client) -> None:
        """Tell Home Assistant which scenes there are, by name, and which one
        is chosen. Publishing it again replaces the options."""
        client.publish(
            f"{self.config.topic}/select/ledfxsceneselect/config",
            json.dumps(
                {
                    "~": f"{self.config.topic}/select/ledfxsceneselect",
                    "name": "Scene Selector",
                    "unique_id": "ledfxsceneselect",
                    "cmd_t": "~/set",
                    "stat_t": "~/state",
                    "icon": "mdi:image-multiple-outline",
                    "options": self._ledfx.scenes.names(),
                    "entity_category": "config",
                    "device": self._hass_device(),
                }
            ),
        )
        # After the options: HA refuses a state that is not one of them.
        self._publish_selected_scene(client)

    def _publish_selected_scene(self, client: mqtt.Client) -> None:
        """Tell Home Assistant the name of the scene activated last."""
        selected = self._ledfx.scenes.last_activated()
        self._publish_state(
            client,
            "select/ledfxsceneselect/state",
            # HA's MQTT select reads "None" as no option.
            "None" if selected is None else selected.name,
        )

    def _chosen_preset(self, effect_type: str, choice: str) -> dict[str, object] | None:
        """The settings of the preset chosen for a light: the one with that id,
        else the user's with that name. Home Assistant is offered the id of a
        built-in one, and _offered_user_presets."""
        presets = self._ledfx.presets
        settings = presets.resolve(effect_type, choice)
        if settings is not None:
            return settings
        offered = self._offered_user_presets(effect_type)
        preset_id = offered.get(choice) or presets.id_of_name(effect_type, choice)
        return None if preset_id is None else presets.resolve(effect_type, preset_id)

    def _offered_user_presets(self, effect_type: str) -> dict[str, str]:
        """What a light offers for each of the user's presets, with its id: the
        name, or "<name> (preset)" when the name means something else there. No two
        are the same: a preset that is really called that keeps its name."""
        user_presets = self._ledfx.config.user_presets.get(effect_type, {})
        names = {preset_id: preset.name for preset_id, preset in user_presets.items()}
        taken = [*self._effect_types_by_name(), *names.values()]
        for preset_id, name in names.items():
            if self._is_other_choice(effect_type, name):
                names[preset_id] = first_free_name(f"{name} (preset)", taken)
                taken.append(names[preset_id])
        return {name: preset_id for preset_id, name in names.items()}

    def _offered_presets(self, effect_type: str) -> dict[str, str]:
        """What a light offers once an effect is chosen: the presets of that, each
        with its id."""
        built_in = {
            preset_id: preset_id for preset_id in ledfx_presets.get(effect_type, {})
        }
        return built_in | self._offered_user_presets(effect_type)

    def _preset_shown(self, virtual_id: str, choice: str) -> str | None:
        """The effect type whose preset choice is, if Home Assistant shows the light
        with the presets of one. That goes by what was announced last: LedFx can have
        changed the effect since."""
        announced = self._announced_lights.get(virtual_id)
        if announced is None or announced.presets_of is None:
            return None
        offered = self._offered_presets(announced.presets_of)
        return announced.presets_of if choice in offered else None

    def _is_other_choice(self, effect_type: str, text: str) -> bool:
        """Whether text chooses an effect type, a built-in preset of this one,
        or the way back to the effect types."""
        return (
            text == _BACK
            or self._effect_type_of(text) is not None
            or self._ledfx.presets.resolve(effect_type, text, "ledfx_presets")
            is not None
        )

    def _chosen_scene_id(self, choice: str, payload: object) -> str:
        """The id of the scene chosen in the selector: the one with that name,
        else what a script means with it: an id, or a name in another
        spelling. A script may send it as a JSON string, in quotes: payload is
        then what stands in them."""
        scene_id = self._ledfx.scenes.id_of_name(choice)
        if scene_id is None and isinstance(payload, str):
            choice = payload
            scene_id = self._ledfx.scenes.id_of_name(choice)
        return scene_id or self._ledfx.scenes.id_of_typed(choice) or choice

    def _handle_connect(self, client: mqtt.Client) -> None:
        """Loop only: the client connected to the broker."""
        # paho reconnects on its own and reports each connection: replace
        # the listeners rather than add another set.
        self._remove_listeners()
        # A connection announces everything: an answer still waiting would
        # repeat it.
        self._cancel_answer()
        # The broker forgets the subscriptions of a client that disconnects.
        self._subscribed.clear()
        self._announced_lights.clear()
        total_pixels = 0
        for device in self._ledfx.devices.values():
            total_pixels += device.pixel_count
        active_pixels = 0
        for virtual in self._ledfx.virtuals.values():
            if virtual.active:
                active_pixels += virtual.pixel_count
        _LOGGER.debug("active_pixels/total_pixels:%s/%s", active_pixels, total_pixels)
        # ToDo create sensor with total_pixels

        # Events
        def publish_scene_actived(event):
            self._publish_selected_scene(client)

        def publish_global_paused_state(event):
            paused_state = "OFF"
            if self._ledfx.virtuals.paused:
                paused_state = "OFF"
            else:
                paused_state = "ON"
            self._publish_state(
                client,
                "switch/ledfxplay/state",
                paused_state,
            )

        def publish_paused_state(event):
            self.publish_light_state(event.virtual_id, client)

        self._listeners.append(
            self._ledfx.events.add_listener(
                publish_scene_actived,
                Event.SCENE_ACTIVATED,
            )
        )

        def publish_color(event: EffectSetEvent | EffectClearedEvent) -> None:
            # Any effect, or none: a light loses its color when Single Color
            # ends.
            self.publish_light_state(event.virtual_id, client)

        self._listeners.append(
            self._ledfx.events.add_listener(publish_color, Event.EFFECT_SET)
        )
        self._listeners.append(
            self._ledfx.events.add_listener(publish_color, Event.EFFECT_CLEARED)
        )

        def virtual_config_updated(event: VirtualConfigUpdateEvent) -> None:
            self._keep_light_up_to_date(client, event.virtual_id)
            self.publish_virtual_config(event.virtual_id, client)

        self._listeners.append(
            self._ledfx.events.add_listener(
                virtual_config_updated, Event.VIRTUAL_CONFIG_UPDATE
            )
        )

        def resource_changed(event: ResourceChangedEvent) -> None:
            # The virtuals of a new device say no more than this.
            if event.resource == Resource.VIRTUAL and event.id is not None:
                self._keep_light_up_to_date(client, event.id)
            elif event.resource == Resource.EFFECT:
                self._offer_effects_again(client)
            elif event.resource == Resource.AUDIO_DEVICE:
                # A choice can keep the index of the one before it, which
                # sends no device change.
                self._publish_audio_input(client)
            elif event.resource == Resource.SYSTEM:
                self._publish_lights_switch(client)

        self._listeners.append(
            self._ledfx.events.add_listener(resource_changed, Event.RESOURCE_CHANGED)
        )

        self._listeners.append(
            self._ledfx.events.add_listener(
                publish_global_paused_state, Event.GLOBAL_PAUSE
            )
        )

        self._listeners.append(
            self._ledfx.events.add_listener(publish_paused_state, Event.VIRTUAL_PAUSE)
        )

        self._listeners.append(
            self._ledfx.events.add_listener(
                lambda event: self.publish_audio_input_changed(client, event),
                Event.AUDIO_INPUT_DEVICE_CHANGED,
            )
        )

        def inputs_changed(event: Event) -> None:
            self._publish_audio_selector(client, self._hass_device())
            self._publish_audio_input(client)

        self._listeners.append(
            self._ledfx.events.add_listener(
                inputs_changed, Event.AUDIO_DEVICE_LIST_CHANGED
            )
        )

        def remove_light(event: VirtualRemovedEvent) -> None:
            self._remove_light(client, event.virtual_id)

        self._listeners.append(
            self._ledfx.events.add_listener(remove_light, Event.VIRTUAL_REMOVED)
        )

        def publish_scene_names(event: Event) -> None:
            self._publish_scene_selector(client)

        self._listeners.append(
            self._ledfx.events.add_listener(
                publish_scene_names, Event.SCENE_NAMES_CHANGED
            )
        )

        def helpers_may_have_changed(event: Event) -> None:
            self._follow_helpers(client)

        for cause in (
            Event.EFFECT_SET,
            Event.EFFECT_UPDATED,
            Event.EFFECT_CLEARED,
            Event.VIRTUAL_REMOVED,
            Event.RESOURCE_CHANGED,
        ):
            self._listeners.append(
                self._ledfx.events.add_listener(helpers_may_have_changed, cause)
            )

        for status_topic in self._home_assistant_status_topics():
            self._subscribe(client, status_topic)
        self._remove_lights_of_old_ids(client)
        self._remove_lights_left_over(client)
        self._announce(client)

    def _home_assistant_status_topics(self) -> set[str]:
        """Where Home Assistant says that it has started. Its default does not
        follow the discovery prefix, so a user with another prefix may have
        it on either."""
        return {"homeassistant/status", f"{self.config.topic}/status"}

    def _hass_device(self) -> _HassDevice:
        """The Home Assistant device that every entity of LedFx belongs to."""
        address = get_primary_ip() or "127.0.0.1"
        return {
            "identifiers": ["yzlights"],
            "configuration_url": f"http://{address}:{self._ledfx.port}/#/settings",
            "name": "LedFx",
            "model": "BladeMOD",
            "manufacturer": "Yeon",
            "sw_version": f"{PROJECT_VERSION}",
        }

    def _announce(self, client: mqtt.Client) -> None:
        """Tell Home Assistant every entity there is, and listen for their
        commands. Announcing again replaces what Home Assistant knows."""
        hass_device = self._hass_device()

        # SENSOR
        self._subscribe(client, f"{self.config.topic}/sensor/ledfxpixelsensor/set")
        client.publish(
            f"{self.config.topic}/sensor/ledfxpixelsensor/config",
            json.dumps(
                {
                    "~": f"{self.config.topic}/sensor/ledfxpixelsensor",
                    "name": "Used Pixels",
                    "unique_id": "ledfxpixelsensor",
                    "entity_category": "diagnostic",
                    "cmd_t": "~/set",
                    "stat_t": "~/state",
                    "icon": "mdi:led-variant-outline",
                    "device": hass_device,
                }
            ),
        )

        # SCENE SELECTOR
        self._subscribe(client, f"{self.config.topic}/select/ledfxsceneselect/set")
        self._publish_scene_selector(client)

        # AUDIO SELECTOR
        self._subscribe(client, f"{self.config.topic}/select/ledfxaudio/set")
        self._publish_audio_selector(client, hass_device)

        # TRANSITION TYPE
        self._subscribe(client, f"{self.config.topic}/select/ledfxtransitiontype/set")
        client.publish(
            f"{self.config.topic}/select/ledfxtransitiontype/config",
            json.dumps(
                {
                    "~": f"{self.config.topic}/select/ledfxtransitiontype",
                    "name": "Transition Type",
                    "unique_id": "ledfxtransitiontype",
                    "cmd_t": "~/set",
                    "stat_t": "~/state",
                    "icon": "mdi:transfer-right",
                    "entity_category": "config",
                    "options": [
                        "Add",
                        "Dissolve",
                        "Push",
                        "Slide",
                        "Iris",
                        "Through White",
                        "Through Black",
                        "None",
                    ],
                    "device": hass_device,
                }
            ),
        )

        # TRANSITION TIME
        self._subscribe(client, f"{self.config.topic}/number/ledfxtransitiontime/set")
        client.publish(
            f"{self.config.topic}/number/ledfxtransitiontime/config",
            json.dumps(
                {
                    "~": f"{self.config.topic}/number/ledfxtransitiontime",
                    "name": "Transition_Time",
                    "unique_id": "ledfxtransitiontime",
                    "cmd_t": "~/set",
                    "stat_t": "~/state",
                    "icon": "mdi:camera-timer",
                    "min": 0,
                    "max": 5,
                    "step": 0.1,
                    "unit_of_measurement": "s",
                    "entity_category": "config",
                    "device": hass_device,
                }
            ),
        )

        # SWITCHES
        self._subscribe(client, f"{self.config.topic}/switch/ledfxlights/set")
        client.publish(
            f"{self.config.topic}/switch/ledfxlights/config",
            json.dumps(
                {
                    "~": f"{self.config.topic}/switch/ledfxlights",
                    "name": SWITCHES["ledfxlights"],
                    "unique_id": "ledfxlights",
                    "cmd_t": "~/set",
                    "stat_t": "~/state",
                    "icon": "mdi:lightbulb-group",
                    "device": hass_device,
                }
            ),
        )
        self._subscribe(client, f"{self.config.topic}/switch/ledfxplay/set")
        client.publish(
            f"{self.config.topic}/switch/ledfxplay/config",
            json.dumps(
                {
                    "~": f"{self.config.topic}/switch/ledfxplay",
                    "name": SWITCHES["ledfxplay"],
                    "unique_id": "ledfxplay",
                    "cmd_t": "~/set",
                    "stat_t": "~/state",
                    "icon": "mdi:broadcast",
                    "device": hass_device,
                }
            ),
        )

        # Create Virtuals as Light in HomeAssistant
        for virtual in self._ledfx.virtuals.values():
            if self._has_light(virtual):
                self._announce_light(client, virtual, None, hass_device)
        self._publish_states(client)

    def _effect_types_by_name(self) -> dict[str, str]:
        """What a light can be told to run: a built-in effect by its type, one
        that somebody saved by its name."""
        built_in = {type_id: type_id for type_id in self._ledfx.effects.classes()}
        saved = {
            effect.NAME: type_id
            for type_id, effect in self._ledfx.effects.saved_types().items()
        }
        return {**saved, **built_in}

    def _effect_type_of(self, choice: str) -> str | None:
        """The effect type that a choice means, if any. A script may still send the
        old name of one, unless somebody saved an effect with that name."""
        effect_types = self._effect_types_by_name()
        return effect_types.get(choice) or effect_types.get(current_effect_type(choice))

    def _effect_list(self) -> list[str]:
        """The effects that Home Assistant offers for a light. It puts the one
        chosen into command_template as it is, so a quote in a name is escaped
        here."""
        built_in = list(self._ledfx.effects.classes())
        saved = self._effect_types_by_name().keys() - built_in
        return built_in + sorted(
            json.dumps(name, ensure_ascii=False)[1:-1] for name in saved
        )

    def _offer_effects_again(self, client: mqtt.Client) -> None:
        """An effect was saved, renamed or deleted: tell Home Assistant, but for a
        light that shows the presets of an effect."""
        for virtual_id, announced in list(self._announced_lights.items()):
            virtual = self._ledfx.virtuals.get(virtual_id)
            if virtual is not None and announced.presets_of is None:
                self._announce_light(client, virtual, None, self._hass_device())

    def _keep_light_up_to_date(self, client: mqtt.Client, virtual_id: str) -> None:
        """Announce a virtual's light when the virtual is new, and again when
        its name or icon changed."""
        virtual = self._ledfx.virtuals.get(virtual_id)
        if virtual is None:  # deleted since the event was fired
            return
        announced = self._announced_lights.get(virtual_id)
        if not self._has_light(virtual):
            if announced is not None:
                self._remove_light(client, virtual_id)
            return
        config = virtual.config
        if announced is None:
            presets_of = None
        elif (announced.name, announced.icon_name) != (config.name, config.icon_name):
            presets_of = announced.presets_of
        else:
            return
        self._announce_light(client, virtual, presets_of, self._hass_device())
        if announced is None:
            self.publish_virtual_config(virtual_id, client)
            self.publish_light_state(virtual_id, client)

    def _has_light(self, virtual: "Virtual") -> bool:
        """The helpers of Blenders have none."""
        return virtual.id not in self._helpers

    def _follow_helpers(self, client: mqtt.Client) -> None:
        """Change the lights after a wait, unless all is as before by then."""
        if self._ledfx.virtuals.blender_helpers() == self._helpers:
            self._cancel_change()
        elif self._waiting_change is None:
            self._waiting_change = self._ledfx.loop.call_later(
                HELPERS_WAIT, self._change_helpers, client
            )

    def _change_helpers(self, client: mqtt.Client) -> None:
        self._waiting_change = None
        before = self._helpers
        self._helpers = self._ledfx.virtuals.blender_helpers()
        for virtual_id in sorted(before ^ self._helpers):
            self._keep_light_up_to_date(client, virtual_id)

    def _cancel_change(self) -> None:
        if self._waiting_change is not None:
            self._waiting_change.cancel()
            self._waiting_change = None

    def _announce_light(
        self,
        client: mqtt.Client,
        virtual: "Virtual",
        presets_of: str | None,
        hass_device: _HassDevice,
    ) -> None:
        """What Home Assistant offers as the light's effects are the presets of the
        effect type presets_of, or the effects when that is None."""
        if presets_of is None:
            effect_list = self._effect_list()
        else:
            effect_list = [_BACK, *self._offered_presets(presets_of)]
        self._subscribe(client, f"{self.config.topic}/light/{virtual.id}/set")
        self._announced_lights[virtual.id] = _AnnouncedLight(
            virtual.config.name, virtual.config.icon_name, presets_of
        )
        icon = virtual.config.icon_name
        if not icon.startswith("mdi:"):
            icon = "mdi:led-strip"
        client.publish(
            f"{self.config.topic}/light/{virtual.id}/config",
            json.dumps(
                {
                    "~": f"{self.config.topic}/light/{virtual.id}",
                    "name": "⮑ " + virtual.config.name,
                    "unique_id": virtual.id,
                    "cmd_t": "~/set",
                    "stat_t": "~/state",
                    "state_template": "{{ value_json.state | lower }}",
                    "state_value_template": "{{ value_json.state | lower }}",
                    "schema": "template",
                    "brightness": False,
                    "enabled_by_default": True,
                    "command_on_template": command_template,
                    "command_off_template": '{"state": "off"}',
                    "red_template": _color_template(0),
                    "green_template": _color_template(1),
                    "blue_template": _color_template(2),
                    "json_attributes_topic": "~/meta",
                    "icon": icon,
                    "effect": True,
                    "effect_list": effect_list,
                    "device": hass_device,
                }
            ),
        )

    def _publish_states(self, client: mqtt.Client) -> None:
        """Tell Home Assistant the state of every entity but the scene
        selector's, which goes with its options."""
        virtual = next(iter(self._ledfx.virtuals.values()), None)
        if virtual is not None:
            self._publish_state(
                client,
                "select/ledfxtransitiontype/state",
                virtual.config.transition_mode,
            )
            self._publish_state(
                client,
                "number/ledfxtransitiontime/state",
                virtual.config.transition_time,
            )
        self._publish_state(
            client,
            "switch/ledfxplay/state",
            "OFF" if self._ledfx.virtuals.paused else "ON",
        )
        self._publish_lights_switch(client)
        self._publish_audio_input(client)
        total_pixels = sum(
            device.pixel_count for device in self._ledfx.devices.values()
        )
        active_pixels = sum(
            virtual.pixel_count
            for virtual in self._ledfx.virtuals.values()
            if virtual.active
        )
        self._publish_state(
            client,
            "sensor/ledfxpixelsensor/state",
            f"{active_pixels} / {total_pixels}",
        )
        for virtual in self._ledfx.virtuals.values():
            self.publish_virtual_config(virtual.id, client)
            self.publish_light_state(virtual.id, client)

    def _publish_lights_switch(self, client: mqtt.Client) -> None:
        self._publish_state(
            client,
            "switch/ledfxlights/state",
            "OFF" if self._ledfx.devices.lights_off else "ON",
        )

    @contextmanager
    def _refusals(self, what: str) -> Generator[None, None, None]:
        """Log a refused change instead of raising: safe mode quietly, a typed
        refusal as a warning. The rest of the with block is skipped. Parse an
        HA payload before entering it: a ValueError here is a bug, not a refusal."""
        try:
            yield
        except SafeMode:
            _LOGGER.debug("Not changing the %s: safe mode", what)
        except (Invalid, NotFound, Conflict) as err:
            _LOGGER.warning("Could not change the %s: %.200s", what, err)
        except Exception:
            _LOGGER.exception("Failed to change the %s", what)

    @staticmethod
    def _settings(what: str, values: Callable[[], object]) -> PluginConfig | None:
        """Parse the settings of an HA payload; a bad payload is one warning
        (a color list with a non-number raises TypeError)."""
        try:
            return PluginConfig.model_validate(values())
        except (ValueError, TypeError) as err:
            _LOGGER.warning("Could not change the %s: %.200s", what, err)
            return None

    def _handle_message(self, client: mqtt.Client, msg: mqtt.MQTTMessage) -> None:
        """Loop only: a message from the current client, which replies go
        through. Anybody can send one of any length, so a warning quotes no more
        than 200 characters of it."""
        _LOGGER.debug(
            "MQTT message incoming: topic %s, payload %s",
            msg.topic,
            msg.payload,
        )
        if msg.topic in self._home_assistant_status_topics():
            # It starts knowing none of LedFx's entities: the broker keeps no
            # announcement for it.
            if msg.payload == b"online":
                self._answer_after_a_wait(client)
            return
        segs = msg.topic.split("/")
        text = payload_text(msg)
        if text is None:
            return
        try:
            payload = json.loads(text)
        except (ValueError, RecursionError):
            # No JSON, or a number too long or lists too deep for Python.
            payload = text

        # React to SET commands
        if segs[3] != "set":
            return
        virtualid = VirtualId(segs[2])

        if virtualid in SWITCHES and payload not in ("ON", "OFF"):
            _LOGGER.warning(
                'The switch "%s" takes ON or OFF, not %.200s',
                SWITCHES[virtualid],
                payload,
            )
            return

        if virtualid == "ledfxlights":
            self._ledfx.devices.set_lights_off(payload == "OFF")
            # Also when nothing changed: Home Assistant waits for the state.
            self._publish_lights_switch(client)
            return

        # React to Global-PlayPause
        if virtualid == "ledfxplay":
            pause = payload == "OFF"
            if self._ledfx.virtuals.paused != pause:
                self._ledfx.virtuals.set_paused(pause)
            # Also when nothing changed: Home Assistant waits for the state.
            self._publish_state(client, f"switch/{virtualid}/state", payload)
            return

        # React to Transition-Type
        if virtualid in self.TRANSITION_MAPPING:
            key = self.TRANSITION_MAPPING[virtualid]
            if key == "transition_time":
                try:
                    val = float(payload)
                except (TypeError, ValueError, OverflowError) as err:
                    _LOGGER.warning("Could not change the transition: %.200s", err)
                    return
            else:
                val = payload

            # Every virtual takes the transition. Build every new config first,
            # so a bad value is one warning and changes no virtual. Nothing runs
            # after this branch, so it can return.
            try:
                changes = [
                    (virtual.id, replace_model(virtual.config, **{key: val}))
                    for virtual in self._ledfx.virtuals.values()
                ]
            except ValueError as err:
                _LOGGER.warning("Could not change the transition: %s", err)
                return
            for virtual_id, config in changes:
                with self._refusals(f"transition of virtual {virtual_id}"):
                    self._ledfx.virtuals.set_config(virtual_id, config)

        # React to Scene-Selector
        elif virtualid == "ledfxsceneselect":
            try:
                self._ledfx.scenes.activate(self._chosen_scene_id(text, payload))
            except SafeMode:
                _LOGGER.debug("Scene %s not activated: safe mode", payload)
            except Conflict as exc:
                _LOGGER.warning("No scene activated: %.500s", exc.detail)

        # React to Audio-Selector
        elif virtualid == "ledfxaudio":
            _LOGGER.debug("AUDIO DEVICE BROOOO: %s", payload)
            index = -1
            for key, value in AudioInputSource.input_devices().items():
                if str(payload) == value:
                    index = key

            if index == -1:
                return

            with self._refusals("audio device"):
                self._ledfx.audio_service.select_device(index)
            return

        # React to Virtuals
        elif isinstance(payload, dict):
            virtual = self._ledfx.virtuals.get(virtualid)
            if virtual:
                # SET VIRTUAL COLOR
                color = payload.get("color", None)

                if color is not None:
                    what = f"color of virtual {virtualid}"
                    settings = self._settings(
                        what, lambda: {"color": coerce_color(color)}
                    )
                    if settings is not None:
                        with self._refusals(what):
                            self._ledfx.virtuals.set_effect(
                                virtualid, "single_color", settings
                            )
                else:
                    _LOGGER.debug("COLOR: %s", color)

                # Handle effect selection. A preset leaves what HA offers as it is.
                offers_others = False
                presets_of: str | None = None
                selected_effect_or_preset = payload.get("effect")
                if selected_effect_or_preset is not None and not isinstance(
                    selected_effect_or_preset, str
                ):
                    # Skip only the selection: the state below still applies.
                    _LOGGER.warning(
                        "Ignoring a malformed effect for virtual %s: %.200r",
                        virtualid,
                        selected_effect_or_preset,
                    )
                    selected_effect_or_preset = None
                if selected_effect_or_preset:
                    type_of_preset = self._preset_shown(
                        virtualid, selected_effect_or_preset
                    )
                    selected_type = self._effect_type_of(selected_effect_or_preset)
                    if selected_effect_or_preset == _BACK:
                        offers_others = True
                    elif type_of_preset is None and selected_type is not None:
                        # If an effect is selected, show its presets
                        offers_others = True
                        presets_of = selected_type
                        what = f"effect of virtual {virtualid}"
                        settings = self._settings(
                            what, lambda: payload.get("effect_config", {})
                        )
                        if settings is not None:
                            with self._refusals(what):
                                self._ledfx.virtuals.set_effect(
                                    virtualid,
                                    selected_type,
                                    settings,
                                )
                    else:
                        # If a preset is selected, apply it
                        effect_type = type_of_preset or getattr(
                            virtual.active_effect, "type", ""
                        )
                        preset_config = self._chosen_preset(
                            effect_type, selected_effect_or_preset
                        )
                        if preset_config is not None:
                            what = f"preset of virtual {virtualid}"
                            settings = self._settings(what, lambda: preset_config)
                            if settings is not None:
                                with self._refusals(what):
                                    self._ledfx.virtuals.set_effect(
                                        virtualid, effect_type, settings
                                    )

                # SET VIRTUAL ACTIVE. Only a command with a state changes it,
                # whatever became of the color or effect. It comes last, so
                # "off" wins over an effect that activated the virtual, and
                # "on" with a new effect does not first restore the old one.
                if "state" in payload:
                    with self._refusals(f"state of virtual {virtualid}"):
                        self._ledfx.virtuals.set_active(
                            virtualid, payload["state"] == "on"
                        )

                if offers_others and self._has_light(virtual):
                    self._announce_light(
                        client, virtual, presets_of, self._hass_device()
                    )

        # client.publish(
        #     f"{self.config.topic}/light/{virtualid}/state",
        #     msg.payload,
        # )

    # Clean up HomeAssistant
    async def on_delete(self):
        """Clear LedFx's discovery entries from Home Assistant. The manager
        has deactivated the integration first, so this connects again, only
        to publish the clean-up."""
        if not self._mqtt.has_connected:
            return  # never connected (e.g. created inactive): nothing in HA
        try:
            client = await self._mqtt.connect_to_publish(
                self.config.ip_address,
                self.config.port,
                self.config.username,
                self.config.password,
                tls=TlsSettings(
                    enabled=self.config.tls,
                    ca_certificate=self.config.ca_certificate,
                ),
            )
        except TlsSettingsError as error:
            _LOGGER.warning(
                "Could not reach the MQTT broker at %s to remove LedFx "
                "from Home Assistant: %s",
                self._shown_address(),
                error,
            )
            return
        if client is None:
            _LOGGER.warning(
                "Could not reach the MQTT broker at %s to remove LedFx "
                "from Home Assistant",
                self._shown_address(),
            )
            return
        removals: list[Message] = []
        for entity in (
            "light/ledfxscene",
            "light/ledfxtransition",
            "select/ledfxaudio",
            "select/ledfxsceneselect",
            "select/ledfxtransitiontype",
            "number/ledfxtransitiontime",
            "sensor/ledfxpixelsensor",
            "switch/ledfxlights",
            "switch/ledfxplay",
        ):
            removals.append(Message(f"{self.config.topic}/{entity}/config", "{}"))
            removals.append(self._forget_state(f"{entity}/state"))
        virtual_ids = {virtual.id for virtual in self._ledfx.virtuals.values()}
        for virtual_id in sorted(virtual_ids | self._virtuals_with_states):
            removals += self._removal_of_light(virtual_id)
        try:
            unconfirmed = await self._mqtt.publish_confirmed(client, removals)
        finally:
            # Not waited for: paho's thread may be stuck, and LedFx's exit would
            # wait too. Once told to stop, it sends no message again.
            self._mqtt.stop_in_background()
        if unconfirmed:
            prefix = f"{self.config.topic}/"
            entities = {
                message.topic.removeprefix(prefix).rpartition("/")[0]
                for message in unconfirmed
            }
            _LOGGER.warning(
                "The MQTT broker at %s did not confirm that these were removed "
                "from Home Assistant, which may still show them: %s",
                self._shown_address(),
                ", ".join(sorted(entities)),
            )

    def _answer_after_a_wait(self, client: mqtt.Client) -> None:
        """Loop only: announce everything to Home Assistant after a random
        wait. Another "online" meanwhile replaces the answer waiting."""
        self._cancel_answer()
        self._waiting_answer = self._ledfx.loop.call_later(
            answer_delay(), self._answer, client
        )

    def _answer(self, client: mqtt.Client) -> None:
        self._waiting_answer = None
        if not client.is_connected():
            # Paho would drop it all. The next connection announces everything.
            return
        self._remove_lights_of_old_ids(client)
        self._remove_lights_left_over(client)
        self._announce(client)
        self._forget_old_ids()

    def _cancel_answer(self) -> None:
        if self._waiting_answer is not None:
            self._waiting_answer.cancel()
            self._waiting_answer = None

    def _remove_listeners(self) -> None:
        self._cancel_change()
        for remove_listener in self._listeners:
            remove_listener()
        self._listeners = []

    @override
    async def before_connecting(self) -> None:
        """Let a deleted integration with the same discovery prefix finish its
        clean-up: it would take away what this one announces. One that takes
        longer than CLEAN_UP_WAIT is not waited for."""
        clean_ups = [
            done
            for removed, done in self._ledfx.integrations.being_removed.items()
            if isinstance(removed, MQTT_HASS)
            and removed.config.topic == self.config.topic
        ]
        try:
            async with asyncio.timeout(CLEAN_UP_WAIT):
                for done in clean_ups:
                    await done.wait()
        except TimeoutError:
            _LOGGER.warning(
                "%s connects before the clean-up of a deleted integration has "
                "ended: Home Assistant may miss some of LedFx's entities until "
                "it connects again",
                name_and_id(self.name, self.id),
            )

    async def disconnect(self, msg: str | None = None) -> None:
        self._cancel_answer()
        self._remove_listeners()
        no_newer_activation = await self._mqtt.stop()
        if no_newer_activation:
            await super().disconnect(msg)

    async def connect(self):
        self._cancel_answer()
        self._remove_listeners()  # connecting again replaces the client
        try:
            await self._mqtt.connect(
                self.config.ip_address,
                self.config.port,
                self.config.username,
                self.config.password,
                tls=TlsSettings(
                    enabled=self.config.tls,
                    ca_certificate=self.config.ca_certificate,
                ),
            )
        except TlsSettingsError as error:
            _LOGGER.warning("Home Assistant %s: %s", self.name, error)
            self._give_up(TroubleCode.SETTINGS, error.told)
