"""v2 models of a Music Assistant integration."""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.nowplaying.providers.music_assistant import Player


class Speaker(BaseModel):
    """A speaker of Music Assistant, or a group of them."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(
        description="What the integration's setting speaker takes, to follow this one"
    )
    name: str
    online: bool = Field(
        description="Whether Music Assistant can reach it at the moment"
    )
    is_playing: bool

    @classmethod
    def of(cls, player: Player) -> Self:
        return cls(
            id=player.player_id,
            name=player.name,
            online=player.available,
            is_playing=player.is_playing,
        )
