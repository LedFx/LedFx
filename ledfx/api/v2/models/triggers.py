"""v2 models of a Spotify integration's song triggers: closed and bounded."""

from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.api.v2.models.ids import SceneIdParam
from ledfx.integrations.spotify import SongTrigger

_CLOSED = ConfigDict(extra="forbid", frozen=True)

SongName = Annotated[str, Field(max_length=1024)]


class TriggerCreate(BaseModel):
    """POST /integrations/{integration_id}/triggers."""

    model_config = _CLOSED

    scene_id: SceneIdParam = Field(description="The scene to activate")
    song_id: str = Field(
        min_length=1, max_length=256, description="Spotify's id of the song"
    )
    song_name: SongName = Field(description="The song's name, for people to read")
    position_ms: int = Field(
        ge=0, le=86_400_000, description="How far into the song, in milliseconds"
    )


class TriggerUpdate(BaseModel):
    """PATCH /integrations/{integration_id}/triggers/{trigger_id}: any of these.
    The song and the moment stay: another moment is another trigger."""

    model_config = _CLOSED

    scene_id: SceneIdParam
    song_name: SongName


class TriggerUpdateView(BaseModel):
    """TriggerUpdate without the request bounds: what is stored."""

    model_config = _CLOSED

    scene_id: str
    song_name: str


class Trigger(BaseModel):
    """A moment of a song that activates a scene. LedFx only keeps it: the
    client that follows Spotify's player activates the scene."""

    model_config = _CLOSED

    id: str = Field(description="Made from the song and the moment")
    scene_id: str
    song_id: str
    song_name: str
    position_ms: float | None = Field(
        description="How far into the song. Null when v1 stored something that is "
        "no number."
    )

    @classmethod
    def of(cls, trigger: SongTrigger) -> Self:
        position = trigger.song_position
        is_number = isinstance(position, (int, float)) and not isinstance(
            position, bool
        )
        return cls(
            id=trigger.id,
            scene_id=trigger.scene_id,
            song_id=str(trigger.song_id),
            song_name=str(trigger.song_name),
            position_ms=position if is_number else None,
        )
