import asyncio

# import numpy as np
# import importlib
# import pkgutil
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, ClassVar, NamedTuple

import aiohttp
from pydantic import Field, JsonValue
from typing_extensions import override

from ledfx.configuration.fields import X_REQUIRED, CoercedInt
from ledfx.configuration.plugin import PluginConfig, TypedConfig
from ledfx.devices.addresses import address_text, look_up
from ledfx.devices.output_supervisor import OutputNotReady

# from ledfx.events import Event
from ledfx.integrations import Integration, StoredData
from ledfx.loop_thread import start_on_loop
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


class StoredEvent(NamedTuple):
    """An event as an integration's data holds it."""

    event_type: str
    event_filter: dict[str, object] | None
    active: object
    payload: dict[str, object]


def stored_event(entry: object) -> StoredEvent | None:
    """The event that an entry of the stored data holds, or None for a
    damaged entry."""
    match entry:
        case [
            str() as event_type,
            dict() | None as event_filter,
            active,
            dict() as payload,
        ]:
            return StoredEvent(event_type, event_filter, active, payload)
        case _:
            return None


class QLC(Integration):
    """QLC+ Integration"""

    beta = False

    _widget_types: ClassVar[list[str]] = ["Button", "Slider", "Audio Triggers"]
    # getWidgetType answers in the QLC+ UI language; these are the VCWidget
    # translations shipped in QLC+ 4's qlcplus_*.qm files.
    _widget_type_names: ClassVar[dict[str, str]] = {
        "Botó": "Button",
        "Botón": "Button",
        "Bouton": "Button",
        "Knop": "Button",
        "Knopf": "Button",
        "Przycisk": "Button",
        "Pulsante": "Button",
        "Кнопка": "Button",
        "ボタン": "Button",
        "Fader": "Slider",
        "Schieberegler": "Slider",
        "Suwak": "Slider",
        "Слайдер": "Slider",
        "フェダー": "Slider",
        "Audio-Trigger": "Audio Triggers",
        "Disparadors d'audio": "Audio Triggers",
        "Disparos de Audio": "Audio Triggers",
        "Déclencheur audio": "Audio Triggers",
        "Trigger audio": "Audio Triggers",
        "Wzywalacze audio": "Audio Triggers",
        "Аудио Триггеры": "Audio Triggers",
        "Аудіо Тригери": "Audio Triggers",
        "オーディオトリガー": "Audio Triggers",
    }
    # VCWidget::WidgetType values, as /vc.json reports them in "typeId"
    _widget_type_ids: ClassVar[dict[int, str]] = {
        1: "Button",
        2: "Slider",
        9: "Audio Triggers",
    }
    NAME = "QLC+"
    DESCRIPTION = "Web Api Integration for Q Light Controller Plus"

    class Config(PluginConfig):
        name: str = Field(
            "QLC+",
            description="Name of this integration instance and associated settings",
            json_schema_extra={X_REQUIRED: True},
        )
        description: str = Field(
            "Web Api Integration for Q Light Controller Plus",
            description="Description of this integration",
            json_schema_extra={X_REQUIRED: True},
        )
        ip_address: str = Field(
            "127.0.0.1",
            description="QLC+ ip address",
            json_schema_extra={X_REQUIRED: True},
        )
        port: CoercedInt = Field(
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
        self._data = []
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
                event.event_type, event.event_filter, event.active, event.payload
            )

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
                updated_data.append(
                    [event.event_type, event_filter, event.active, event.payload]
                )
        return updated_data

    def filter_of_event(
        self, event_type: str, event_filter: dict[str, object]
    ) -> dict[str, object]:
        """The filter of the event a request means: event_filter itself when
        an event has it, else the one with the scene's id."""
        if self.event_exists(event_type, event_filter):
            return event_filter
        return with_scene_id(event_filter, self._ledfx.scenes)

    def get_events(self):
        """Get all events in data:
        [(event_type, event_filter, active, qlc_payload), ...]
        event_type : type of event, str
        event_filter : filter for event, dict eg. {"effect_name": "Scroll"}
        active : whether there is an active listener for this event
        qlc_payload : the payload that is sent when this event is triggered
        """
        return self._data

    def event_exists(self, event_type, event_filter):
        """
        Check if an event with the specified event_type and event_filter exists.

        Parameters:
        event_type (str): The type of the event.
        event_filter (str): The filter for the event.

        Returns:
        bool: True if an event with the specified event_type and event_filter exists, False otherwise.
        """
        for entry in self._data:
            _event_type, _event_filter, _active, _qlc_payload = entry
            if (_event_type == event_type) and (_event_filter == event_filter):
                return True
        return False

    def create_event(self, event_type, event_filter, active, qlc_payload):
        """Create or update event listener that sends a qlc payload on a specific event"""
        # If it exists, remove the existing listener and update data
        for idx, entry in enumerate(self._data):
            _event_type, _event_filter, _active, _qlc_payload = entry
            if (_event_type == event_type) and (_event_filter == event_filter):
                self._data[idx] = [
                    event_type,
                    event_filter,
                    active,
                    qlc_payload,
                ]
                # if it was active, remove existing listener
                if _active:
                    self._remove_listener(_event_type, event_filter)
                break
        # If it doesn't already exist, add it as a new entry to data
        else:
            self.data.append([event_type, event_filter, active, qlc_payload])
        # Finally, subscribe to the ledfx event if the listener is now active
        if active:
            self._add_listener(event_type, event_filter, qlc_payload)
        _LOGGER.info(
            "QLC+ payload linked to event '%s' with filter %s",
            event_type,
            event_filter,
        )

    def delete_event(self, event_type, event_filter):
        """Completely delete event listener and saved payload from data"""
        # remove listener if it exists
        self._remove_listener(event_type, event_filter)
        # remove event and payload from data
        for idx, entry in enumerate(self._data):
            _event_type, _event_filter, _active, _qlc_payload = entry
            if (_event_type == event_type) and (_event_filter == event_filter):
                del self._data[idx]
        _LOGGER.info(
            "QLC+ payload deleted for event '%s' with filter %s",
            event_type,
            event_filter,
        )

    @override
    def forget_scene(self, scene_id: str) -> bool:
        """Delete the events that wait for a deleted scene. One with no
        filter (stored as null) waits for every scene, and stays."""
        events_of_scene = [
            (event_type, event_filter)
            for event_type, event_filter, _active, _payload in self._data
            if isinstance(event_filter, dict)
            and event_filter.get("scene_id") == scene_id
        ]
        for event_type, event_filter in events_of_scene:
            self.delete_event(event_type, event_filter)
        return bool(events_of_scene)

    def toggle_event(self, event_type, event_filter):
        """Toggle a payload linked to event on or off"""
        # Update "active" flag in data
        for idx, entry in enumerate(self._data):
            _event_type, _event_filter, _active, _qlc_payload = entry
            if (_event_type == event_type) and (_event_filter == event_filter):
                # toggle active flag in data
                self._data[idx] = [
                    event_type,
                    event_filter,
                    not _active,
                    _qlc_payload,
                ]
                # Enable/disable listener
                if _active:
                    self._remove_listener(_event_type, event_filter)
                else:
                    # no listener exists, so create it
                    self._add_listener(event_type, event_filter, _qlc_payload)
                # log action
                _LOGGER.info(
                    "QLC+ payload %s for event '%s' with filter %s",
                    "disabled" if _active else "enabled",
                    event_type,
                    event_filter,
                )
                return True  # success
        return False  # failed to find event_type with this event_filter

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

    async def get_widgets(self) -> list[tuple[str, str, str]]:
        """Returns a list of widgets as tuples: [(ID, Type, Name),...]"""
        client = self._client
        if client is None:
            return []
        # QLC+ 5 serves /vc.json with language-neutral type ids; the websocket
        # API only gives type names translated to the QLC+ UI language.
        vc = await client.get_vc_json()
        if self._client is not client:  # disconnected meanwhile
            return []
        widgets = self._widgets_from_vc_json(vc)
        if widgets is not None:
            return widgets
        return await self._query_widgets(client)

    def _widgets_from_vc_json(self, vc: JsonValue) -> list[tuple[str, str, str]] | None:
        """Widgets from a /vc.json tree, or None if it is not one"""
        pages = vc.get("pages") if isinstance(vc, dict) else None
        if not isinstance(pages, list):
            return None
        widgets: list[tuple[str, str, str]] = []
        pending: list[JsonValue] = list(pages)
        while pending:
            widget = pending.pop(0)
            children = widget.get("children", []) if isinstance(widget, dict) else None
            if not isinstance(widget, dict) or not isinstance(children, list):
                _LOGGER.warning("QLC+ %s: unexpected /vc.json layout", self.name)
                return None
            pending.extend(children)
            type_id = widget.get("typeId")
            widget_id = widget.get("id")
            if isinstance(type_id, int) and type_id in self._widget_type_ids:
                if widget_id is None:
                    _LOGGER.warning("QLC+ %s: unexpected /vc.json layout", self.name)
                    return None
                widgets.append(
                    (
                        str(widget_id),
                        self._widget_type_ids[type_id],
                        str(widget.get("caption", "")),
                    )
                )
        return widgets

    async def _query_widgets(
        self, client: "QLCWebsocketClient"
    ) -> list[tuple[str, str, str]]:
        """Widgets via the websocket API (QLC+ 4)"""
        # First get list of widgets (ID, Name)
        widgets: list[tuple[str, str, str]] = []
        # query() already strips the "QLC+API|" prefix from responses.
        response = await client.query("QLC+API|getWidgetsList")
        widgets_list = response.removeprefix("getWidgetsList|").split("|")
        # Then get the type for each widget (in individual requests bc QLC api be like that)
        for widget_id, widget_name in zip(widgets_list[::2], widgets_list[1::2]):
            if self._client is not client:  # disconnected meanwhile
                widgets.clear()
                break
            response = await client.query(f"QLC+API|getWidgetType|{widget_id}")
            # QLC+ echoes the id: "getWidgetType|<id>|<type>"
            widget_type = response.removeprefix("getWidgetType|").removeprefix(
                f"{widget_id}|"
            )
            widget_type = self._widget_type_names.get(widget_type, widget_type)
            if widget_type in self._widget_types:
                widgets.append((widget_id, widget_type, widget_name))
        if self._client is not client:  # disconnected during the last query
            return []
        return widgets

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
            await client.send(f"{widget_number}|{value}")

    async def connect(self):
        self._connect_generation += 1
        generation = self._connect_generation
        try:
            resolved_ip = await look_up(
                self.config.ip_address, self._ledfx.thread_executor
            )
        except OutputNotReady as e:
            # A host that does not resolve is a config error: report it and
            # stop, rather than staying on "connecting".
            # A newer attempt may have connected meanwhile; leave its status.
            if generation == self._connect_generation:
                _LOGGER.warning("QLC+ %s: %s", self.name, e)
                self._give_up(e.told or f"No answer from {self._shown_address()}")
            return
        if generation != self._connect_generation:
            return
        domain = f"{address_text(resolved_ip)}:{self.config.port}"
        url = f"http://{domain}/qlcplusWS"
        if self._client is None:
            self._client = QLCWebsocketClient(url, domain, self._connect_failed)
        self._cancel_connect()
        self._connect_task = asyncio.create_task(self._client.connect())
        if await self._connect_task and generation == self._connect_generation:
            await super().connect(f"Connected to QLC+ websocket at {domain}")

    def _connect_failed(self, error: aiohttp.ClientError) -> None:
        """An attempt to connect failed; the client tries again."""
        if isinstance(
            error, (aiohttp.ClientConnectorError, aiohttp.ServerTimeoutError)
        ):
            self._failed(f"No answer from {self._shown_address()}")
        else:
            self._failed(f"{self._shown_address()} did not answer as QLC+ does")

    async def disconnect(self):
        self._connect_generation += 1
        self._cancel_connect()
        # Swapped out before the await, so in-flight operations see it gone.
        client, self._client = self._client, None
        if client is not None:
            # Bounded by the websocket close timeout; the session is closed
            # by the time this returns, so delete and update can't leak it.
            await client.disconnect()
            await super().disconnect("Disconnected from QLC+ websocket")
        else:
            await super().disconnect()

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

    def _cancel_connect(self):
        if self._connect_task is not None:
            self._connect_task.cancel()
            self._connect_task = None


