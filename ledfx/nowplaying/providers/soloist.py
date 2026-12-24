"""What plays on Soloist, Spotify's speaker program, by what its WebSocket says:
https://developer.spotify.com/personal/documentation/soloist/reference/websocket-api
"""

import time
from collections.abc import Awaitable, Callable
from functools import partial
from typing import TYPE_CHECKING, Literal, Protocol

from pydantic import BaseModel, Field

from ledfx.nowplaying.models import PlayerAction, TrackMetadata
from ledfx.nowplaying.sources import Source, add_source

if TYPE_CHECKING:
    from ledfx.nowplaying.service import NowPlayingService

SOURCE_ID = "spotify"
# Its own covers are for looking at only, not for colours.
add_source(Source(SOURCE_ID, rank=5, covers_are_switched=True))
_TRACK_URI = "spotify:track:"
# It buffers for up to half a second at each skip and seek: no pause.
_PLAYING = ("playing", "buffering")
# Soloist's names, of what it can do and of the command for it.
_COMMANDS: dict[PlayerAction, str] = {
    "play": "play",
    "pause": "pause",
    "next": "skip_next",
    "previous": "skip_prev",
}


class _Identity(BaseModel):
    name: str | None = None


class _Playback(BaseModel):
    duration_ms: float | None = None


class _Related(BaseModel):
    entity: "_Entity"


class _Decorations(BaseModel):
    identity: _Identity | None = None
    playback: _Playback | None = None
    parent: _Related | None = None
    creators: list[_Related] = []


class _Entity(BaseModel):
    """A track, an episode or an advert, or what one belongs to."""

    uri: str = ""
    decorations: _Decorations = Field(default_factory=_Decorations)

    @property
    def name(self) -> str | None:
        identity = self.decorations.identity
        return None if identity is None else identity.name


class _Position(BaseModel):
    position_ms: float
    timestamp_ms: float
    speed: float

    def seconds_now(self) -> float:
        """Soloist runs on LedFx's computer, so its clock is LedFx's."""
        elapsed_ms = max(0, time.time() * 1000 - self.timestamp_ms)
        return (self.position_ms + elapsed_ms * self.speed) / 1000


class AuthState(BaseModel):
    type: Literal["auth_state"]
    logged_in: bool
    is_active: bool
    device_name: str


class DeviceChanged(BaseModel):
    type: Literal["device_changed"]
    is_active: bool


class PlaybackState(BaseModel):
    """Everything there is to know. It comes with each change of the track or of
    the status, so the events that tell of one of them add nothing."""

    type: Literal["playback_state"]
    status: str
    item: _Entity | None = None
    position: _Position | None = None
    is_active: bool
    available_actions: dict[str, object] = {}


class PositionSync(BaseModel):
    """After a seek, for example."""

    type: Literal["position_sync"]
    position: _Position


SoloistEvent = AuthState | DeviceChanged | PlaybackState | PositionSync


class LedFxNowPlaying(Protocol):
    @property
    def now_playing(self) -> "NowPlayingService": ...


class SoloistProvider:
    """Tells the now-playing service what Soloist plays. Loop only."""

    def __init__(
        self, ledfx: LedFxNowPlaying, send: Callable[[str], Awaitable[None]]
    ) -> None:
        """send gives Soloist a command."""
        self._ledfx = ledfx
        self._send = send
        # Soloist also tells what the account plays on another speaker. When it takes
        # over from one, it says that it is the active one after what plays.
        self._playback: PlaybackState | None = None
        self._is_active = False
        self._is_shown = False

    def hear(self, event: SoloistEvent) -> None:
        match event:
            case PlaybackState():
                self._playback = event
                self._is_active = event.is_active
            case PositionSync():
                if self._playback is not None:
                    self._playback = self._playback.model_copy(
                        update={"position": event.position}
                    )
            case AuthState() | DeviceChanged():
                self._is_active = event.is_active
        self._show_what_plays()

    def clear(self) -> None:
        """The connection to Soloist ended."""
        self._playback = None
        self._is_active = False
        self._show_what_plays()

    def _show_what_plays(self) -> None:
        now_playing = self._ledfx.now_playing
        track = None
        if self._is_active and self._playback is not None:
            track = _track_in(self._playback)
            if track is not None:
                track.controls = {
                    action: partial(self._send, command)
                    for action, command in _COMMANDS.items()
                    if command in self._playback.available_actions
                }
        if track is None:
            if self._is_shown:
                self._is_shown = False
                now_playing.clear(SOURCE_ID)
            return
        self._is_shown = True
        now_playing.set_metadata(SOURCE_ID, track)


def _track_in(state: PlaybackState) -> TrackMetadata | None:
    item = state.item
    if item is None or item.name is None:
        return None  # nothing plays: Soloist sends an item without a name
    decorations = item.decorations
    album, playback = decorations.parent, decorations.playback
    duration_ms = None if playback is None else playback.duration_ms
    is_song = item.uri.startswith(_TRACK_URI)
    return TrackMetadata(
        source_id=SOURCE_ID,
        title=item.name,
        artist=decorations.creators[0].entity.name if decorations.creators else None,
        album=None if album is None else album.entity.name,
        track_id=item.uri if is_song else None,
        is_song=is_song,
        position=None if state.position is None else state.position.seconds_now(),
        duration=duration_ms / 1000 if duration_ms else None,
        playing=state.status in _PLAYING,
    )
