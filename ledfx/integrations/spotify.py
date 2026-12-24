import asyncio
import json
import logging
from functools import partial
from typing import Annotated, NamedTuple

import aiohttp
from pydantic import Field, JsonValue
from typing_extensions import override

from ledfx.configuration.fields import HIDDEN, X_REQUIRED, CoercedInt, InForms
from ledfx.configuration.plugin import PluginConfig, TypedConfig
from ledfx.connecting import stay_connected
from ledfx.errors import Conflict, NotFound, ensure_writable
from ledfx.integrations import Integration, Status
from ledfx.loop_thread import log_failure_of
from ledfx.messages import Message
from ledfx.nowplaying.providers.soloist import (
    AuthState,
    DeviceChanged,
    PlaybackState,
    PositionSync,
    SoloistEvent,
    SoloistProvider,
)
from ledfx.trouble import TroubleCode
from ledfx.utils import finite_number

_LOGGER = logging.getLogger(__name__)

# Soloist's WebSocket has no login, so LedFx never looks for it elsewhere.
SOLOIST_HOST = "127.0.0.1"
# Seconds that Soloist has to accept the connection, and that LedFx waits after one
# failed or ended.
OPEN_TIMEOUT = 5
RETRY_AFTER = 5

_EVENTS: dict[str, type[SoloistEvent]] = {
    "auth_state": AuthState,
    "device_changed": DeviceChanged,
    "playback_state": PlaybackState,
    "position_sync": PositionSync,
}


def event_in(message: str) -> SoloistEvent | None:
    """None for one that LedFx has no use for."""
    try:
        content = json.loads(message)
        model = _EVENTS.get(content["type"])
        return None if model is None else model.model_validate(content)
    except (ValueError, KeyError, TypeError) as error:
        _LOGGER.warning("Soloist sent a message that LedFx can't read: %r", error)
        return None


def trigger_id_of(song_id: JsonValue, song_position: JsonValue) -> str:
    """The id of the trigger for a moment of a song: it has one at most."""
    return f"{song_id}-{song_position}"


class SongTrigger(NamedTuple):
    """A moment of a song, and the scene that it activates. v1 checks nothing of
    the song: it stores what JSON it is sent, such as a number for a name."""

    id: str
    scene_id: str
    song_id: JsonValue
    song_name: JsonValue
    song_position: JsonValue

    @property
    def position_ms(self) -> float | None:
        """song_position, or None when v1 stored something that is no number."""
        return finite_number(self.song_position)


