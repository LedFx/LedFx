"""v2 models of the playlist player: the playlist that plays now."""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.api.v2.models.playlists import (
    PlaylistMode,
    PlaylistTiming,
    PlaylistTimingPut,
)
from ledfx.api.v2.models.virtuals import SwitchedOff
from ledfx.playlists import PlayerState

_CLOSED = ConfigDict(extra="forbid", frozen=True)


class PlaylistStart(BaseModel):
    """POST /playlists/{playlist_id}/start."""

    model_config = _CLOSED

    mode: PlaylistMode | None = Field(None, description="Null: the playlist's own")
    timing: PlaylistTimingPut | None = Field(
        None,
        description="Null: the playlist's own. A timing takes the place of all of "
        "it: what it leaves out is not the playlist's value (see PlaylistJitterPut)",
    )


class PlaylistPlayerUpdate(BaseModel):
    """PATCH /playlist-player (as Partial[PlaylistPlayerUpdate])."""

    model_config = _CLOSED

    paused: bool


class PlaylistPlayer(BaseModel):
    """What plays now. When nothing does, playlist_id and the rest are null,
    scene_ids is empty and paused is false."""

    model_config = _CLOSED

    playlist_id: str | None
    paused: bool
    mode: PlaylistMode | None = Field(
        description="The mode it plays in: of its start, or else its own"
    )
    timing: PlaylistTiming | None = Field(
        description="The timing it plays with: of its start, or else its own"
    )
    scene_ids: list[str] = Field(description="In the order of this round")
    position: int | None = Field(description="Where in scene_ids it is, counted from 0")
    scene_id: str | None = Field(description="The scene that plays")
    duration_ms: int | None = Field(description="How long that scene plays")
    remaining_ms: int | None = Field(
        description="What is left of duration_ms. It stands still while paused"
    )
    switched_off: list[SwitchedOff] = Field(
        description="The lights that LedFx switched off for that scene, when it began"
    )

    @classmethod
    def of(cls, player: PlayerState | None) -> Self:
        if player is None:
            return cls(
                playlist_id=None,
                paused=False,
                mode=None,
                timing=None,
                scene_ids=[],
                position=None,
                scene_id=None,
                duration_ms=None,
                remaining_ms=None,
                switched_off=[],
            )
        return cls.model_construct(
            playlist_id=player.playlist_id,
            paused=player.paused,
            mode=player.mode,
            timing=PlaylistTiming.of(player.timing),
            scene_ids=player.scene_ids,
            position=player.position,
            scene_id=player.scene_id,
            duration_ms=player.duration_ms,
            remaining_ms=player.remaining_ms,
            switched_off=SwitchedOff.each(player.switched_off),
        )
