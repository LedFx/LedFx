from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from enum import StrEnum
from typing import TYPE_CHECKING, Literal, TypedDict

import numpy as np
from typing_extensions import override

from ledfx.loop_thread import call_on_loop

if TYPE_CHECKING:
    from ledfx.api.client_messages import BroadcastType, ClientType
    from ledfx.configuration.fields import DeviceId, VirtualId
    from ledfx.integrations.osc_control import OscLive

_LOGGER = logging.getLogger(__name__)
_EVENT_AUTOMATED: ContextVar[bool] = ContextVar("ledfx_event_automated", default=False)


def is_automated() -> bool:
    """Whether LedFx itself does what happens now (Events.automated), not a
    person."""
    return _EVENT_AUTOMATED.get()


class Event:
    """Base for events"""

    _automated: bool

    BASE_CONFIG_UPDATE = "base_config_update"
    LEDFX_SHUTDOWN = "shutdown"
    DEVICE_CREATED = "device_created"
    DEVICE_UPDATE = "device_update"
    DEVICES_UPDATED = "devices_updated"
    DEVICE_GEOMETRY_CHANGED = "device_geometry_changed"
    VIRTUAL_UPDATE = "virtual_update"
    VIRTUAL_REMOVED = "virtual_removed"
    VISUALISATION_UPDATE = "visualisation_update"
    FRONTEND_VISUALISER_DATA = "frontend_visualiser_data"
    GRAPH_UPDATE = "graph_update"
    EFFECT_SET = "effect_set"
    EFFECT_UPDATED = "effect_updated"
    EFFECT_CLEARED = "effect_cleared"
    EFFECT_CYCLE_COMPLETE = "effect_cycle_complete"
    SCENE_ACTIVATED = "scene_activated"
    SCENE_DELETED = "scene_deleted"
    SCENE_NAMES_CHANGED = "scene_names_changed"
    PRESET_ACTIVATED = "preset_activated"
    VIRTUAL_CONFIG_UPDATE = "virtual_config_update"
    GLOBAL_PAUSE = "global_pause"
    VIRTUAL_PAUSE = "virtual_pause"
    AUDIO_INPUT_DEVICE_CHANGED = "audio_input_device_changed"
    AUDIO_DEVICE_LIST_CHANGED = "audio_device_list_changed"
    VIRTUAL_DIAG = "virtual_diag"
    GENERAL_DIAG = "general_diag"
    CLIENT_CONNECTED = "client_connected"
    CLIENT_DISCONNECTED = "client_disconnected"
    CLIENT_SYNC = "client_sync"
    CLIENTS_UPDATED = "clients_updated"
    CLIENT_BROADCAST = "client_broadcast"
    PLAYLIST_STARTED = "playlist_started"
    PLAYLIST_ADVANCED = "playlist_advanced"
    PLAYLIST_STOPPED = "playlist_stopped"
    PLAYLIST_PAUSED = "playlist_paused"
    PLAYLIST_RESUMED = "playlist_resumed"
    COLORS_UPDATED = "colors_updated"
    SONG_DETECTED = "song_detected"
    NOW_PLAYING_TRACK_CHANGED = "now_playing_track_changed"
    NOW_PLAYING_METADATA_CHANGED = "now_playing_metadata_changed"
    NOW_PLAYING_ARTWORK_CHANGED = "now_playing_artwork_changed"
    NOW_PLAYING_GRADIENT_CHANGED = "now_playing_gradient_changed"
    NOW_PLAYING_CLEARED = "now_playing_cleared"
    AUDIO_SOURCE_ERROR = "audio_source_error"
    SILENCE_SCENE_ENTERED = "silence_scene_entered"
    SILENCE_SCENE_EXITED = "silence_scene_exited"
    RESOURCE_CHANGED = "resource_changed"
    DMX_HEARD = "dmx_heard"
    OSC_HEARD = "osc_heard"

    def __init__(self, type: str):
        """
        Initializes an event with the specified event type.

        Args:
            type: The string identifier representing the event type.
        """
        self.event_type = type
        self._automated = False

    def to_dict(self):
        """
        Returns a dictionary representation of the event's attributes.
        """
        return {
            key: value for key, value in self.__dict__.items() if key != "_automated"
        }


