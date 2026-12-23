# from ledfx.events import Event
# import importlib
# import pkgutil
import logging
from typing import Annotated, NamedTuple

# import aiohttp
# import asyncio
from pydantic import Field, JsonValue
from typing_extensions import override

from ledfx.configuration.fields import HIDDEN, X_REQUIRED, InForms
from ledfx.configuration.plugin import PluginConfig, TypedConfig
from ledfx.errors import Conflict, NotFound, ensure_writable
from ledfx.integrations import Integration
from ledfx.messages import Message
from ledfx.utils import finite_number

# import numpy as np


# import time
# import os
# import re

_LOGGER = logging.getLogger(__name__)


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
    # LedFx keeps which song starts which scene, and a client does the rest.
    SUMMARY = (
        "Songs that you play on Spotify start your scenes, but only while an app "
        "follows the player and starts them: LedFx can't do that itself."
    )
    WORKS_BY_ITSELF = False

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

    config = TypedConfig(Config)

    def __init__(self, ledfx, config, active, data):
        super().__init__(ledfx, config, active, data)

        self._ledfx = ledfx
        self._config = config
        # {scene_id: {trigger_id: [song_id, song_name, song_position]}},
        # persisted as this integration's entry data.
        self.restore_from_data(data)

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

    async def connect(self, msg=None):
        await super().connect()

    async def disconnect(self, msg=None):
        await super().disconnect()
