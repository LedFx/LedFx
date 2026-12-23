import asyncio

# import numpy as np
# import importlib
# import pkgutil
import logging
import re
from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, Annotated, ClassVar, Literal, NamedTuple

import aiohttp
from pydantic import Field, JsonValue
from typing_extensions import override

from ledfx.configuration.fields import ADVANCED, HIDDEN, X_REQUIRED, CoercedInt, InForms
from ledfx.configuration.plugin import PluginConfig, TypedConfig
from ledfx.devices.addresses import ADDRESS_NOT_FOUND, address_text, look_up
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.effects import Effect
from ledfx.errors import Conflict, NotFound, NotReady, ensure_writable
from ledfx.ids import IdKind, id_from_place, is_id, new_id

# from ledfx.events import Event
from ledfx.integrations import Integration, StoredData, check_host_name, told_of
from ledfx.loop_thread import start_on_loop
from ledfx.messages import Message, Sentence
from ledfx.old_effect_types import filter_with_current_type
from ledfx.trouble import NO_ANSWER, NOT_CONNECTED, TroubleCode
from ledfx.utilities.security_utils import host_for_people

# import time
# import os
# import re

if TYPE_CHECKING:
    from ledfx.scenes import SceneManager

_LOGGER = logging.getLogger(__name__)

# Seconds to wait for QLC+ to answer the close of its websocket.
WEBSOCKET_CLOSE_TIMEOUT = 5
# Seconds from a failed attempt to connect to the next one.
RETRY_AFTER = 5
# Seconds without a word from QLC+ until LedFx asks whether it is still there.
# QLC+ has half of that again to answer.
HEARTBEAT = 10
# Seconds QLC+ has to send its virtual console.
CONSOLE_TIMEOUT = 10
# Seconds QLC+ has to accept the websocket.
WEBSOCKET_OPEN_TIMEOUT = 10


_TOO_OLD = Sentence(
    "qlc_too_old",
    "LedFx needs QLC+ 5.2 or newer, and {address} did not answer as that does.",
)
_ASKS_FOR_LOGIN = Sentence(
    "qlc_asks_for_login",
    "QLC+ at {address} asks for a login, and LedFx can't give one.",
)
_NOT_QLC = Sentence("qlc_not_recognised", "{address} did not answer as QLC+ does.")


class NoConsole(Exception):
    """What answers does not serve a virtual console at /vc.json, as QLC+ does
    from 5.2.0 on."""


# What a widget can be told to do. QLC+ gets 255 for press and on, and 0 for
# release and off.
WidgetAction = Literal["press", "release", "on", "off"]
_SENT_FOR: dict[WidgetAction, int] = {"press": 255, "release": 0, "on": 255, "off": 0}


class ConsoleWidget(NamedTuple):
    """A widget on QLC+'s virtual console that takes a value."""

    id: str
    type: str
    caption: str
    actions: tuple[WidgetAction, ...]


def with_id_of_named_scene(
    event_filter: dict[str, object], scenes: "SceneManager"
) -> dict[str, object]:
    """event_filter, with a scene's name under "scene_id" replaced by its id,
    which is what events carry. The frontend sends the name. A filter that
    holds no scene's name comes back as it is."""
    scene_name = event_filter.get("scene_id")
    if not isinstance(scene_name, str):
        return event_filter
    scene_id = scenes.id_of_name(scene_name)
    if scene_id is None:
        return event_filter
    return {**event_filter, "scene_id": scene_id}


def with_scene_id(
    event_filter: dict[str, object], scenes: "SceneManager"
) -> dict[str, object]:
    """The same, for a filter that may hold a scene's id already: that stays,
    even when another scene has it for a name."""
    scene_id = event_filter.get("scene_id")
    if isinstance(scene_id, str) and scenes.get(scene_id) is not None:
        return event_filter
    return with_id_of_named_scene(event_filter, scenes)