class SongDetectedEvent(Event):
    """Event emitted when media/song info is detected"""

    def __init__(
        self,
        title: str,
        artist: str,
        album: str = "",
        thumbnail: str | None = None,
        position: float | None = None,
        duration: float | None = None,
        playing: bool = False,
        timestamp: float | None = None,
    ):
        """
        Initializes a SongDetectedEvent with media information.

        Args:
            title: The title of the song/track.
            artist: The artist name.
            album: The album name (optional).
            thumbnail: Path or URL to album artwork (optional).
            position: Current playback position in seconds (optional).
            duration: Total duration in seconds (optional).
            playing: Whether the media is currently playing.
            timestamp: Unix timestamp of when the info was captured.
        """
        super().__init__(Event.SONG_DETECTED)
        self.title = title
        self.artist = artist
        self.album = album
        self.thumbnail = thumbnail
        self.position = position
        self.duration = duration
        self.playing = playing
        self.timestamp = timestamp


class GeneralDiagEvent(Event):
    """Event emitted with arbitrary test diagnostics"""

    def __init__(self, debug: str, scroll: bool = False):
        """
        Initializes a GeneralDiagEvent with diagnostic text and an optional scroll flag.

        Args:
            debug: The diagnostic message to emit.
            scroll: If True, indicates the message should be scrolled.
        """
        super().__init__(Event.GENERAL_DIAG)
        self.debug = debug
        self.scroll = scroll


class PhysicalLight(TypedDict):
    """What a WLED light says of itself: None for what it did not say."""

    fps: int | None
    ver: str | None
    n: int | None
    name: str | None
    rssi: int | None
    qual: int | None


class VirtualDiagEvent(Event):
    """Event emitted when a virtual's diagnostics are updated"""

    def __init__(
        self,
        virtual_id: str,
        fps: int,
        r_avg: float,
        r_min: float,
        r_max: float,
        cycle: float,
        sleep: float,
        phy: PhysicalLight,
    ):
        """
        Initializes a VirtualDiagEvent with diagnostic metrics for a virtual entity.

        Args:
            virtual_id: Identifier of the virtual entity.
            fps: Frames per second.
            r_avg: Average response time.
            r_min: Minimum response time.
            r_max: Maximum response time.
            cycle: Cycle time.
            sleep: Sleep time.
            phy: Phy dict containing physical device information.
        """
        super().__init__(Event.VIRTUAL_DIAG)
        self.virtual_id = virtual_id
        self.fps = fps
        self.r_avg = r_avg
        self.r_min = r_min
        self.r_max = r_max
        self.cycle = cycle
        self.sleep = sleep
        self.phy = phy


class ClientConnectedEvent(Event):
    """Event emitted when a client connects"""

    def __init__(self, client_id: str, client_ip: str):
        super().__init__(Event.CLIENT_CONNECTED)
        self.client_id = client_id
        self.client_ip = client_ip


class ClientDisconnectedEvent(Event):
    """Event emitted when a client disconnects"""

    def __init__(self, client_id: str, client_ip: str):
        super().__init__(Event.CLIENT_DISCONNECTED)
        self.client_id = client_id
        self.client_ip = client_ip


class ClientSyncEvent(Event):
    """Event emitted when a client advises sync with the server"""

    def __init__(self, client_id: str):
        super().__init__(Event.CLIENT_SYNC)
        self.client_id = client_id


class ClientsUpdatedEvent(Event):
    """Event emitted when client list/metadata changes"""

    def __init__(self):
        super().__init__(Event.CLIENTS_UPDATED)


class ClientBroadcastEvent(Event):
    """Event emitted when a client broadcasts a message"""

    def __init__(
        self,
        broadcast_type: BroadcastType,
        broadcast_id: str,
        sender_uuid: str,
        sender_name: str | None,
        sender_type: ClientType,
        target_uuids: list[str],
        payload: dict,
    ):
        super().__init__(Event.CLIENT_BROADCAST)
        self.broadcast_type = broadcast_type
        self.broadcast_id = broadcast_id
        self.sender_uuid = sender_uuid
        self.sender_name = sender_name
        self.sender_type = sender_type
        self.target_uuids = target_uuids
        self.payload = payload