class QLCWebsocketClient:
    def __init__(
        self,
        url: str,
        domain: str,
        connect_failed: Callable[[aiohttp.ClientError], None],
    ) -> None:
        """connect_failed hears of each attempt to connect that failed."""
        super().__init__()
        self.websocket = None
        self._connect_failed = connect_failed
        self.url = url
        self.domain = domain
        self.session = aiohttp.ClientSession()

    async def connect(self):
        """Connect to the WebSocket."""
        while True:
            try:
                self.websocket = await self.session.ws_connect(self.url)
                # self.websocket = await self.ws_connect(self.url)
                return True
            except aiohttp.ClientError as e:
                self._connect_failed(e)
                _LOGGER.info(
                    "Connection to %s failed (%s). Retrying in %ss...",
                    self.domain,
                    e,
                    RETRY_AFTER,
                )
                await asyncio.sleep(RETRY_AFTER)
            except asyncio.CancelledError:
                return False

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

    async def begin(self, callback):
        """Connect and indefinitely read from websocket, returning messages to callback func"""
        await self.connect()
        await self.read(callback)

    async def query(self, message):
        """Send a message, and return the response"""
        await self.send(message)
        result = await self.receive()
        if result is None:
            return ""
        return result.removeprefix("QLC+API|")

    async def get_vc_json(self) -> JsonValue:
        """The Virtual Console as served by QLC+ 5, or None (QLC+ 4 has none)"""
        try:
            async with self.session.get(
                f"http://{self.domain}/vc.json",
                timeout=aiohttp.ClientTimeout(total=3),
            ) as response:
                if response.status != 200:
                    return None
                return await response.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, RuntimeError, ValueError) as e:
            _LOGGER.debug("No /vc.json from %s: %s", self.domain, e)
            return None

    async def send(self, message):
        """Send a message to the WebSocket."""
        if self.websocket is None:
            _LOGGER.error("Websocket not yet established")
            return

        await self.websocket.send_str(message)
        # Every call to the logger is a performance hit
        _LOGGER.debug("Sent message %s to %s", message, self.domain)

    async def receive(self):
        """Receive one message from the WebSocket."""
        if self.websocket is None:
            _LOGGER.error("Websocket not yet established")
            return

        return (await self.websocket.receive()).data

    async def read(self, callback: Callable[[aiohttp.WSMessage], None]) -> None:
        """Read messages from the WebSocket."""
        websocket = self.websocket
        if websocket is None:
            _LOGGER.error("Websocket not yet established")
            return

        while True:
            message = await websocket.receive()
            if message.type == aiohttp.WSMsgType.TEXT:
                callback(message)
            elif message.type in (
                aiohttp.WSMsgType.CLOSE,
                aiohttp.WSMsgType.CLOSING,
                aiohttp.WSMsgType.CLOSED,
                aiohttp.WSMsgType.ERROR,
            ):
                break
