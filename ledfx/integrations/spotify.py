import asyncio
import json
import logging
from functools import partial
from typing import Annotated, NamedTuple

import aiohttp
from pydantic import Field, JsonValue
from typing_extensions import override

from ledfx.configuration.fields import (
    HIDDEN,
    X_REQUIRED,
    CoercedInt,
    InForms,
    SceneId,
)
from ledfx.configuration.migrations.song_moments import (
    read_trigger,
    song_name_of,
    trigger_id_of,
)
from ledfx.configuration.models import LedFxConfig, SongMoment, replace_model
from ledfx.configuration.plugin import PluginConfig, TypedConfig
from ledfx.connecting import stay_connected
from ledfx.errors import Conflict, NotFound, ensure_writable
from ledfx.ids import IdKind, new_id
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


Triggers = dict[str, dict[str, object]]
"""{scene_id: {trigger_id: [song_id, song_name, song_position]}}, as v1 has them."""


def _trigger_id(moment: SongMoment) -> str:
    return trigger_id_of(moment.song_id, moment.position_ms)


def others_in(data: object) -> Triggers:
    """What a Spotify entry's data keeps beside the moments: the scenes that v1 has
    shown triggers of, with those that are no moment of a song. A scene whose
    triggers are damaged is left out."""
    if not isinstance(data, dict):
        return {}
    return {
        scene_id: dict(triggers)
        for scene_id, triggers in data.items()
        if isinstance(triggers, dict)
    }


def as_triggers(config: LedFxConfig, integration_id: str, others: Triggers) -> Triggers:
    """The moments of songs and the others of an integration, as v1 shows them.

    v1 knows a song by Spotify's id only. In v1 each Spotify integration has triggers
    of its own, so one that somebody adds has none: a moment is shown by those that
    have its scene, and else by the first."""
    entries = [entry for entry in config.integrations if entry.type == "spotify"]
    is_first = not entries or entries[0].id == integration_id
    shown_by_another = {
        scene_id
        for entry in entries
        if entry.id != integration_id
        for scene_id in others_in(entry.data)
    }
    triggers: Triggers = {scene_id: {} for scene_id in others}
    for moment in config.song_moments:
        is_shown = moment.scene_id in others or (
            is_first and moment.scene_id not in shown_by_another
        )
        if is_shown and moment.song_id is not None:
            triggers.setdefault(moment.scene_id, {})[_trigger_id(moment)] = [
                moment.song_id,
                song_name_of(moment.title, moment.artist),
                moment.position_ms,
            ]
    for scene_id, of_scene in others.items():
        triggers[scene_id].update(of_scene)
    return triggers


class Spotify(Integration):
    """Follows Soloist. v1 changes the moments of songs through it: its triggers are
    those of LedFx (ledfx.song_moments)."""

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
        self.restore_from_data(data)
        self._soloist = SoloistProvider(ledfx, self._send)
        self._websocket: aiohttp.ClientWebSocketResponse | None = None
        self._following: asyncio.Task[None] | None = None

    def restore_from_data(self, data):
        # Persisted as this integration's entry data.
        self._data: Triggers = others_in(data)

    @property
    def triggers(self) -> Triggers:
        return as_triggers(self._ledfx.config, self.id, self._data)

    @property
    @override
    def data(self):
        return self.get_triggers()

    def get_triggers(self):
        """Triggers per existing scene, with the scene name (the UI reads it)."""
        scenes = self._ledfx.config.scenes
        return {
            scene_id: {"name": scenes[scene_id].name, **triggers}
            for scene_id, triggers in self.triggers.items()
            if scene_id in scenes
        }

    def song_triggers(self) -> list[SongTrigger]:
        """Every trigger. A damaged stored one is left out."""
        return [
            SongTrigger(trigger_id, scene_id, *moment)
            for scene_id, triggers in self.triggers.items()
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
        for scene_id, triggers in self.triggers.items():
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
        for other_scene, triggers in self.triggers.items():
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
        moments = self._shown_moments(trigger_id)
        self.delete_trigger(trigger_id)
        self.add_trigger(
            scene_id,
            song_id,
            song_name,
            song_position,
            was=moments[0] if moments else None,
        )
        self._ledfx.integrations.store_data(self.id)

    def rename_song(self, trigger_id: str, song_name: str) -> None:
        """Store another name for the song of a trigger, which goes on
        activating its scene, also one that is gone.

        Raises NotFound when there is no such trigger."""
        trigger = self.song_trigger(trigger_id)
        ensure_writable(self._ledfx)
        self.add_trigger(
            trigger.scene_id, trigger.song_id, song_name, trigger.song_position
        )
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

    def _moments(self, trigger_id: str) -> list[SongMoment]:
        """More than one only where an older LedFx stored it for two scenes."""
        return [
            moment
            for moment in self._ledfx.song_moments.all()
            if moment.song_id is not None and _trigger_id(moment) == trigger_id
        ]

    def _shown_moments(self, trigger_id: str) -> list[SongMoment]:
        """Without those that only another Spotify integration shows."""
        shown = self.triggers
        return [
            moment
            for moment in self._moments(trigger_id)
            if trigger_id in shown.get(moment.scene_id, {})
        ]

    def add_trigger(
        self,
        scene_id: str,
        song_id: JsonValue,
        song_name: JsonValue,
        song_position: JsonValue,
        was: SongMoment | None = None,
    ) -> None:
        """Without a check, and without storing this integration's data. was is the
        moment that this one takes the place of."""
        trigger_id = trigger_id_of(song_id, song_position)
        trigger: list[JsonValue] = [song_id, song_name, song_position]
        for moment in self._moments(trigger_id):
            if moment.scene_id == scene_id:
                was = moment
        self._data.setdefault(scene_id, {}).pop(trigger_id, None)
        song = read_trigger(trigger)
        moments = self._ledfx.song_moments
        if song is None:
            if was is not None:
                moments.remove(was.id)
            self._data[scene_id][trigger_id] = trigger
        elif was is not None:
            moments.put(
                replace_model(was, scene_id=SceneId(scene_id), **song._asdict())
            )
        else:
            moment_id = new_id(IdKind.SONG_MOMENT, {each.id for each in moments.all()})
            moments.put(
                SongMoment(id=moment_id, scene_id=SceneId(scene_id), **song._asdict())
            )

    def delete_trigger(self, trigger_id: str) -> None:
        """Without a check, and without storing this integration's data."""
        for moment in self._shown_moments(trigger_id):
            self._ledfx.song_moments.remove(moment.id)
        for triggers in self._data.values():
            triggers.pop(trigger_id, None)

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
        """Drop the song triggers of a deleted scene. LedFx drops its moments, too
        (SceneManager.destroy), but clients read them here."""
        if scene_id not in self.triggers:
            return False
        self._data.pop(scene_id, None)
        self._ledfx.song_moments.forget_scene(scene_id)
        return True

    @override
    def on_removed(self) -> None:
        """Without a Spotify integration nobody could see or remove the moments."""
        if all(entry.type != self.type for entry in self._ledfx.config.integrations):
            self._ledfx.song_moments.clear()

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
