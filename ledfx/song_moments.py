"""The moments of songs that people chose, and the scenes that start when the song that
plays now gets there."""

import asyncio
import logging
from typing import TYPE_CHECKING

from ledfx.configuration.migrations.song_moments import song_name_of
from ledfx.configuration.models import SongMoment
from ledfx.errors import SafeMode, ensure_writable
from ledfx.events import Event, Resource, ResourceChangedEvent
from ledfx.loop_thread import assert_loop_thread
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


def is_of(moment: SongMoment, track: TrackMetadata) -> bool:
    """Whether a moment is one of this track: by Spotify's id, or where the player has
    none by title and artist. A moment can have the first artist only, where a player
    may tell them all."""
    if track.song_id is not None:
        return moment.song_id == track.song_id
    if not track.title or not track.artist:
        return False
    name = song_name_of(moment.title, moment.artist).casefold()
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
    """Keeps the moments, and waits for the next one of the song that plays. Only a
    change, such as a new song, a pause or a jump, makes it look again."""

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

    def all(self) -> list[SongMoment]:
        return self._ledfx.config.song_moments

    def put(self, moment: SongMoment) -> None:
        """Store moment in the place of the one with its id, or as a new one."""
        moments = list(self.all())
        places = [place for place, each in enumerate(moments) if each.id == moment.id]
        if places:
            moments[places[0]] = moment
        else:
            moments.append(moment)
        self._store(moments)

    def remove(self, moment_id: str) -> None:
        self._store([moment for moment in self.all() if moment.id != moment_id])

    def forget_scene(self, scene_id: str) -> None:
        """Remove the moments of a deleted scene."""
        self._store([moment for moment in self.all() if moment.scene_id != scene_id])

    def clear(self) -> None:
        self._store([])

    def _store(self, moments: list[SongMoment]) -> None:
        assert_loop_thread(self._ledfx.loop)
        if moments == self.all():
            return
        ensure_writable(self._ledfx)
        self._ledfx.config.song_moments = moments
        self._ledfx.config_store.request_save()

    def _on_change(self, event: Event) -> None:
        if isinstance(event, ResourceChangedEvent) and event.resource not in (
            Resource.NOW_PLAYING,  # a pause, a jump
            Resource.INTEGRATION,  # another moment, through a Spotify integration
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
        # Without a Spotify integration nobody can see or remove the moments yet.
        if all(entry.type != "spotify" for entry in self._ledfx.config.integrations):
            return
        # A moment that a change overtook still starts, but no old one that was
        # stored just now.
        after = max(self._passed_ms, position - _JUMP_MS)
        to_come = [
            moment
            for moment in self.all()
            if moment.position_ms > after
            and is_of(moment, track)
            and self._ledfx.scenes.get(moment.scene_id) is not None
        ]
        if not to_come:
            return
        first = min(to_come, key=lambda moment: moment.position_ms)
        self._timer = self._ledfx.loop.call_later(
            max(0, first.position_ms - position) / 1000,
            self._start,
            first.scene_id,
            first.position_ms,
        )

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