class DeviceUpdateEvent(Event):
    """Event emitted when a device's pixels are updated"""

    def __init__(self, device_id: str, pixels: np.ndarray):
        super().__init__(Event.DEVICE_UPDATE)
        self.device_id = device_id
        # A copy: the device keeps writing its pixel buffer on the render
        # thread after the event is fired.
        self.pixels = pixels.copy()


class DeviceCreatedEvent(Event):
    """Event emitted when a device is created"""

    def __init__(self, device_name):
        self.device_name = device_name
        super().__init__(Event.DEVICE_CREATED)


class DevicesUpdatedEvent(Event):
    """
    Event emitted when a device changes status due to something outside the users control - this is used to update the frontend
    """

    def __init__(self, device_id: str):
        super().__init__(Event.DEVICES_UPDATED)
        self.device_id = device_id


class DeviceGeometryChangedEvent(Event):
    """Event emitted after a device is added or its config changes, and when a
    matrix device measures its rows. The VirtualManager fits the virtuals on the
    device to it.

    It carries no pixel count: the listener reads the device's count when
    it runs, since a later change may have fired after this event, and some
    devices learn their count only once set up (Nanoleaf). rows is the
    measured matrix height, or None when the device does not measure one.
    """

    def __init__(self, device_id: DeviceId, rows: int | None = None) -> None:
        super().__init__(Event.DEVICE_GEOMETRY_CHANGED)
        self.device_id = device_id
        self.rows = rows


class VirtualUpdateEvent(Event):
    """Event emitted when a virtual's pixels are updated"""

    def __init__(self, virtual_id: str, pixels: np.ndarray, rows: int | None = None):
        super().__init__(Event.VIRTUAL_UPDATE)
        self.virtual_id = virtual_id
        self.pixels = pixels
        self.rows = rows


class VirtualRemovedEvent(Event):
    """Event emitted after a virtual is removed and the change is saved"""

    def __init__(self, virtual_id: VirtualId) -> None:
        super().__init__(Event.VIRTUAL_REMOVED)
        self.virtual_id = virtual_id


class GlobalPauseEvent(Event):
    """Event emitted when all virtuals are paused"""

    def __init__(self, paused: bool):
        super().__init__(Event.GLOBAL_PAUSE)
        self.paused = paused


class VirtualPauseEvent(Event):
    """Event emitted when virtual updated paused"""

    def __init__(self, virtual_id: str, paused: bool):
        super().__init__(Event.VIRTUAL_PAUSE)
        self.virtual_id = virtual_id
        self.paused = paused


class AudioDeviceChangeEvent(Event):
    """Event emitted when the audio capture device is changed"""

    def __init__(self, audio_input_device_name: str):
        super().__init__(Event.AUDIO_INPUT_DEVICE_CHANGED)
        self.audio_input_device_name = audio_input_device_name


class AudioDeviceListChangedEvent(Event):
    """Event emitted when the system audio device list changes (devices added/removed)"""

    def __init__(self):
        super().__init__(Event.AUDIO_DEVICE_LIST_CHANGED)


class AudioSourceErrorEvent(Event):
    """Event emitted when the configured audio source cannot be opened.

    Used to notify the frontend when a Sendspin (or other virtual) audio device
    is unavailable so the user can choose to fix it rather than silently falling
    back to a different device.
    """

    def __init__(self, error_type: str, message: str, device_name: str = ""):
        super().__init__(Event.AUDIO_SOURCE_ERROR)
        self.error_type = error_type
        self.message = message
        self.device_name = device_name


class GraphUpdateEvent(Event):
    """Event emitted when an audio graph is updated"""

    def __init__(
        self,
        graph_id: str,
        melbank: np.ndarray,
        frequencies: np.ndarray,
    ):
        super().__init__(Event.GRAPH_UPDATE)
        self.graph_id = graph_id
        self.melbank = melbank.tolist()
        self.frequencies = frequencies.tolist()