def with_effect_type(event_filter: dict[str, object]) -> dict[str, object]:
    """event_filter, with an effect's name under "effect_name" replaced by its
    type under "effect_type": that stays when the effect is renamed. v1's
    clients send the name. A filter without the name of an effect comes back as
    it is."""
    if "effect_type" in event_filter:
        return filter_with_current_type(event_filter)
    for effect_type, effect in Effect.registry().items():
        if effect.NAME == event_filter.get("effect_name"):
            return _with_setting_replaced(
                event_filter, "effect_name", "effect_type", effect_type
            )
    return event_filter


def with_effect_name(event_filter: dict[str, object]) -> dict[str, object]:
    """The reverse of with_effect_type, for v1's answers."""
    effect_type = event_filter.get("effect_type")
    if "effect_name" in event_filter or not isinstance(effect_type, str):
        return event_filter
    effect = Effect.registry().get(effect_type)
    if effect is None:
        return event_filter
    return _with_setting_replaced(
        event_filter, "effect_type", "effect_name", effect.NAME
    )


def _with_setting_replaced(
    event_filter: dict[str, object], old_name: str, new_name: str, value: object
) -> dict[str, object]:
    """event_filter with another setting in the place of one that it has."""
    return {
        **{
            (new_name if name == old_name else name): stored
            for name, stored in event_filter.items()
        },
        new_name: value,
    }


class StoredEvent(NamedTuple):
    """An event as an integration's data holds it: a list of these. payload has a
    value for each widget: what v1's client sent, or what stored_action makes."""

    event_type: str
    event_filter: dict[str, object] | None
    active: object
    payload: dict[str, object]
    id: str
    """Empty in what older versions stored, until with_ids gives it one."""


def stored_event(entry: object) -> StoredEvent | None:
    """The event that an entry of the stored data holds, or None for a
    damaged entry."""
    if not isinstance(entry, Sequence):
        return None
    match entry:
        case [
            str() as event_type,
            dict() | None as event_filter,
            active,
            dict() as payload,
            *rest,
        ] if len(rest) <= 1:
            match rest:
                case [str() as listener_id] if is_id(IdKind.QLC_LISTENER, listener_id):
                    pass
                case _:
                    listener_id = ""
            return StoredEvent(event_type, event_filter, active, payload, listener_id)
        case _:
            return None


def stored_action(action: WidgetAction) -> dict[str, object]:
    """An action in an event's payload. The number that QLC+ gets for it would
    not tell which action it was. It is a dict, as v1's client can have sent any
    text as a value."""
    return {"action": action}


def action_of(value: object) -> WidgetAction | None:
    """The action that a payload's value is, or None for any other value."""
    match value.get("action") if isinstance(value, dict) else None:
        case "press" | "release" | "on" | "off" as action:
            return action
        case _:
            return None


def sent_value(value: object) -> object:
    """What LedFx sends to QLC+ for a payload's value."""
    action = action_of(value)
    return value if action is None else _SENT_FOR[action]


def level_of(value: object) -> int:
    """The level from 0 to 255 that QLC+ reads in what LedFx sends: v1 stores
    anything. QLC+ takes the last byte of a whole number, and 0 for what is
    none."""
    text = str(sent_value(value))
    if re.fullmatch(r"\s*[+-]?[0-9]{1,10}\s*", text) is None:
        return 0
    number = int(text)
    return number & 0xFF if -(2**31) <= number < 2**31 else 0


