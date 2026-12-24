"""Data models for the Now Playing Service."""

import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from time import monotonic
from typing import Literal

from ledfx.nowplaying.sources import source_of

PlayerAction = Literal["play", "pause", "next", "previous"]


@dataclass
class TrackMetadata:
    """Normalized track metadata from any provider."""

    source_id: str

    title: str | None = None
    artist: str | None = None
    album: str | None = None

    track_id: str | None = None
    # A podcast or an advert is none: no cover is searched for it.
    is_song: bool = True

    artwork_url: str | None = None
    artwork_hash: str | None = None

    # Playback timing, best-effort: filled only when a provider already has the
    # values in hand. Nothing polls for them, so they are a snapshot taken when
    # the metadata event fired and may be absent entirely.
    position: float | None = None
    duration: float | None = None
    playing: bool | None = None

    updated_at: float | None = None

    # What the player takes at the moment, and how to tell it.
    controls: Mapping[PlayerAction, Callable[[], Awaitable[None]]] = field(
        default_factory=dict, repr=False, compare=False
    )

    # When position was right, on a clock that nobody sets: as this was made.
    _position_as_of: float = field(
        default_factory=lambda: monotonic(), init=False, repr=False, compare=False
    )

    def position_now(self) -> float | None:
        """Where the track is by now, in seconds: it goes on while it plays, and
        ends with the track. None when the source tells no position."""
        if self.position is None:
            return None
        position = self.position
        if self.playing:
            position += monotonic() - self._position_as_of
        return position if self.duration is None else min(position, self.duration)

    @property
    def song_id(self) -> str | None:
        """Spotify's id of the song, from a track_id such as spotify:track:… or
        /com/spotify/track/…. None for a track that isn't Spotify's."""
        found = re.search(r"spotify[:/]track[:/](\w+)$", self.track_id or "")
        return found[1] if found else None

    @property
    def url(self) -> str | None:
        """Spotify's page of the song."""
        song_id = self.song_id
        return song_id and f"https://open.spotify.com/track/{song_id}"

    def track_identity(self) -> tuple:
        """Return a tuple representing the track identity for change detection.

        A change in any of these fields indicates a new track.
        """
        return (self.title, self.artist, self.album, self.track_id)

    def to_dict(self) -> dict:
        """Serialize to a plain dict for API responses."""
        return {
            "source_id": self.source_id,
            "title": self.title,
            "artist": self.artist,
            "album": self.album,
            "track_id": self.track_id,
            "artwork_url": self.artwork_url,
            "artwork_hash": self.artwork_hash,
            "position": self.position,
            "duration": self.duration,
            "playing": self.playing,
            "updated_at": self.updated_at,
        }


@dataclass
class ArtworkReference:
    """Reference to cached artwork and its extracted gradients."""

    source_id: str

    url: str | None = None
    # The stored picture: where it is on the disk, and in the assets folder, as
    # "now_playing/now_playing.png". Only v1 shows clients the first.
    cache_key: str | None = None
    asset_path: str | None = None

    content_type: str | None = None
    hash: str | None = None

    width: int | None = None
    height: int | None = None

    gradients: dict | None = None

    def to_dict(self) -> dict:
        """Serialize to a plain dict for API responses."""
        return {
            "source_id": source_of(self.source_id).id,
            "url": self.url,
            "cache_key": self.cache_key,
            "content_type": self.content_type,
            "hash": self.hash,
            "width": self.width,
            "height": self.height,
            "gradients": self.gradients,
        }


@dataclass
class NowPlayingState:
    """Complete current state of the Now Playing Service."""

    active_source_id: str | None = None

    metadata: TrackMetadata | None = None
    artwork: ArtworkReference | None = None

    selected_gradient_variant: str = "led_punchy"
    current_gradient: str | None = None

    updated_at: float | None = None

    @property
    def source(self) -> str | None:
        """What clients call it: the same for all of its players."""
        return source_of(self.active_source_id).id or None

    def to_dict(self) -> dict:
        """Serialize to a plain dict for API responses."""
        return {
            "active_source_id": self.source,
            "metadata": self.metadata.to_dict() if self.metadata else None,
            "artwork": self.artwork.to_dict() if self.artwork else None,
            "selected_gradient_variant": self.selected_gradient_variant,
            "current_gradient": self.current_gradient,
            "updated_at": self.updated_at,
        }