class VisualisationUpdateEvent(Event):
    """Event that encompasses DeviceUpdateEvent and VirtualUpdateEvent
    used to send pixel data to frontend at a constant rate"""

    def __init__(
        self,
        is_device: bool,  # true if device, false if virtual
        vis_id: str,  # id of device/virtual
        pixels: str | list[list[int]],  # base64 RGB bytes or per-channel lists
        shape: tuple,
        rgb: bytes,  # the same pixels as raw bytes, for binary frames
    ):
        super().__init__(Event.VISUALISATION_UPDATE)
        self.rgb = rgb
        self.is_device = is_device
        self.vis_id = vis_id
        self.pixels = pixels
        self.shape = shape

    @override
    def to_dict(self) -> dict[str, object]:
        """The JSON message, which has no place for raw bytes."""
        return {key: value for key, value in super().to_dict().items() if key != "rgb"}


class FrontendVisualiserDataEvent(Event):
    """Event fired when frontend sends captured visualiser pixel data to backend
    Used for frontend-driven effects (opposite direction of VisualisationUpdateEvent)
    """

    def __init__(
        self,
        vis_id: str,  # identifier for the visualiser source
        pixels: np.ndarray,  # RGB pixel array
        shape: tuple,  # (rows, cols) shape of the pixel data
        client_id: str,  # UUID of the client that sent the data
    ):
        super().__init__(Event.FRONTEND_VISUALISER_DATA)
        self.vis_id = vis_id
        self.pixels = pixels
        self.shape = shape
        self.client_id = client_id

    @override
    def to_dict(self) -> dict[str, object]:
        """The JSON message, which has no place for raw pixels."""
        return {
            key: value for key, value in super().to_dict().items() if key != "pixels"
        }


class EffectSetEvent(Event):
    """Event emitted when an effect is set"""

    def __init__(
        self,
        effect_name: str,
        effect_id: str,
        virtual_id: str,
        effect_type: str,
        active: bool,
        streaming: bool,
    ):
        super().__init__(Event.EFFECT_SET)
        self.effect_name = effect_name
        self.effect_id = effect_id
        self.virtual_id = virtual_id
        self.effect_type = effect_type
        self.active = active
        self.streaming = streaming


class EffectUpdatedEvent(Event):
    """Event emitted when an effect is updated"""

    def __init__(
        self,
        effect_id: str,
        virtual_id: str,
    ):
        super().__init__(Event.EFFECT_UPDATED)
        self.effect_id = effect_id
        self.virtual_id = virtual_id


class EffectClearedEvent(Event):
    """Event emitted when an effect is cleared"""

    def __init__(self, virtual_id: str):
        super().__init__(Event.EFFECT_CLEARED)
        self.virtual_id = virtual_id


class EffectCycleCompleteEvent(Event):
    """Event emitted when an effect has shown what it shows once through
    (texter2d: its text has scrolled past). The effect only reports it;
    whoever listens decides what it means."""

    def __init__(self, virtual_id: VirtualId, effect_id: str, effect_instance: int):
        super().__init__(Event.EFFECT_CYCLE_COMPLETE)
        self.virtual_id = virtual_id
        self.effect_id = effect_id
        # Effect.instance_number: tells this effect from a later one that
        # reuses its effect_id.
        self.effect_instance = effect_instance


class SceneActivatedEvent(Event):
    """Event emitted when a scene is set"""

    def __init__(self, scene_id):
        super().__init__(Event.SCENE_ACTIVATED)
        self.scene_id = scene_id


class SceneDeletedEvent(Event):
    """Event emitted when a scene is set"""

    def __init__(self, scene_id):
        super().__init__(Event.SCENE_DELETED)
        self.scene_id = scene_id


class SceneNamesChangedEvent(Event):
    """Event emitted when a scene was created, renamed or deleted, so a list
    of the scenes' names is out of date"""

    def __init__(self) -> None:
        super().__init__(Event.SCENE_NAMES_CHANGED)


class SilenceSceneEnteredEvent(Event):
    """Event emitted after a silence-scene override becomes active."""

    def __init__(self) -> None:
        super().__init__(Event.SILENCE_SCENE_ENTERED)


class SilenceSceneExitedEvent(Event):
    """Event emitted after a silence-scene override ends."""

    def __init__(self) -> None:
        super().__init__(Event.SILENCE_SCENE_EXITED)


