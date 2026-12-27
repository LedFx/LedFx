"""A Blender as API v1 shows it.

v1 knows nothing of the parts of an effect. Its Blender names a light in each of the
settings mask, foreground and background, and in three more how the picture of that
light is fitted. LedFx has a part "Another light" for each of these. Here one is made of
the other.

A part that runs another effect is "" for v1, as one that isn't chosen. A client that
sends that back changes nothing: only one that names a light, or that takes away a light
it was shown, changes a part.
"""

from collections.abc import Mapping
from typing import Annotated

from pydantic import ConfigDict, Field

from ledfx.configuration.fields import (
    PLAIN_COLORS_ONLY,
    OneOf,
    VirtualId,
    VirtualIdSetting,
)
from ledfx.configuration.models import EffectPart
from ledfx.configuration.plugin import PluginConfig
from ledfx.effects import Effect, EffectRegistry
from ledfx.effects.another_light import ANOTHER_LIGHT
from ledfx.effects.blender import Blender

BLENDER = "blender"  # its type
# What v1 calls each fit of "Another light".
_FITS = {"stretch": "2d full", "tile": "2d tile"}
_FITS_OF_V1 = {of_v1: fit for fit, of_v1 in _FITS.items()}
_Fit = Annotated[str, OneOf(list(_FITS_OF_V1))]


class _LightsInV1(Effect.Config):
    mask_stretch: _Fit = Field(
        "2d full",
        description="How to stretch the mask source pixles to the effect pixels",
    )
    background_stretch: _Fit = Field(
        "2d full",
        description="How to stretch the background source pixles to the effect pixels",
    )
    foreground_stretch: _Fit = Field(
        "2d full",
        description="How to stretch the foreground source pixles to the effect pixels",
    )
    mask: VirtualIdSetting = Field(
        VirtualId(""), description="The virtual from which to source the mask"
    )
    foreground: VirtualIdSetting = Field(
        VirtualId(""), description="The virtual from which to source the foreground"
    )
    background: VirtualIdSetting = Field(
        VirtualId(""), description="The virtual from which to source the background"
    )


# Its settings are in v1's order: those of every effect, the lights, the Blender's. A
# docstring would be in the schema.
class BlenderInV1(Blender.Config, _LightsInV1):
    model_config = ConfigDict(title="Config")


def model_in_v1(effect: type[Effect]) -> type[PluginConfig]:
    """The settings of an effect as v1 has them."""
    return BlenderInV1 if effect is Blender else effect.config_model()


def checked_in_v1(
    effects: EffectRegistry, effect_type: str, settings: Mapping[str, object]
) -> PluginConfig:
    """EffectRegistry.validate_plain_config for the settings that v1 has."""
    if effect_type != BLENDER:
        return effects.validate_plain_config(effect_type, settings)
    return BlenderInV1.model_validate(settings, context=PLAIN_COLORS_ONLY)


def settings_in_v1(
    effect_type: str,
    settings: Mapping[str, object],
    parts: Mapping[str, EffectPart] | None,
) -> dict[str, object]:
    """The settings of an effect with these parts, as v1 shows them."""
    shown = dict(settings)
    if effect_type != BLENDER:
        return shown
    for name in Blender.PARTS:
        part = (parts or {}).get(name)
        light = part.config if part and part.type == ANOTHER_LIGHT else {}
        shown[name] = light.get("virtual_id", "")
        fit = light.get("fit")
        shown[f"{name}_stretch"] = _FITS["tile" if fit == "tile" else "stretch"]
    return shown


def config_in_v1(effect: Effect) -> PluginConfig | dict[str, object]:
    """The settings of a running effect as v1 shows them."""
    if effect.type != BLENDER:
        return effect.config
    return settings_in_v1(effect.type, effect.config.as_dict(), effect.to_store().parts)


def taken_from_v1(
    effect_type: str,
    settings: Mapping[str, object],
    parts: Mapping[str, EffectPart],
) -> tuple[dict[str, object], dict[str, EffectPart]]:
    """The settings and the parts that an effect gets, when a client of v1 sends all of
    settings and the effect has these parts. They need not be checked."""
    own, given = dict(settings), dict(parts)
    if effect_type != BLENDER:
        return own, given
    shown = settings_in_v1(BLENDER, {}, parts)
    for name in Blender.PARTS:
        light = own.pop(name, "")
        fit = own.pop(f"{name}_stretch", None)
        if light and isinstance(light, str):
            before = given.get(name)
            kept = before.config if before and before.type == ANOTHER_LIGHT else {}
            chosen = {
                "virtual_id": light,
                "fit": _FITS_OF_V1.get(str(fit), "stretch"),
            }
            given[name] = EffectPart(type=ANOTHER_LIGHT, config={**kept, **chosen})
        elif shown[name]:
            del given[name]
    return own, given