class QLC(Integration):
    """QLC+ Integration"""

    beta = False

    # VCWidget::WidgetType values, as /vc.json reports them in "typeId"
    _widget_type_ids: ClassVar[dict[int, str]] = {
        1: "Button",
        2: "Slider",
        9: "Audio Triggers",
    }
    # VCButton::ButtonAction's Flash, as /vc.json reports it in "actionType". A
    # button of any other kind does its work at every number it gets, so letting
    # go of it would be a second press.
    _flash_button = 1
    NAME = "QLC+"
    DESCRIPTION = "Web Api Integration for Q Light Controller Plus"
    TITLE = "QLC+"
    SUMMARY = "Scenes and effects of LedFx press buttons and move sliders in QLC+."

    class Config(PluginConfig):
        name: Annotated[
            str, InForms(help="What you want to call it.", advanced=True)
        ] = Field(
            "QLC+",
            description="Name of this integration instance and associated settings",
            json_schema_extra={X_REQUIRED: True},
        )
        description: Annotated[str, HIDDEN] = Field(
            "Web Api Integration for Q Light Controller Plus",
            description="Description of this integration",
            json_schema_extra={X_REQUIRED: True},
        )
        ip_address: Annotated[
            str,
            InForms(
                title="Address of QLC+",
                help="Of the computer it runs on. 127.0.0.1 is the computer LedFx runs on.",
            ),
        ] = Field(
            "127.0.0.1",
            description="QLC+ ip address",
            json_schema_extra={X_REQUIRED: True},
        )
        port: Annotated[CoercedInt, ADVANCED] = Field(
            9999,
            description="QLC+ port",
            ge=1,
            le=65535,
            json_schema_extra={X_REQUIRED: True},
        )

    config = TypedConfig(Config)

    def __init__(self, ledfx, config, active, data):
        super().__init__(ledfx, config, active, data)

        self._ledfx = ledfx
        self._config = config
        self._client = None
        self._events: list[StoredEvent] = []
        self._listeners = []
        self._connect_task = None
        # Bumped by every connect and disconnect: a connect that resumes after
        # a newer one started, or after a disconnect, gives up.
        self._connect_generation = 0

        self.restore_from_data(data)

    def restore_from_data(self, data: StoredData | None) -> None:
        """Creates the event listeners from saved data. A damaged event is
        logged and left out, and the others load."""
        for entry in data or []:
            event = stored_event(entry)
            if event is None:
                _LOGGER.warning("QLC+ left out a damaged stored event: %s", entry)
                continue
            self.create_event(
                event.event_type,
                event.event_filter,
                event.active,
                event.payload,
                listener_id=event.id,
            )

    @classmethod
    @override
    def with_ids(cls, integration_id: str, data: StoredData) -> StoredData:
        """A damaged event stays as it is, and a second one with the id of
        another gets an id of its own."""
        if not isinstance(data, list):
            return data
        events = [stored_event(entry) for entry in data]
        taken = {event.id for event in events if event is not None}
        seen: set[str] = set()
        data_with_ids: list[object] = []
        for place, (entry, event) in enumerate(zip(data, events, strict=True)):
            if event is None or (event.id and event.id not in seen):
                data_with_ids.append(entry)
            else:
                new = id_from_place(IdKind.QLC_LISTENER, integration_id, place, taken)
                taken.add(new)
                data_with_ids.append(list(event._replace(id=new)))
            if event is not None:
                seen.add(event.id)
        return data_with_ids

    @classmethod
    @override
    def with_scene_ids(cls, data: StoredData, scenes: "SceneManager") -> StoredData:
        """Older versions stored the scene's name in an event, as the frontend
        sent it, and the event was never sent. When there is an event with the
        scene's id too, that one worked, and the one with the name goes. A
        damaged event stays as it is."""
        if not isinstance(data, list):
            return data
        stored_filters = [
            (event.event_type, event.event_filter)
            for event in map(stored_event, data)
            if event is not None
        ]
        updated_data: list[object] = []
        for entry in data:
            event = stored_event(entry)
            if event is None or event.event_filter is None:
                updated_data.append(entry)
                continue
            event_filter = with_scene_id(event.event_filter, scenes)
            if event_filter == event.event_filter:
                updated_data.append(entry)
            elif (event.event_type, event_filter) not in stored_filters:
                updated_data.append(list(event._replace(event_filter=event_filter)))
        return updated_data

    def filter_of_event(
        self, event_type: str, event_filter: dict[str, object]
    ) -> dict[str, object]:
        """The filter of the event a request means: event_filter itself when
        an event has it, else the one with the scene's id or the effect's
        type."""
        if self.find_event(event_type, event_filter) is not None:
            return event_filter
        return with_effect_type(with_scene_id(event_filter, self._ledfx.scenes))

    @property
    @override
    def data(self) -> list[object]:
        """The events as v1 shows them: an effect by its name, an action as the
        number that QLC+ gets, and no id. stored_data has them as they are."""
        return [
            [
                event.event_type,
                with_effect_name(event.event_filter)
                if event.event_filter
                else event.event_filter,
                event.active,
                {
                    widget_id: sent_value(value)
                    for widget_id, value in event.payload.items()
                },
            ]
            for event in self._events
        ]

    @property
    @override
    def stored_data(self) -> list[object]:
        return [list(event) for event in self._events]

    def find_event(
        self, event_type: str, event_filter: dict[str, object] | None
    ) -> StoredEvent | None:
        """The event with this type and filter, or None: there is one at most."""
        for event in self._events:
            if (event.event_type, event.event_filter) == (event_type, event_filter):
                return event
        return None

    def events(self) -> list[StoredEvent]:
        return list(self._events)

    def event_with_id(self, listener_id: str) -> StoredEvent:
        """Raises NotFound when no event has this id."""
        for event in self._events:
            if event.id == listener_id:
                return event
        raise NotFound("Listener", listener_id)

    def save_event(
        self,
        event_type: str,
        event_filter: dict[str, object] | None,
        active: bool,
        payload: dict[str, object],
    ) -> StoredEvent:
        """Send payload to QLC+ on each event of this type and filter while
        active, and store that. It replaces the event they had before, whose id
        stays."""
        ensure_writable(self._ledfx)
        event = self.create_event(event_type, event_filter, active, payload)
        self._ledfx.integrations.store_data(self.id)
        return event

    def change_event(self, event: StoredEvent) -> None:
        """Put event in the place of the one with its id, and store that. No
        other event may have its type and filter. Raises NotFound when no event
        has its id."""
        ensure_writable(self._ledfx)
        self._replace(self.event_with_id(event.id), event)
        self._ledfx.integrations.store_data(self.id)

    def remove_event(
        self, event_type: str, event_filter: dict[str, object] | None
    ) -> None:
        """Delete the event with this type and filter, and store that."""
        ensure_writable(self._ledfx)
        self.delete_event(event_type, event_filter)
        self._ledfx.integrations.store_data(self.id)

    def create_event(
        self,
        event_type: str,
        event_filter: dict[str, object] | None,
        active: object,
        payload: dict[str, object],
        *,
        listener_id: str = "",
    ) -> StoredEvent:
        """Create or update the event with this type and filter. A new one gets
        listener_id, or an id that LedFx makes; one that is there keeps its own."""
        existing = self.find_event(event_type, event_filter)
        if existing is not None:
            event = StoredEvent(event_type, event_filter, active, payload, existing.id)
            self._replace(existing, event)
            return event
        event = StoredEvent(
            event_type,
            event_filter,
            active,
            payload,
            listener_id
            or new_id(IdKind.QLC_LISTENER, [event.id for event in self._events]),
        )
        self._events.append(event)
        self._listen_to(event)
        return event

    def _replace(self, existing: StoredEvent, event: StoredEvent) -> None:
        self._remove_listener(existing.event_type, existing.event_filter)
        self._events[self._events.index(existing)] = event
        self._listen_to(event)

    def _listen_to(self, event: StoredEvent) -> None:
        """Send the event's payload whenever it happens, if it is active."""
        if event.active:
            self._add_listener(event.event_type, event.event_filter, event.payload)
        _LOGGER.info(
            "QLC+ payload linked to event '%s' with filter %s, switched %s",
            event.event_type,
            event.event_filter,
            "on" if event.active else "off",
        )

    def delete_event(self, event_type, event_filter):
        """Completely delete event listener and saved payload from data"""
        # remove listener if it exists
        self._remove_listener(event_type, event_filter)
        # remove event and payload from data
        event = self.find_event(event_type, event_filter)
        if event is not None:
            self._events.remove(event)
        _LOGGER.info(
            "QLC+ payload deleted for event '%s' with filter %s",
            event_type,
            event_filter,
        )

    def _events_of_scene(self, scene_id: str) -> list[StoredEvent]:
        """The events that wait for the scene. One with no filter (stored as
        null) waits for every scene, and is not among them."""
        return [
            event
            for event in self.events()
            if isinstance(event.event_filter, dict)
            and event.event_filter.get("scene_id") == scene_id
        ]

    @override
    def entries_for_scene(self, scene_id: str) -> list[str]:
        """The ids of the events that wait for the scene."""
        return [event.id for event in self._events_of_scene(scene_id)]

    @override
    def forget_scene(self, scene_id: str) -> bool:
        """Delete the events that wait for a deleted scene."""
        events_of_scene = self._events_of_scene(scene_id)
        for event in events_of_scene:
            self.delete_event(event.event_type, event.event_filter)
        return bool(events_of_scene)

    def _remove_listener(self, event_type, event_filter):
        """Internal function to remove ledfx events listener if it exists"""
        for idx, entry in enumerate(self._listeners):
            _event_type, _event_filter, listener = entry
            if (_event_type == event_type) and (_event_filter == event_filter):
                # Call the listener function that removes the listener
                listener()
                del self._listeners[idx]
                break

    def _add_listener(self, event_type, event_filter, qlc_payload):
        """Internal function that links payload to send on the specified event"""

        def make_callback(qlc_payload):
            def callback(_):
                _LOGGER.info(
                    "QLC+ sent payload, triggered by event '%s' with filter %s",
                    event_type,
                    event_filter,
                )
                start_on_loop(self._ledfx.loop, self._send_payload(qlc_payload))

            return callback

        callback = make_callback(qlc_payload)
        listener = self._ledfx.events.add_listener(callback, event_type, event_filter)
        # store "listener", a function to remove the listener later if needed
        self._listeners.append((event_type, event_filter, listener))

    async def console_widgets(self) -> list[ConsoleWidget]:
        """Raises Conflict when it is not connected to QLC+, and NotReady when
        QLC+ does not send its widgets."""
        client = self._client
        if client is None or not client.is_connected():
            raise Conflict(
                Message("qlc_not_connected", "The integration is not connected to QLC+")
            )
        return await self._read_widgets(client)

    async def _read_widgets(self, client: "QLCWebsocketClient") -> list[ConsoleWidget]:
        """Raises as console_widgets does. QLC+ also sends its widgets while the
        websocket is not open."""
        try:
            pages = await client.read_console()
        except (NoConsole, aiohttp.ClientError, TimeoutError, RuntimeError) as e:
            # RuntimeError: its session was closed meanwhile.
            _LOGGER.warning("QLC+ %s did not send its widgets: %r", self.name, e)
            raise NotReady(
                Message("qlc_widgets_not_sent", "QLC+ did not send its widgets")
            ) from e
        if self._client is not client:
            raise Conflict(
                Message(
                    "qlc_disconnected", "The integration was disconnected from QLC+"
                )
            )
        return self._widgets_on(pages)

    async def get_widgets(self) -> list[tuple[str, str, str]]:
        """For v1. Returns a list of widgets as tuples: [(ID, Type, Name),...]. It
        is empty when QLC+ does not send them."""
        client = self._client
        if client is None:
            return []
        try:
            widgets = await self._read_widgets(client)
        except (Conflict, NotReady):
            return []
        return [(widget.id, widget.type, widget.caption) for widget in widgets]

    def _widgets_on(self, pages: list[JsonValue]) -> list[ConsoleWidget]:
        """The widgets that take a value, on pages of the virtual console and
        in the frames on them."""
        widgets: list[ConsoleWidget] = []
        pending = list(pages)
        while pending:
            match pending.pop(0):
                case {"typeId": int() as type_id, "id": int() as widget_id, **rest}:
                    children = rest.get("children")
                    if isinstance(children, list):
                        pending.extend(children)
                    if type_id in self._widget_type_ids:
                        widget_type = self._widget_type_ids[type_id]
                        caption = str(rest.get("caption", ""))
                        actions = self._actions_of(widget_type, rest.get("actionType"))
                        widgets.append(
                            ConsoleWidget(str(widget_id), widget_type, caption, actions)
                        )
                case unknown:
                    _LOGGER.warning(
                        "QLC+ %s: left out a widget it can't read: %s",
                        self.name,
                        unknown,
                    )
        return widgets

    def _actions_of(
        self, widget_type: str, button_kind: JsonValue
    ) -> tuple[WidgetAction, ...]:
        match widget_type:
            case "Button" if button_kind == self._flash_button:
                return ("press", "release")
            case "Button":
                return ("press",)
            case "Audio Triggers":
                return ("on", "off")
            case _:
                return ()

    async def _send_payload(self, qlc_payload):
        """Sends payload of {id:value, ...} pairs to QLC"""
        client = self._client
        for widget_id, value in qlc_payload.items():
            if client is None or self._client is not client:
                return
            try:
                widget_number = int(widget_id)
            except ValueError:
                _LOGGER.warning(
                    "QLC+ value %s not sent: %r is not the id of a widget",
                    value,
                    widget_id,
                )
                continue
            await client.send(f"{widget_number}|{sent_value(value)}")

    async def connect(self):
        self._connect_generation += 1
        generation = self._connect_generation
        # Switched on twice, it would leave its first connection open.
        await self._close_connection()
        check_host_name(self.config.ip_address)
        try:
            domain = await self._find_domain()
        except OutputNotReady:
            # A host that does not resolve is a config error: report it and
            # stop, rather than staying on "connecting".
            # A newer attempt may have connected meanwhile; leave its status.
            if generation == self._connect_generation:
                _LOGGER.warning(
                    "QLC+ %s: the address of %s could not be found",
                    self.name,
                    self._shown_address(),
                )
                self._give_up(
                    TroubleCode.UNKNOWN_HOST, told_of(self.address, ADDRESS_NOT_FOUND)
                )
            return
        if generation != self._connect_generation:
            return
        client = QLCWebsocketClient(domain, self._find_domain, self._connect_failed)
        self._client = client
        self._connect_task = asyncio.create_task(client.connect())
        if await self._connect_task and generation == self._connect_generation:
            await super().connect(f"Connected to QLC+ websocket at {domain}")
            self._connect_task = asyncio.create_task(self._stay_connected(client))

    async def _find_domain(self) -> str:
        """The address and port of QLC+, for a URL. Raises OutputNotReady."""
        ip = await look_up(self.config.ip_address)
        return f"{address_text(ip)}:{self.config.port}"

    async def _stay_connected(self, client: "QLCWebsocketClient") -> None:
        """Connect again each time the connection is lost, until cancelled."""
        try:
            while True:
                await client.wait_until_closed()
                _LOGGER.warning(
                    "QLC+ %s: the connection was lost. Connecting again in %ss",
                    self.name,
                    RETRY_AFTER,
                )
                self._show_connected(False)
                await asyncio.sleep(RETRY_AFTER)
                if not await client.connect():  # cancelled
                    return
                _LOGGER.info("QLC+ %s is connected again", self.name)
                self._show_connected(True)
        except Exception:
            _LOGGER.exception("QLC+ %s does not connect again", self.name)
            self._give_up(TroubleCode.OTHER, told_of(self.address, NOT_CONNECTED))

    def _connect_failed(self, error: Exception) -> None:
        """An attempt to connect failed; the client tries again."""
        match error:
            case NoConsole():
                code, sentence = TroubleCode.TOO_OLD, _TOO_OLD
            case aiohttp.ClientResponseError(status=401):
                code, sentence = TroubleCode.WRONG_LOGIN, _ASKS_FOR_LOGIN
            case OutputNotReady():
                code, sentence = TroubleCode.UNKNOWN_HOST, ADDRESS_NOT_FOUND
            case aiohttp.ClientConnectorError() | TimeoutError():
                code, sentence = TroubleCode.NO_ANSWER, NO_ANSWER
            case _:
                code, sentence = TroubleCode.NOT_THIS_SERVICE, _NOT_QLC
        self._failed(code, told_of(self.address, sentence))

    async def disconnect(self):
        self._connect_generation += 1
        if await self._close_connection():
            await super().disconnect("Disconnected from QLC+ websocket")
        else:
            await super().disconnect()

    async def _close_connection(self) -> bool:
        """Whether there was one, open or on its way."""
        if self._connect_task is not None:
            self._connect_task.cancel()
            self._connect_task = None
        # Swapped out before the await, so in-flight operations see it gone.
        client, self._client = self._client, None
        if client is None:
            return False
        # Bounded by the websocket close timeout; the session is closed
        # by the time this returns, so delete and update can't leak it.
        await client.disconnect()
        return True

    async def deactivate(self):
        # The base class fires disconnect() and forgets it, but an update
        # destroys this integration straight after deactivating it.
        self._begin_deactivating()
        await self.disconnect()

    @property
    @override
    def address(self) -> str | None:
        return host_for_people(self.config.ip_address)

    @override
    def release(self) -> None:
        for _event_type, _event_filter, remove_listener in self._listeners:
            remove_listener()
        self._listeners = []

    async def on_delete(self):
        await self.disconnect()