class PlaylistStartedEvent(Event):
    """Event emitted when a playlist starts

    Includes optional scene_id describing which scene was activated when the
    playlist started.
    """

    def __init__(
        self,
        playlist_id: str,
        index: int,
        scene_id: str | None = None,
        effective_duration_ms: int | None = None,
        remaining_ms: int | None = None,
    ):
        super().__init__(Event.PLAYLIST_STARTED)
        self.playlist_id = playlist_id
        self.index = index
        self.scene_id = scene_id
        # Duration after jitter/clamping applied for the current item
        self.effective_duration_ms = effective_duration_ms
        # Remaining ms when paused/cancelled (if available)
        self.remaining_ms = remaining_ms


class PlaylistAdvancedEvent(Event):
    """Event emitted when the playlist advances to the next item

    Includes the scene_id that was activated for the advanced index.
    """

    def __init__(
        self,
        playlist_id: str,
        index: int,
        scene_id: str | None = None,
        effective_duration_ms: int | None = None,
    ):
        super().__init__(Event.PLAYLIST_ADVANCED)
        self.playlist_id = playlist_id
        self.index = index
        self.scene_id = scene_id
        self.effective_duration_ms = effective_duration_ms


class PlaylistStoppedEvent(Event):
    """Event emitted when a playlist stops

    May include the scene_id that was active when the playlist stopped.
    """

    def __init__(
        self,
        playlist_id: str,
        scene_id: str | None = None,
        effective_duration_ms: int | None = None,
        remaining_ms: int | None = None,
    ):
        super().__init__(Event.PLAYLIST_STOPPED)
        self.playlist_id = playlist_id
        self.scene_id = scene_id
        self.effective_duration_ms = effective_duration_ms
        self.remaining_ms = remaining_ms


class PlaylistPausedEvent(Event):
    """Event emitted when a playlist is paused

    Includes index and the scene_id currently active when paused.
    """

    def __init__(
        self,
        playlist_id: str,
        index: int,
        scene_id: str | None = None,
        effective_duration_ms: int | None = None,
        remaining_ms: int | None = None,
    ):
        super().__init__(Event.PLAYLIST_PAUSED)
        self.playlist_id = playlist_id
        self.index = index
        self.scene_id = scene_id
        self.effective_duration_ms = effective_duration_ms
        self.remaining_ms = remaining_ms


class PlaylistResumedEvent(Event):
    """Event emitted when a playlist is resumed

    Includes index and the scene_id that will be active after resuming.
    """

    def __init__(
        self,
        playlist_id: str,
        index: int,
        scene_id: str | None = None,
        effective_duration_ms: int | None = None,
        remaining_ms: int | None = None,
    ):
        super().__init__(Event.PLAYLIST_RESUMED)
        self.playlist_id = playlist_id
        self.index = index
        self.scene_id = scene_id
        self.effective_duration_ms = effective_duration_ms
        self.remaining_ms = remaining_ms


class VirtualConfigUpdateEvent(Event):
    """Event emitted when a virtual is updated, including effect changes"""

    def __init__(self, virtual_id, config):
        super().__init__(Event.VIRTUAL_CONFIG_UPDATE)
        self.virtual_id = virtual_id
        self.config = config


class BaseConfigUpdateEvent(Event):
    """
    Event emitted when an item in the base configuration is updated.
    """

    def __init__(self, config):
        super().__init__(Event.BASE_CONFIG_UPDATE)
        self.config = config


class ColorsUpdatedEvent(Event):
    """
    Event emitted when user-defined colors or gradients are added, modified, or deleted.
    """

    def __init__(self):
        super().__init__(Event.COLORS_UPDATED)


class NowPlayingTrackChangedEvent(Event):
    """Event emitted when the current track changes."""

    def __init__(
        self,
        source_id: str,
        title: str | None,
        artist: str | None,
        album: str | None,
    ):
        super().__init__(Event.NOW_PLAYING_TRACK_CHANGED)
        self.source_id = source_id
        self.title = title
        self.artist = artist
        self.album = album


