import json
import logging
import socket
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import ClassVar

import paho.mqtt.client as mqtt
from pydantic import Field

from ledfx.api.jsonutil import dumps
from ledfx.color import coerce_color, parse_color
from ledfx.configuration.fields import X_REQUIRED, CoercedInt, VirtualIdStr
from ledfx.configuration.models import replace_model
from ledfx.configuration.plugin import PluginConfig, TypedConfig
from ledfx.configuration.presets import resolve_preset
from ledfx.consts import PROJECT_VERSION
from ledfx.effects.audio import AudioInputSource
from ledfx.errors import Conflict, Invalid, NotFound, SafeMode
from ledfx.events import EffectSetEvent, Event, VirtualRemovedEvent
from ledfx.integrations import Integration
from ledfx.integrations.mqtt import MqttClient
from ledfx.presets import ledfx_presets

_LOGGER = logging.getLogger(__name__)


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


def extract_ip():
    st = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        st.connect(("10.255.255.255", 1))
        IP = st.getsockname()[0]
    except Exception:  # noqa: BLE001
        IP = "127.0.0.1"
    finally:
        st.close()
    return IP


class MQTT_HASS(Integration):
    """MQTT HomeAssistant Integration"""

    NAME = "Home Assistant MQTT"
    DESCRIPTION = "MQTT Integration for Home Assistant"

    class Config(PluginConfig):
        name: str = Field(
            "Home Assistant",
            description="Name of this HomeAssistant instance",
            json_schema_extra={X_REQUIRED: True},
        )
        topic: str = Field(
            "homeassistant",
            description="HomeAssistant's discovery prefix",
            json_schema_extra={X_REQUIRED: True},
        )
        ip_address: str = Field(
            "127.0.0.1",
            description="MQTT ip address",
            json_schema_extra={X_REQUIRED: True},
        )
        port: CoercedInt = Field(
            1883,
            description="MQTT port",
            ge=1,
            le=65535,
            json_schema_extra={X_REQUIRED: True},
        )
        username: str = Field("", description="MQTT username")
        password: str = Field("", description="MQTT password")
        description: str = Field(
            "MQTT Integration with auto-discovery", description="Internal Description"
        )

    config = TypedConfig(Config)

    TRANSITION_MAPPING: ClassVar[dict[str, str]] = {
        "ledfxtransitiontype": "transition_mode",
        "ledfxtransitiontime": "transition_time",
    }

    def __init__(self, ledfx, config, active, data):
        super().__init__(ledfx, config, active, data)

        self._ledfx = ledfx
        self._config = config
        self._mqtt = MqttClient(ledfx.loop, self._handle_connect, self._handle_message)
        self._data = []
        self._listeners = []

    def _publish_state(
        self, client: mqtt.Client, topic: str, state: str | float
    ) -> None:
        """Publish a state, for the broker to keep: Home Assistant subscribes
        to an entity's state some time after it has read its announcement.
        LedFx publishes the current one whenever it connects."""
        client.publish(f"{self.config.topic}/{topic}", state, retain=True)

    def _forget_state(self, client: mqtt.Client, topic: str) -> None:
        """Take away the state that the broker keeps."""
        client.publish(f"{self.config.topic}/{topic}", "", retain=True)

    def _remove_light(self, client: mqtt.Client, virtual_id: str) -> None:
        """Take a virtual's light out of Home Assistant."""
        client.publish(f"{self.config.topic}/light/{virtual_id}/config", "")
        self._forget_state(client, f"light/{virtual_id}/state")
        self._forget_state(client, f"light/{virtual_id}/meta")

    def publish_virtual_config(self, virtual_id, client):
        virtual = self._ledfx.virtuals.get(virtual_id)
        if virtual is None:  # deleted since the event was fired
            _LOGGER.debug("Virtual %s is gone, not publishing its config", virtual_id)
            return
        self._publish_state(
            client,
            f"light/{virtual_id}/meta",
            dumps(virtual.config),
        )

    def publish_virtual_paused(self, virtual_id, client):
        virtual = self._ledfx.virtuals.get(virtual_id)
        if virtual is None:  # deleted since the event was fired
            _LOGGER.debug("Virtual %s is gone, not publishing its state", virtual_id)
            return
        paused_state = "OFF"
        if virtual.active:
            paused_state = "ON"
        self._publish_state(
            client,
            f"light/{virtual_id}/state",
            json.dumps({"state": paused_state}),
        )

    def publish_audio_input_changed(self, client, event):
        self._publish_state(
            client,
            "select/ledfxaudio/state",
            event.audio_input_device_name,
        )

    def publish_single_color(self, client: mqtt.Client, event: EffectSetEvent) -> None:
        # Listeners run later on the loop, so the virtual may have moved on to
        # another effect: use the event's effect, and skip it if it is gone.
        effect = self._ledfx.effects.get(event.effect_id)
        color = getattr(getattr(effect, "config", None), "color", None)
        if color is None:
            return
        rgb = parse_color(color)
        self._publish_state(
            client,
            f"light/{event.virtual_id}/state",
            json.dumps(
                {
                    "state": "on",
                    "color": [rgb.red, rgb.green, rgb.blue],
                    "effect": color,
                }
            ),
        )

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

    def _chosen_scene_id(self, msg: mqtt.MQTTMessage, payload: object) -> str:
        """The id of the scene chosen in the selector: the one with that name,
        else the choice itself, which is an id when a script sends one. A
        script may send either as a JSON string, in quotes."""
        choice = msg.payload.decode("utf-8")
        scene_id = self._ledfx.scenes.id_of_name(choice)
        if scene_id is None and isinstance(payload, str):
            choice = payload
            scene_id = self._ledfx.scenes.id_of_name(choice)
        return choice if scene_id is None else scene_id

    def _handle_connect(self, client: mqtt.Client) -> None:
        """Loop only: the client connected to the broker."""
        # paho reconnects on its own and reports each connection: replace
        # the listeners rather than add another set.
        self._remove_listeners()
        total_pixels = 0
        for device in self._ledfx.devices.values():
            total_pixels += device.pixel_count
        active_pixels = 0
        for virtual in self._ledfx.virtuals.values():
            if virtual.active:
                active_pixels += virtual.pixel_count
        _LOGGER.debug("active_pixels/total_pixels:%s/%s", active_pixels, total_pixels)
        # ToDo create sensor with total_pixels

        # Internal State-Handler
        client.subscribe("ledfx/state")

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
            self.publish_virtual_paused(event.virtual_id, client)

        self._listeners.append(
            self._ledfx.events.add_listener(
                publish_scene_actived,
                Event.SCENE_ACTIVATED,
            )
        )

        self._listeners.append(
            self._ledfx.events.add_listener(
                lambda event: self.publish_single_color(client, event),
                Event.EFFECT_SET,
                event_filter={"effect_name": "Single Color"},
            )
        )

        self._listeners.append(
            self._ledfx.events.add_listener(
                lambda event: self.publish_virtual_config(event.virtual_id, client),
                Event.VIRTUAL_CONFIG_UPDATE,
            )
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

        for status_topic in self._home_assistant_status_topics():
            client.subscribe(status_topic)
        self._announce(client)

    def _home_assistant_status_topics(self) -> set[str]:
        """Where Home Assistant says that it has started. Its default does not
        follow the discovery prefix, so a user with another prefix may have
        it on either."""
        return {"homeassistant/status", f"{self.config.topic}/status"}

    def _hass_device(self) -> dict[str, list[str] | str]:
        """The Home Assistant device that every entity of LedFx belongs to."""
        return {
            "identifiers": ["yzlights"],
            "configuration_url": f"http://{extract_ip()}:{self._ledfx.port}/#/Integrations",
            "name": "LedFx",
            "model": "BladeMOD",
            "manufacturer": "Yeon",
            "sw_version": f"{PROJECT_VERSION}",
        }

    def _announce(self, client: mqtt.Client) -> None:
        """Tell Home Assistant every entity there is, and listen for their
        commands. The broker sends the last message back to LedFx, which
        then publishes the states. Announcing again replaces what Home
        Assistant knows."""
        hass_device = self._hass_device()

        # SENSOR
        client.subscribe(f"{self.config.topic}/sensor/ledfxpixelsensor/set")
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
        client.subscribe(f"{self.config.topic}/select/ledfxsceneselect/set")
        self._publish_scene_selector(client)

        # AUDIO SELECTOR
        client.subscribe(f"{self.config.topic}/select/ledfxaudio/set")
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

        # TRANSITION TYPE
        client.subscribe(f"{self.config.topic}/select/ledfxtransitiontype/set")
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
        client.subscribe(f"{self.config.topic}/number/ledfxtransitiontime/set")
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

        # SWITCH
        client.subscribe(f"{self.config.topic}/switch/ledfxplay/set")
        client.publish(
            f"{self.config.topic}/switch/ledfxplay/config",
            json.dumps(
                {
                    "~": f"{self.config.topic}/switch/ledfxplay",
                    "name": "Play / Pause",
                    "unique_id": "ledfxplay",
                    "cmd_t": "~/set",
                    "stat_t": "~/state",
                    "icon": "mdi:play-pause",
                    "device": hass_device,
                }
            ),
        )

        # Create Virtuals as Light in HomeAssistant
        for virtual in self._ledfx.virtuals.values():
            name = virtual.config.name
            if name.startswith("gap-") or name.endswith(
                ("-background", "-mask", "-foreground")
            ):
                continue

            if virtual.config.icon_name.startswith("mdi:"):
                icon = virtual.config.icon_name
            else:
                icon = "mdi:led-strip"
            client.publish(
                f"{self.config.topic}/light/{virtual.id}/config",
                json.dumps(
                    {
                        "~": f"{self.config.topic}/light/{virtual.id}",
                        "name": "⮑ " + name,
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
                        "red_template": "{{ value_json.color[0] }}",
                        "green_template": "{{ value_json.color[1] }}",
                        "blue_template": "{{ value_json.color[2] }}",
                        "effect_template": "{{ value_json.effect }}",
                        "json_attributes_topic": "~/meta",
                        "icon": icon,
                        "effect": True,
                        # "effect_list": list(COLORS.keys()),
                        "effect_list": list(self._ledfx.effects.classes().keys()),
                        "device": hass_device,
                    }
                ),
            )

            client.subscribe(f"{self.config.topic}/light/{virtual.id}/set")
        client.publish("ledfx/state", "HomeAssistant initialized")

    def _publish_states(self, client: mqtt.Client) -> None:
        """Tell Home Assistant the state of every entity."""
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
        # HA's MQTT select reads "None" as no option, for no device set or
        # one that is not an input now.
        device_name = AudioInputSource.input_devices().get(
            self._ledfx.config.audio.audio_device, "None"
        )
        self._publish_state(client, "select/ledfxaudio/state", device_name)
        self._publish_selected_scene(client)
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
            self.publish_virtual_paused(virtual.id, client)

    @contextmanager
    def _refusals(self, what: str) -> Iterator[None]:
        """Log a refused change instead of raising: safe mode quietly, a typed
        refusal as a warning. The rest of the with block is skipped. Parse an
        HA payload before entering it: a ValueError here is a bug, not a refusal."""
        try:
            yield
        except SafeMode:
            _LOGGER.debug("Not changing the %s: safe mode", what)
        except (Invalid, NotFound, Conflict) as err:
            _LOGGER.warning("Could not change the %s: %s", what, err)
        except Exception:
            _LOGGER.exception("Failed to change the %s", what)

    @staticmethod
    def _settings(what: str, values: Callable[[], object]) -> PluginConfig | None:
        """Parse the settings of an HA payload; a bad payload is one warning
        (a colour list with a non-number raises TypeError)."""
        try:
            return PluginConfig.model_validate(values())
        except (ValueError, TypeError) as err:
            _LOGGER.warning("Could not change the %s: %s", what, err)
            return None

    def _handle_message(self, client: mqtt.Client, msg: mqtt.MQTTMessage) -> None:
        """Loop only: a message from the current client, which replies go
        through."""
        _LOGGER.debug(
            "MQTT-Message incoming: \n[MQTT    ] Topic: %s\n[MQTT    ] Payload: %s",
            msg.topic,
            msg.payload,
        )
        if msg.topic in self._home_assistant_status_topics():
            # It starts knowing none of LedFx's entities: the broker keeps no
            # announcement for it.
            if msg.payload == b"online":
                self._announce(client)
            return
        segs = msg.topic.split("/")
        try:
            payload = json.loads(msg.payload)
        except json.decoder.JSONDecodeError:
            payload = msg.payload.decode("utf-8")

        # React to Internal State-Handler
        if segs[0] == "ledfx":
            if payload == "HomeAssistant initialized":
                self._publish_states(client)
            return

        # React to SET commands
        if segs[3] != "set":
            return
        virtualid = segs[2]

        # React to Global-PlayPause
        if virtualid == "ledfxplay":
            # _LOGGER.info("Paused: %s%s", self._ledfx.virtuals.paused, payload)
            self._ledfx.virtuals.pause_all()
            paused_state = "OFF"
            if self._ledfx.virtuals.paused:
                paused_state = "OFF"
            else:
                paused_state = "ON"
            self._publish_state(
                client,
                f"switch/{virtualid}/state",
                paused_state,
            )
            return

        # React to Transition-Type
        if virtualid in self.TRANSITION_MAPPING:
            key = self.TRANSITION_MAPPING[virtualid]
            if key == "transition_time":
                try:
                    val = float(payload)
                except (TypeError, ValueError) as err:
                    _LOGGER.warning("Could not change the transition: %s", err)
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
                self._ledfx.scenes.activate(self._chosen_scene_id(msg, payload))
            except SafeMode:
                _LOGGER.debug("Scene %s not activated: safe mode", payload)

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
                    what = f"colour of virtual {virtualid}"
                    settings = self._settings(
                        what, lambda: {"color": coerce_color(color)}
                    )
                    if settings is not None:
                        with self._refusals(what):
                            self._ledfx.virtuals.set_effect(
                                VirtualIdStr(virtualid), "singleColor", settings
                            )
                else:
                    _LOGGER.debug("COLOR: %s", color)

                # Handle effect selection. effect_list stays None when HA's
                # light config is not to be republished (a preset).
                effect_list: list[str] | None = None
                selected_effect_or_preset = payload.get("effect")
                if selected_effect_or_preset is not None and not isinstance(
                    selected_effect_or_preset, str
                ):
                    # Skip only the selection: the state below still applies.
                    _LOGGER.warning(
                        "Ignoring a malformed effect for virtual %s: %r",
                        virtualid,
                        selected_effect_or_preset,
                    )
                    selected_effect_or_preset = None
                if selected_effect_or_preset:
                    if selected_effect_or_preset == "back":
                        effect_list = list(self._ledfx.effects.classes().keys())
                    elif selected_effect_or_preset in self._ledfx.effects.classes():
                        # If an effect is selected, show its presets
                        system_presets = ledfx_presets.get(
                            selected_effect_or_preset, {}
                        )
                        user_presets = self._ledfx.config.user_presets.get(
                            selected_effect_or_preset, {}
                        )
                        effect_list = (
                            ["back"]
                            + list(system_presets.keys())
                            + list(user_presets.keys())
                        )
                        what = f"effect of virtual {virtualid}"
                        settings = self._settings(
                            what, lambda: payload.get("effect_config", {})
                        )
                        if settings is not None:
                            with self._refusals(what):
                                self._ledfx.virtuals.set_effect(
                                    VirtualIdStr(virtualid),
                                    selected_effect_or_preset,
                                    settings,
                                )
                    else:
                        # If a preset is selected, apply it
                        effect_type = getattr(virtual.active_effect, "type", "")
                        preset_config = resolve_preset(
                            effect_type,
                            selected_effect_or_preset,
                            user_presets=self._ledfx.config.user_presets,
                            effects=self._ledfx.effects,
                        )
                        if preset_config is not None:
                            what = f"preset of virtual {virtualid}"
                            settings = self._settings(what, lambda: preset_config)
                            if settings is not None:
                                with self._refusals(what):
                                    self._ledfx.virtuals.set_effect(
                                        VirtualIdStr(virtualid), effect_type, settings
                                    )

                # SET VIRTUAL ACTIVE. Only a command with a state changes it,
                # whatever became of the colour or effect. It comes last, so
                # "off" wins over an effect that activated the virtual, and
                # "on" with a new effect does not first restore the old one.
                if "state" in payload:
                    with self._refusals(f"state of virtual {virtualid}"):
                        self._ledfx.virtuals.set_active(
                            VirtualIdStr(virtualid), payload["state"] == "on"
                        )

                if effect_list is None:
                    return
                name = virtual.config.name
                if name.startswith("gap-") or name.endswith(
                    ("-background", "-mask", "-foreground")
                ):
                    return

                if virtual.config.icon_name.startswith("mdi:"):
                    icon = virtual.config.icon_name
                else:
                    icon = "mdi:led-strip"
                client.publish(
                    f"{self.config.topic}/light/{virtual.id}/config",
                    json.dumps(
                        {
                            "~": f"{self.config.topic}/light/{virtual.id}",
                            "name": "⮑ " + name,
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
                            "red_template": "{{ value_json.color[0] }}",
                            "green_template": "{{ value_json.color[1] }}",
                            "blue_template": "{{ value_json.color[2] }}",
                            "effect_template": "{{ value_json.effect }}",
                            "json_attributes_topic": "~/meta",
                            "icon": icon,
                            "effect": True,
                            # "effect_list": list(COLORS.keys()),
                            "effect_list": effect_list,
                            "device": self._hass_device(),
                        }
                    ),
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
        client = await self._mqtt.connect_to_publish(
            self.config.ip_address,
            self.config.port,
            self.config.username,
            self.config.password,
        )
        if client is None:
            _LOGGER.warning(
                "Could not reach the MQTT broker at %s to remove LedFx "
                "from Home Assistant",
                self.config.ip_address,
            )
            return
        for config_topic in (
            "light/ledfxscene",
            "light/ledfxtransition",
            "select/ledfxaudio",
            "select/ledfxsceneselect",
            "select/ledfxtransitiontype",
            "number/ledfxtransitiontime",
            "sensor/ledfxpixelsensor",
            "switch/ledfxplay",
        ):
            client.publish(f"{self.config.topic}/{config_topic}/config", json.dumps({}))
            self._forget_state(client, f"{config_topic}/state")
        for virtual in self._ledfx.virtuals.values():
            self._remove_light(client, virtual.id)
        # paho sends the queued messages before its disconnect.
        await self._mqtt.stop()

    def _remove_listeners(self) -> None:
        for remove_listener in self._listeners:
            remove_listener()
        self._listeners = []

    async def disconnect(self, msg: str | None = None) -> None:
        self._remove_listeners()
        no_newer_activation = await self._mqtt.stop()
        if no_newer_activation:
            await super().disconnect(msg)

    async def connect(self):
        self._remove_listeners()  # connecting again replaces the client
        await self._mqtt.connect(
            self.config.ip_address,
            self.config.port,
            self.config.username,
            self.config.password,
        )
