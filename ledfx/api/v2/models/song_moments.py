"""v2 models of the moments of songs at which a scene starts: closed and bounded."""

from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.api.v2.models.ids import SceneIdParam
from ledfx.configuration.models import SongMoment as StoredMoment

_CLOSED = ConfigDict(extra="forbid", frozen=True)

_DAY_MS = 86_400_000
SongText = Annotated[str, Field(min_length=1, max_length=1024)]


class SongMomentCreate(BaseModel):
    """POST /song-moments: the song as GET /now-playing shows it in track."""

    model_config = _CLOSED

    scene_id: SceneIdParam = Field(description="The scene to start")
    title: SongText
    artist: SongText
    duration_ms: int = Field(
        gt=0,
        le=_DAY_MS,
        description="How long the song is, which tells it from a live version or an "
        "edit. A radio station has none, so it can't have moments",
    )
    position_ms: int = Field(
        ge=0, le=_DAY_MS, description="How far into the song, in milliseconds"
    )
    song_id: Annotated[str, Field(min_length=1, max_length=256)] | None = Field(
        None, description="Spotify's id of the song, where the player tells it"
    )


class SongMomentUpdate(BaseModel):
    """PATCH /song-moments/{song_moment_id}. The song and the position stay: another
    moment is a new one."""

    model_config = _CLOSED

    scene_id: SceneIdParam = Field(description="The scene to start instead")


class SongMoment(BaseModel):
    """A moment of a song at which a scene starts, once GET /now-playing shows that
    the song gets there."""

    model_config = _CLOSED

    id: str
    scene_id: str
    title: str
    artist: str = Field(description="Can be empty for a moment that v1 made")
    song_id: str | None = Field(
        description="Spotify's id of the song; null when the player told none"
    )
    duration_ms: int | None = Field(
        description="How long the song is; null for a moment that v1 made"
    )
    position_ms: float = Field(description="How far into the song")

    @classmethod
    def of(cls, moment: StoredMoment) -> Self:
        return cls(
            id=moment.id,
            scene_id=moment.scene_id,
            title=moment.title,
            artist=moment.artist,
            song_id=moment.song_id,
            duration_ms=moment.duration_ms,
            position_ms=moment.position_ms,
        )
