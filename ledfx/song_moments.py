"""Starts scenes at their moment of the song that plays now, by the triggers that
the Spotify integration keeps."""

import asyncio
import logging
from typing import TYPE_CHECKING

from ledfx.errors import SafeMode
from ledfx.events import Event, Resource, ResourceChangedEvent
from ledfx.integrations.spotify import SongTrigger, Spotify
from ledfx.nowplaying.models import TrackMetadata

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# A player tells of a new song a little after it began. So early in a song, the
# moments before this still count.
_SONG_BEGINS_MS = 2000

# The position goes back by up to a second as a player buffers or pauses. Only a
# bigger step is somebody's jump.
_JUMP_MS = 2000


def is_of(trigger: SongTrigger, track: TrackMetadata) -> bool:
    """Whether a trigger is for this track: by Spotify's id, or where the player has
    none by title and artist. A trigger's name is "Title - Artist", with the first
    artist only, where a player may tell them all."""
    if track.song_id is not None:
        return str(trigger.song_id) == track.song_id
    if not track.title or not track.artist:
        return False
    name = str(trigger.song_name).casefold()
    title = f"{track.title} - ".casefold()
    first_artist = name.removeprefix(title)
    return (
        name.startswith(title)
        and first_artist != ""
        and track.artist.casefold().startswith(first_artist)
    )


def _position_ms(track: TrackMetadata | None) -> float | None:
    position = None if track is None else track.position_now()
    return None if position is None else position * 1000


def _goes_on(before: TrackMetadata | None, now: TrackMetadata | None) -> bool:
    """Whether it is the same song, without a jump."""
    expected, position = _position_ms(before), _position_ms(now)
    if before is None or now is None or expected is None or position is None:
        return False
    same_song = (before.title, before.artist) == (now.title, now.artist)
    return same_song and abs(position - expected) < _JUMP_MS


class SongMoments:
    """Waits for the next moment of the song that plays. Only a change, such as a new
    song, a pause or a jump, makes it look again."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        self._timer: asyncio.TimerHandle | None = None
        self._track: TrackMetadata | None = None
        # The last moment that started, or where the song began or was jumped to.
        # Those up to here don't start, also when the position goes back a little.
        self._passed_ms: float = -1
        for event_type in (
            Event.NOW_PLAYING_TRACK_CHANGED,
            Event.NOW_PLAYING_CLEARED,
            Event.RESOURCE_CHANGED,
        ):
            ledfx.events.add_listener(self._on_change, event_type)

    def _on_change(self, event: Event) -> None:
        if isinstance(event, ResourceChangedEvent) and event.resource not in (
            Resource.NOW_PLAYING,  # a pause, a jump
            Resource.INTEGRATION,  # another trigger, or Spotify switched on or off
        ):
            return
        before = self._track
        self._track = track = self._ledfx.now_playing.get_current().metadata
        position = _position_ms(track)
        if position is not None and not _goes_on(before, track):
            self._passed_ms = -1 if position < _SONG_BEGINS_MS else position
        self._wait_for_next_moment()

    def _wait_for_next_moment(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
        track = self._ledfx.now_playing.get_current().metadata
        position = _position_ms(track)
        if track is None or not track.playing or position is None:
            return
        # A moment that a change overtook still starts, but no old one that was
        # stored just now.
        after = max(self._passed_ms, position - _JUMP_MS)
        to_come = [
            (moment, trigger)
            for trigger in self._triggers_of(track)
            if (moment := trigger.position_ms) is not None and moment > after
        ]
        if not to_come:
            return
        moment, trigger = min(to_come, key=lambda each: each[0])
        self._timer = self._ledfx.loop.call_later(
            max(0, moment - position) / 1000, self._start, trigger.scene_id, moment
        )

    def _triggers_of(self, track: TrackMetadata) -> list[SongTrigger]:
        return [
            trigger
            for integration in self._ledfx.integrations.values()
            if isinstance(integration, Spotify) and integration.active
            for trigger in integration.song_triggers()
            if is_of(trigger, track)
            and self._ledfx.scenes.get(trigger.scene_id) is not None
        ]

    def _start(self, scene_id: str, moment: float) -> None:
        """Not as automated: like a scene that somebody starts, it ends the silence
        scene, which would undo it otherwise."""
        position = _position_ms(self._ledfx.now_playing.get_current().metadata)
        if position is not None and position < moment - 1:
            # The player loaded slowly: too small a step for a notice.
            self._wait_for_next_moment()
            return
        try:
            self._ledfx.scenes.activate(scene_id)
        except SafeMode:
            _LOGGER.debug("Scene %s not started at its moment: safe mode", scene_id)
        self._passed_ms = moment
        self._wait_for_next_moment()