class NowPlayingMetadataChangedEvent(Event):
    """Event emitted when metadata is updated (including position-only changes)."""

    def __init__(self, source_id: str, metadata: dict):
        super().__init__(Event.NOW_PLAYING_METADATA_CHANGED)
        self.source_id = source_id
        self.metadata = metadata


class NowPlayingArtworkChangedEvent(Event):
    """Event emitted when artwork reference changes."""

    def __init__(self, source_id: str, artwork: dict):
        super().__init__(Event.NOW_PLAYING_ARTWORK_CHANGED)
        self.source_id = source_id
        self.artwork = artwork


class NowPlayingGradientChangedEvent(Event):
    """Event emitted when the current track gradient is updated."""

    def __init__(self, source_id: str, gradient: str | None, variant: str):
        super().__init__(Event.NOW_PLAYING_GRADIENT_CHANGED)
        self.source_id = source_id
        self.gradient = gradient
        self.variant = variant


class NowPlayingClearedEvent(Event):
    """Event emitted when Now Playing state is cleared."""

    def __init__(self, source_id: str):
        super().__init__(Event.NOW_PLAYING_CLEARED)
        self.source_id = source_id


class Resource(StrEnum):
    """What can change, as API v2 names it."""

    VIRTUAL = "virtual"
    DEVICE = "device"
    HUB = "hub"
    SCENE = "scene"
    PRESET = "preset"
    PLAYLIST = "playlist"
    PLAYLIST_PLAYER = "playlist_player"
    COLOR = "color"
    GRADIENT = "gradient"
    EFFECT = "effect"
    EFFECT_DRAFT = "effect_draft"
    # Only a saved effect's changes. Its id is "effect/<the effect's id>".
    SCHEMA = "schema"
    INTEGRATION = "integration"
    CONFIG = "config"
    AUDIO_DEVICE = "audio_device"
    SYSTEM = "system"
    UPDATE = "update"
    NOW_PLAYING = "now_playing"
    CLIENT = "client"
    ASSET = "asset"
    SENDSPIN_SERVER = "sendspin_server"
    SNAPCAST_SERVER = "snapcast_server"
    PAD_SET = "pad_set"
    SONG_MOMENT = "song_moment"
    CONTROL_MAPPING = "control_mapping"
    MIGRATION_REPORT = "migration_report"
    PROBLEM_RECORDING = "problem_recording"
    JOB = "job"
    FOUND_DEVICE = "found_device"


ResourceChange = Literal["changed", "removed"]


class ResourceChangedEvent(Event):
    """Event emitted after a resource changed, where no other event says so.

    A manager fires it once the change is applied. It carries no values: who
    hears it reads the resource again. id is None for a resource that exists
    once, or when a whole collection may have changed. Creating one is a
    change too. A preset change has the effect type as its id: the presets
    of a type are read together.
    """

    def __init__(
        self, resource: Resource, id: str | None, change: ResourceChange = "changed"
    ) -> None:
        super().__init__(Event.RESOURCE_CHANGED)
        self.resource = resource
        self.id = id
        self.change: ResourceChange = change


class DmxHeardEvent(Event):
    """Event emitted many times a second while someone listens: the DMX that a
    DMX input hears now, by universe. It may be the same as before."""

    def __init__(self, integration_id: str, universes: dict[str, list[int]]) -> None:
        super().__init__(Event.DMX_HEARD)
        self.integration_id = integration_id
        self.universes = universes


class OscHeardEvent(Event):
    """Event emitted ten times a second while someone listens: what OSC control hears
    now. It may be the same as before."""

    def __init__(self, integration_id: str, live: OscLive) -> None:
        super().__init__(Event.OSC_HEARD)
        self.integration_id = integration_id
        self.live = live


class LedFxShutdownEvent(Event):
    """Event emitted when LedFx is shutting down"""

    def __init__(self):
        super().__init__(Event.LEDFX_SHUTDOWN)


class EventListener:
    def __init__(self, callback: Callable, event_filter: dict | None = None):
        self.callback = callback
        self.filter = event_filter if event_filter is not None else {}
        # Cleared on removal, so callbacks already queued on the loop are dropped.
        self.active = True

    def filter_event(self, event):
        if not self.filter:
            return False
        event_dict = event.to_dict()
        for filter_key in self.filter:
            if event_dict.get(filter_key) != self.filter[filter_key]:
                return True

        return False

    def revoke(self) -> None:
        self.active = False


