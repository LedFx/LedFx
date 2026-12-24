"""The moments of songs that people chose, and the scenes that start when the song that
plays now gets there."""

import asyncio
import logging
from typing import TYPE_CHECKING

from ledfx.configuration.fields import SceneId
from ledfx.configuration.models import SongMoment, replace_model
from ledfx.errors import InUse, NotFound, SafeMode, UnknownId, ensure_writable
from ledfx.events import Event, Resource, ResourceChange, ResourceChangedEvent
from ledfx.ids import IdKind, new_id
from ledfx.loop_thread import assert_loop_thread
from ledfx.messages import Message
from ledfx.nowplaying.models import TrackMetadata
from ledfx.nowplaying.same_song import Song, is_same_song

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# A player tells of a new song a little after it began. So early in a song, the
# moments before this still count.
_SONG_BEGINS_MS = 2000

# The position goes back by up to a second as a player buffers or pauses. Only a
# bigger step is somebody's jump.
_JUMP_MS = 2000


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

    def get_or_raise(self, moment_id: str) -> SongMoment:
        for moment in self.all():
            if moment.id == moment_id:
                return moment
        raise NotFound("Song moment", moment_id)

    def create(
        self,
        scene_id: str,
        *,
        title: str,
        artist: str,
        song_id: str | None,
        duration_ms: int,
        position_ms: int,
    ) -> SongMoment:
        """Raises UnknownId when there is no such scene, and InUse when this moment
        starts one already."""
        ensure_writable(self._ledfx)
        self._check_scene(scene_id)
        song = Song(title, artist, duration_ms, song_id)
        for moment in self.all():
            if moment.position_ms == position_ms and is_same_song(moment, song):
                scene = self._ledfx.scenes.names_by_id().get(moment.scene_id)
                raise InUse(
                    Message(
                        "song_moment_taken",
                        'This moment of the song starts the scene "{scene}" already',
                        scene=scene or moment.scene_id,
                    ),
                    "song_moment",
                    moment.id,
                )
        created = SongMoment(
            id=new_id(IdKind.SONG_MOMENT, {moment.id for moment in self.all()}),
            scene_id=SceneId(scene_id),
            title=title,
            artist=artist,
            song_id=song_id,
            duration_ms=duration_ms,
            position_ms=position_ms,
        )
        self.put(created)
        return created

    def set_scene(self, moment_id: str, scene_id: str) -> SongMoment:
        """Make a moment start another scene. NotFound or UnknownId for one of them
        that isn't there."""
        ensure_writable(self._ledfx)
        moment = self.get_or_raise(moment_id)
        if scene_id != moment.scene_id:
            self._check_scene(scene_id)
            moment = replace_model(moment, scene_id=SceneId(scene_id))
            self.put(moment)
        return moment

    def delete(self, moment_id: str) -> None:
        """Raises NotFound when there is no such moment."""
        ensure_writable(self._ledfx)
        self.get_or_raise(moment_id)
        self.remove(moment_id)

    def _check_scene(self, scene_id: str) -> None:
        if self._ledfx.scenes.get(scene_id) is None:
            raise UnknownId("scene", scene_id, loc=("body", "scene_id"))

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

    def _store(self, moments: list[SongMoment]) -> None:
        assert_loop_thread(self._ledfx.loop)
        before = {moment.id: moment for moment in self.all()}
        after = {moment.id: moment for moment in moments}
        if after == before:
            return
        ensure_writable(self._ledfx)
        self._ledfx.config.song_moments = moments
        self._ledfx.config_store.request_save()
        for moment_id in before.keys() - after.keys():
            self._tell(moment_id, "removed")
        for moment_id, moment in after.items():
            if moment != before.get(moment_id):
                self._tell(moment_id, "changed")

    def _tell(self, moment_id: str, change: ResourceChange) -> None:
        self._ledfx.events.fire_event(
            ResourceChangedEvent(Resource.SONG_MOMENT, moment_id, change)
        )

    def _on_change(self, event: Event) -> None:
        if isinstance(event, ResourceChangedEvent) and event.resource not in (
            Resource.NOW_PLAYING,  # a pause, a jump
            Resource.SONG_MOMENT,
        ):
            return
        before = self._track
        self._track = track = self._ledfx.now_playing.get_current().metadata
        position = _position_ms(track)
        if position is not None and not _goes_on(before, track):
            self._passed_ms = -1 if position < _SONG_BEGINS_MS else position
        elif (
            position is not None
            and isinstance(event, ResourceChangedEvent)
            and event.resource is Resource.SONG_MOMENT
        ):
            # One that somebody stored just now starts its scene the next time.
            self._passed_ms = max(self._passed_ms, position)
        self._wait_for_next_moment()

    def _wait_for_next_moment(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
        track = self._ledfx.now_playing.get_current().metadata
        position = _position_ms(track)
        if track is None or not track.playing or position is None:
            return
        # A moment that a change overtook still starts.
        after = max(self._passed_ms, position - _JUMP_MS)
        song = Song.of(track)
        to_come = [
            moment
            for moment in self.all()
            if moment.position_ms > after
            and is_same_song(moment, song)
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