class Spotify(Integration):
    """Spotify Integration"""

    beta = False

    NAME = "Spotify"
    DESCRIPTION = (
        "Activate scenes with Spotify Connect [BETA]. Requires Spotify Premium."
    )
    TITLE = "Spotify"
    SUMMARY = (
        "LedFx knows the song that you play on Spotify, through Soloist, Spotify's own "
        "speaker program."
    )

    class Config(PluginConfig):
        name: Annotated[
            str, InForms(help="What you want to call it.", advanced=True)
        ] = Field(
            "Spotify",
            description="Name of this integration instance and associated settings",
            json_schema_extra={X_REQUIRED: True},
        )
        description: Annotated[str, HIDDEN] = Field(
            "Activate scenes with Spotify",
            description="Description of this integration",
            json_schema_extra={X_REQUIRED: True},
        )
        port: Annotated[
            CoercedInt,
            InForms(
                help="Where Soloist listens on LedFx's computer: the number after "
                "--ws. It is 9090 unless you changed it there.",
                advanced=True,
            ),
        ] = Field(9090, description="Port of Soloist's WebSocket", ge=1, le=65535)

    config = TypedConfig(Config)

    def __init__(self, ledfx, config, active, data):
        super().__init__(ledfx, config, active, data)

        self._ledfx = ledfx
        self._config = config
        # {scene_id: {trigger_id: [song_id, song_name, song_position]}},
        # persisted as this integration's entry data.
        self.restore_from_data(data)
        self._soloist = SoloistProvider(ledfx, self._send)
        self._websocket: aiohttp.ClientWebSocketResponse | None = None
        self._following: asyncio.Task[None] | None = None

    def restore_from_data(self, data):
        """A scene whose triggers are damaged is left out."""
        self._data: dict[str, dict[str, object]] = {}
        if isinstance(data, dict):
            for scene_id, triggers in data.items():
                if isinstance(triggers, dict):
                    self._data[scene_id] = triggers

    @property
    def triggers(self):
        """The raw trigger dict, as stored in the integration entry."""
        return self._data

    @property
    @override
    def data(self):
        return self.get_triggers()

    def get_triggers(self):
        """Triggers per existing scene, with the scene name (the UI reads it)."""
        scenes = self._ledfx.config.scenes
        return {
            scene_id: {"name": scenes[scene_id].name, **triggers}
            for scene_id, triggers in self._data.items()
            if scene_id in scenes
        }

    def song_triggers(self) -> list[SongTrigger]:
        """Every trigger. A damaged stored one is left out."""
        return [
            SongTrigger(trigger_id, scene_id, *moment)
            for scene_id, triggers in self._data.items()
            for trigger_id, moment in triggers.items()
            if isinstance(moment, list) and len(moment) == 3
        ]

    def song_trigger(self, trigger_id: str) -> SongTrigger:
        """Raises NotFound when there is no such trigger."""
        for trigger in self.song_triggers():
            if trigger.id == trigger_id:
                return trigger
        raise NotFound("Trigger", trigger_id)

    def song_trigger_at(self, song_id: str, position_ms: float) -> SongTrigger | None:
        """The trigger for a moment of a song. v1 may have stored 1000 as 1000.0,
        which gives it another id."""
        for trigger in self.song_triggers():
            if str(trigger.song_id) == song_id and trigger.position_ms == position_ms:
                return trigger
        return None

    def scene_of_trigger(self, trigger_id: str) -> str | None:
        """The id of the scene that a trigger activates, or None when there
        is no such trigger."""
        for scene_id, triggers in self._data.items():
            if trigger_id in triggers:
                return scene_id
        return None

    def create_trigger(
        self,
        scene_id: str,
        song_id: JsonValue,
        song_name: JsonValue,
        song_position: JsonValue,
    ) -> None:
        """Make a moment of a song activate a scene, and store that. The same
        moment again, for the same scene, gets the new song_name.

        Raises NotFound when there is no such scene, and Conflict when the
        moment activates another one: move_trigger changes that."""
        self._check_scene(scene_id)
        trigger_id = trigger_id_of(song_id, song_position)
        for other_scene, triggers in self._data.items():
            if other_scene != scene_id and trigger_id in triggers:
                names = self._ledfx.scenes.names_by_id()
                raise Conflict(
                    Message(
                        "spotify_trigger_taken",
                        'This moment of the song activates the scene "{scene}" already',
                        scene=names.get(other_scene, other_scene),
                    ),
                    with_ids=f"Trigger {trigger_id} already belongs to scene {other_scene}",
                )
        ensure_writable(self._ledfx)
        self.add_trigger(scene_id, song_id, song_name, song_position)
        self._ledfx.integrations.store_data(self.id)

    def move_trigger(
        self,
        scene_id: str,
        song_id: JsonValue,
        song_name: JsonValue,
        song_position: JsonValue,
    ) -> None:
        """Make a moment of a song that has a trigger activate scene_id
        instead, under this song_name, and store that.

        Raises NotFound when there is no such scene or trigger."""
        self._check_scene(scene_id)
        trigger_id = trigger_id_of(song_id, song_position)
        self._check_trigger(trigger_id)
        ensure_writable(self._ledfx)
        self.delete_trigger(trigger_id)
        self.add_trigger(scene_id, song_id, song_name, song_position)
        self._ledfx.integrations.store_data(self.id)

    def rename_song(self, trigger_id: str, song_name: str) -> None:
        """Store another name for the song of a trigger, which goes on
        activating its scene, also one that is gone.

        Raises NotFound when there is no such trigger."""
        trigger = self.song_trigger(trigger_id)
        ensure_writable(self._ledfx)
        self._data[trigger.scene_id][trigger.id] = [
            trigger.song_id,
            song_name,
            trigger.song_position,
        ]
        self._ledfx.integrations.store_data(self.id)

    def remove_trigger(self, trigger_id: str) -> None:
        """Delete a trigger, and store that.

        Raises NotFound when there is no such trigger."""
        self._check_trigger(trigger_id)
        ensure_writable(self._ledfx)
        self.delete_trigger(trigger_id)
        self._ledfx.integrations.store_data(self.id)

    def _check_scene(self, scene_id: str) -> None:
        if self._ledfx.scenes.get(scene_id) is None:
            raise NotFound("Scene", scene_id)

    def _check_trigger(self, trigger_id: str) -> None:
        if self.scene_of_trigger(trigger_id) is None:
            raise NotFound("Trigger", trigger_id)

    def add_trigger(self, scene_id, song_id, song_name, song_position):
        """Add a trigger to the running integration only"""
        trigger_id = trigger_id_of(song_id, song_position)
        if scene_id not in self._data:
            self._data[scene_id] = {}
        self._data[scene_id][trigger_id] = [song_id, song_name, song_position]

    def delete_trigger(self, trigger_id):
        """Delete a trigger from the running integration only"""
        for scene_id in self._data:
            if trigger_id in self._data[scene_id]:
                del self._data[scene_id][trigger_id]

    @override
    def entries_for_scene(self, scene_id: str) -> list[str]:
        """The ids of the scene's song triggers."""
        return [
            trigger.id
            for trigger in self.song_triggers()
            if trigger.scene_id == scene_id
        ]

    @override
    def forget_scene(self, scene_id: str) -> bool:
        """Drop the song triggers of a deleted scene."""
        if scene_id not in self._data:
            return False
        del self._data[scene_id]
        return True

    @property
    @override
    def status_in_v1(self) -> Status:
        """LedFx's old page follows Spotify by itself, and starts the scenes. It
        only does so while this says connected, with Soloist or without."""
        return Status.CONNECTED if self.active else Status.DISCONNECTED

    @override
    async def connect(self, msg=None):
        await self._stop_following()
        self._following = asyncio.create_task(self._follow_soloist())
        log_failure_of(self._following)

    @override
    async def disconnect(self, msg=None):
        await self._stop_following()
        await super().disconnect()

    async def _stop_following(self) -> None:
        following, self._following = self._following, None
        if following is not None:
            following.cancel()
            await asyncio.wait([following])

    async def _follow_soloist(self) -> None:
        """Connect again each time the connection ends, until cancelled."""
        async with aiohttp.ClientSession() as session:
            await stay_connected(
                partial(self._listen_to_soloist, session),
                self._connection_ended,
                failures=(aiohttp.ClientError, TimeoutError),
                retry_after=RETRY_AFTER,
            )

    def _connection_ended(self, failure: Exception | None) -> None:
        if failure is not None:
            _LOGGER.debug("Soloist does not answer: %r", failure)
        self._show_connected(False)
        self._failed(
            TroubleCode.NO_ANSWER,
            Message(
                "spotify_soloist_not_answering",
                "Soloist, Spotify's speaker program, does not answer on LedFx's "
                "computer at port {port}.",
                port=self.config.port,
            ),
        )

    async def _listen_to_soloist(self, session: aiohttp.ClientSession) -> None:
        """Returns when Soloist ends the connection."""
        async with asyncio.timeout(OPEN_TIMEOUT):
            websocket = await session.ws_connect(
                f"ws://{SOLOIST_HOST}:{self.config.port}",
                timeout=aiohttp.ClientWSTimeout(ws_close=1),
            )
        self._websocket = websocket
        try:
            async with websocket:
                async for message in websocket:
                    if message.type is not aiohttp.WSMsgType.TEXT:
                        continue
                    event = event_in(message.data)
                    if isinstance(event, AuthState):
                        self._show_login(event)
                    if event is not None:
                        self._soloist.hear(event)
        finally:
            self._soloist.clear()

    async def _send(self, command: str) -> None:
        # Without a connection no song is shown, so nobody can ask for one.
        if self._websocket is not None:
            await self._websocket.send_json({"type": "command", "command": command})

    def _show_login(self, state: AuthState) -> None:
        """Soloist logs in when somebody chooses it in the Spotify app."""
        self._show_connected(state.logged_in)
        if not state.logged_in:
            self._failed(
                TroubleCode.WRONG_LOGIN,
                Message(
                    "spotify_soloist_not_chosen",
                    'Soloist runs, but nobody has chosen it yet. Choose "{speaker}" as '
                    "the speaker in your Spotify app.",
                    speaker=state.device_name,
                ),
            )