class Events:
    def __init__(self, ledfx):
        self._ledfx = ledfx
        # Guards replacing the per-type tuples; user code never runs under it.
        self._lock = threading.Lock()
        self._listeners: dict[str, tuple[EventListener, ...]] = {}
        # (callback name, exception class) -> (time of last report, failures since).
        self._listener_errors: dict[tuple[str, str], tuple[float, int]] = {}

    def has_listeners(self, event_type: str) -> bool:
        """Whether an event has consumers, before preparing an expensive payload."""
        with self._lock:
            return bool(self._listeners.get(event_type))

    def count_listeners(self, event_type: str) -> int:
        with self._lock:
            return len(self._listeners.get(event_type, ()))

    def may_have_listeners(
        self, event_type: str, metadata: Mapping[str, object]
    ) -> bool:
        """Whether a payload with these fields could pass some listener's filter.

        Only a filter key present in ``metadata`` (or ``event_type``) whose value
        differs excludes a listener, so the answer errs towards True.
        """
        with self._lock:
            listeners = self._listeners.get(event_type, ())
        fields = {"event_type": event_type, **metadata}
        for listener in listeners:
            try:
                if not any(
                    key in fields and fields[key] != value
                    for key, value in listener.filter.items()
                ):
                    return True
            except Exception as error:  # noqa: BLE001 - assume it could match
                self._report_error(event_type, listener, error)
                return True
        return False

    def fire_event(self, event: Event) -> None:
        event._automated = _EVENT_AUTOMATED.get()
        with self._lock:
            listeners = self._listeners.get(event.event_type, ())

        for listener in listeners:
            try:
                filtered = listener.filter_event(event)
            except Exception as error:  # noqa: BLE001 - isolate consumer filters
                self._report_error(event.event_type, listener, error)
                continue
            if not filtered:
                call_on_loop(self._ledfx.loop, self._invoke, listener, event)

    def _invoke(self, listener: EventListener, event: Event) -> None:
        if not listener.active:
            return
        try:
            listener.callback(event)
        except Exception as error:  # noqa: BLE001 - isolate consumer code
            self._report_error(event.event_type, listener, error)

    def _report_error(
        self, event_type: str, listener: EventListener, exc: Exception
    ) -> None:
        """Log at most once per second per listener and exception class."""
        name = getattr(listener.callback, "__qualname__", repr(listener.callback))
        category = (name, type(exc).__name__)
        now = time.monotonic()
        with self._lock:
            last_report, count = self._listener_errors.get(category, (None, 0))
            count += 1
            if last_report is not None and now - last_report < 1.0:
                self._listener_errors[category] = (last_report, count)
                return
            self._listener_errors[category] = (now, 0)
        # ERROR with the traceback, as the loop exception handler logged it, so Sentry sees it.
        _LOGGER.error(
            "Event listener %s failed on %s (%d errors since last report)",
            name,
            event_type,
            count,
            exc_info=exc,
        )

    @contextmanager
    def automated(self):
        """Mark events emitted by a backend-managed operation as automatic."""
        token = _EVENT_AUTOMATED.set(True)
        try:
            yield
        finally:
            _EVENT_AUTOMATED.reset(token)

    def add_listener(
        self,
        callback: Callable,
        event_type: str,
        event_filter: dict | None = None,
    ) -> Callable[[], None]:
        listener = EventListener(callback, event_filter)
        with self._lock:
            self._listeners[event_type] = self._listeners.get(event_type, ()) + (
                listener,
            )

        def remove_listener() -> None:
            self._remove_listener(event_type, listener)

        return remove_listener

    def _remove_listener(self, event_type: str, listener: EventListener) -> None:
        with self._lock:
            listener.revoke()
            remaining = tuple(
                item
                for item in self._listeners.get(event_type, ())
                if item is not listener
            )
            if remaining:
                self._listeners[event_type] = remaining
            else:
                self._listeners.pop(event_type, None)
