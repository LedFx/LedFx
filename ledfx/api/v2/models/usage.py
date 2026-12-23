"""v2 models of what uses something, such as a color: the answers of
GET …/usage."""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.usage import UsedBy

_CLOSED = ConfigDict(extra="forbid", frozen=True)


class PresetInUsage(BaseModel):
    """A preset that uses it. An id alone would not do: two effect types can
    each have a preset with it."""

    model_config = _CLOSED

    effect_type: str
    preset_id: str
    name: str


class Usage(BaseModel):
    """What uses something: what changes with it, and what keeps it from being
    deleted."""

    model_config = _CLOSED

    virtual_ids: list[str] = Field(
        description="The virtuals whose effect uses it. An effect that a temporary "
        "one covers counts, and so does that of a virtual that is off"
    )
    scene_ids: list[str] = Field(
        description="The scenes with an effect that uses it. For a picture also "
        "those that have it as their image. A scene that takes an effect's settings "
        "from a preset isn't here: the preset is"
    )
    presets: list[PresetInUsage] = Field(description="The user's presets that use it")
    definition_ids: list[str] = Field(
        description="The saved effects that draw with a colour, a gradient or a "
        "picture, whatever their settings"
    )
    playlist_ids: list[str] = Field(
        description="The playlists that have a picture as their image. Nothing "
        "else is used by a playlist"
    )

    @classmethod
    def of(cls, usage: UsedBy) -> Self:
        return cls(
            virtual_ids=list(usage.virtuals),
            scene_ids=list(usage.scenes),
            presets=[
                PresetInUsage(
                    effect_type=key.effect_type, preset_id=key.preset_id, name=name
                )
                for key, name in usage.presets.items()
            ],
            definition_ids=list(usage.effects),
            playlist_ids=list(usage.playlists),
        )
