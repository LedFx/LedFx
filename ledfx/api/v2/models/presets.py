"""v2 presets models."""

from typing import TYPE_CHECKING, Annotated, Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.api.v2.models.ids import PresetIdParam
from ledfx.api.v2.models.plugins import (
    EffectConfigBody,
    EffectConfigPatchBody,
    EffectState,
    TypeId,
    effect_state,
)
from ledfx.preset_manager import ListedPreset

if TYPE_CHECKING:
    from ledfx.effects import EffectRegistry

_CLOSED = ConfigDict(extra="forbid", frozen=True)
# Models holding an effect union: its schema is built on first use, after the
# plugin registries have loaded (see ledfx.api.v2.models.plugins).
_LAZY = ConfigDict(extra="forbid", frozen=True, defer_build=True)

PresetName = Annotated[str, Field(min_length=1, max_length=128)]


class Preset(BaseModel):
    """A preset: an effect type with settings. Settings the preset does not
    store have their defaults. A built-in one can't be changed."""

    model_config = _LAZY

    id: str
    name: str
    builtin: bool
    effect: EffectState

    @classmethod
    def of(cls, preset: ListedPreset, effects: "EffectRegistry") -> Self:
        return cls.model_construct(
            id=preset.id,
            name=preset.name,
            builtin=preset.builtin,
            effect=effect_state(preset.effect_type, preset.config, effects),
        )


class VirtualPreset(Preset):
    """A preset of the effect that a virtual runs."""

    model_config = _LAZY

    active: bool = Field(description="Whether the effect has these settings now")

    @classmethod
    def of_running(
        cls, preset: ListedPreset, effects: "EffectRegistry", *, active: bool
    ) -> Self:
        shown = Preset.of(preset, effects)
        return cls.model_construct(**dict(shown), active=active)


class PresetCreate(BaseModel):
    """POST /effects/{effect_type}/presets: a new preset. Settings left out of
    config take their defaults."""

    model_config = _LAZY

    name: PresetName
    config: EffectConfigBody


class PresetUpdate(BaseModel):
    """PATCH /effects/{effect_type}/presets/{preset_id} (as
    Partial[PresetUpdate]): any of these. config merges into the preset's
    settings."""

    model_config = _LAZY

    name: PresetName
    config: EffectConfigPatchBody


class PresetRef(BaseModel):
    """An effect type and one of its presets. An id alone would not do: every
    type has a preset "reset"."""

    model_config = _CLOSED

    type: TypeId
    preset_id: PresetIdParam


class SavePreset(BaseModel):
    """POST /virtuals/{virtual_id}/save-preset: the name to save under."""

    model_config = _CLOSED

    name: PresetName