class QLCWebsocketClient:
    def __init__(
        self,
        domain: str,
        find_domain: Callable[[], Awaitable[str]],
        connect_failed: Callable[[Exception], None],
    ) -> None:
        """domain is the address and port to try first. Each later attempt asks
        find_domain, as a computer can come back with another address.
        connect_failed hears of each attempt that failed."""
        super().__init__()
        self.websocket = None
        self._find_domain = find_domain
        self._connect_failed = connect_failed
        self.domain = domain
        self._domain_was_tried = False
        self.session = aiohttp.ClientSession()

    def is_connected(self) -> bool:
        return self.websocket is not None and not self.websocket.closed

    async def connect(self):
        """Connect to the WebSocket, once what answers is a QLC+ that LedFx can
        work with."""
        while True:
            try:
                if self._domain_was_tried:
                    self.domain = await self._find_domain()
                self._domain_was_tried = True
                await self.read_console()
                async with asyncio.timeout(WEBSOCKET_OPEN_TIMEOUT):
                    self.websocket = await self.session.ws_connect(
                        f"http://{self.domain}/qlcplusWS", heartbeat=HEARTBEAT
                    )
                return True
            except (
                OutputNotReady,
                NoConsole,
                aiohttp.ClientError,
                TimeoutError,
            ) as e:
                self._connect_failed(e)
                # The text of a failed look-up names the address as it was entered.
                why = e.__cause__ if isinstance(e, OutputNotReady) else e
                _LOGGER.info(
                    "Connection to %s failed (%r). Retrying in %ss...",
                    self.domain,
                    why,
                    RETRY_AFTER,
                )
                await asyncio.sleep(RETRY_AFTER)
            except asyncio.CancelledError:
                return False

    async def wait_until_closed(self) -> None:
        """Return once the connection is closed or lost. Until then QLC+ sends
        each change of a widget, which LedFx has no use for."""
        websocket = self.websocket
        if websocket is None:
            return
        async for _ in websocket:
            pass
        self.websocket = None

    async def disconnect(self):
        try:
            if self.websocket is not None:
                # close() can wait on the transport indefinitely; the session
                # must be closed either way.
                async with asyncio.timeout(WEBSOCKET_CLOSE_TIMEOUT):
                    await self.websocket.close()
        except TimeoutError:
            _LOGGER.warning("Timed out closing the QLC+ websocket at %s", self.domain)
        finally:
            await self.session.close()

    async def read_console(self) -> list[JsonValue]:
        """The pages of QLC+'s virtual console, with every widget on them.

        Raises NoConsole when what answers has none."""
        async with self.session.get(
            f"http://{self.domain}/vc.json",
            timeout=aiohttp.ClientTimeout(total=CONSOLE_TIMEOUT),
        ) as response:
            if response.status == 404:
                raise NoConsole
            response.raise_for_status()
            try:
                console = await response.json(content_type=None)
            except ValueError:
                raise NoConsole from None
        match console:
            case {"pages": list() as pages}:
                return pages
            case _:
                raise NoConsole

    async def send(self, message):
        """Send a message to the WebSocket."""
        if self.websocket is None:
            _LOGGER.warning("%s not sent: QLC+ is not connected", message)
            return

        try:
            await self.websocket.send_str(message)
        except ConnectionError:  # lost, and wait_until_closed is yet to see it
            _LOGGER.warning("%s not sent: the connection to QLC+ was lost", message)
            return
        # Every call to the logger is a performance hit
        _LOGGER.debug("Sent message %s to %s", message, self.domain)
