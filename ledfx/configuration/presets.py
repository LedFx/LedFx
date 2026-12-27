"""Preset lookup and effect-config comparison (ignoring UI-only keys)."""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Literal, NamedTuple

from ledfx.configuration.models import EffectPart, Preset
from ledfx.configuration.plugin import PluginConfig
from ledfx.presets import ledfx_presets
from ledfx.utils import generate_default_config

if TYPE_CHECKING:
    from ledfx.effects import DummyEffect, Effect, EffectRegistry

RESET_PRESET_ID = "reset"
"""The built-in preset every effect has: its default settings."""

PresetCategory = Literal["ledfx_presets", "user_presets"]
"""The built-in presets or the user's, as the v1 presets API names them."""

UI_ONLY_KEYS_IGNORED_FOR_CONFIG_COMPARISON = [
    "advanced",
    "diag",
    "gradient_name",  # UI field that gets expanded to gradient value
]


def filter_config_for_comparison(config: object) -> dict[str, object]:
    """Filter out UI-only keys from effect configuration for comparison.

    Removes keys like 'advanced' and 'diag' that are UI-only and don't
    affect the actual effect behavior.

    Args:
        config (dict): The configuration dictionary to filter.

    Returns:
        dict: A new dictionary with UI-only keys removed.
    """
    if isinstance(config, PluginConfig):
        config = config.as_dict()  # a running effect's config
    if not isinstance(config, dict):
        return {}
    return {
        k: v
        for k, v in config.items()
        if k not in UI_ONLY_KEYS_IGNORED_FOR_CONFIG_COMPARISON
    }


def configs_match(config1: object, config2: object) -> bool:
    """Compare two effect configurations, ignoring UI-only keys.

    Args:
        config1 (dict): First configuration to compare.
        config2 (dict): Second configuration to compare.

    Returns:
        bool: True if configurations match (ignoring UI-only keys), False otherwise.
    """
    return filter_config_for_comparison(config1) == filter_config_for_comparison(
        config2
    )


def preset_category(
    user_presets: dict[str, dict[str, Preset]], category: str
) -> Mapping[str, Mapping[str, object]]:
    """The presets of a category: the built-in dicts or config.user_presets."""
    return user_presets if category == "user_presets" else ledfx_presets


class Look(NamedTuple):
    """What an effect looks like, as one value, for looks_as."""

    settings: dict[str, object]  # every one that counts
    # The type and the settings of each. None: nothing is said of them.
    parts: dict[str, tuple[str, dict[str, object]]] | None


def look_of(
    config: PluginConfig | dict[str, object],
    parts: Mapping[str, tuple[str, PluginConfig | dict[str, object]]] | None,
) -> Look:
    """What an effect with these settings looks like. parts has the type and the
    settings of each; None, for a built-in preset, says nothing of them."""
    if parts is None:
        return Look(filter_config_for_comparison(config), None)
    return Look(
        filter_config_for_comparison(config),
        {
            name: (effect_type, filter_config_for_comparison(settings))
            for name, (effect_type, settings) in parts.items()
        },
    )


def look_of_running(effect: "Effect | DummyEffect | None") -> Look:
    if effect is None:
        return Look({}, {})
    parts = getattr(effect, "parts", {})
    return look_of(
        effect.config, {name: (part.type, part.config) for name, part in parts.items()}
    )


def looks_as(one: Look, wanted: Look) -> bool:
    """Whether one look is the wanted one. Where that says nothing of parts, those of
    the other don't count."""
    if wanted.parts is None:
        return one.settings == wanted.settings
    return one == wanted


class PresetSettings(NamedTuple):
    """What a preset gives an effect."""

    config: dict[str, object]
    # None: a built-in one, which says nothing of them.
    parts: Mapping[str, EffectPart] | None


def find_preset(
    effect_type: str,
    preset_id: str,
    *,
    user_presets: Mapping[str, Mapping[str, Preset]],
    effects: "EffectRegistry",
    category: PresetCategory | None = None,
) -> PresetSettings | None:
    """What a preset gives an effect, or None when there is no such preset. Every preset lookup goes through here.

    The built-in presets come first, then the user's, so a user preset with a
    built-in's id is found only by asking for category "user_presets". The
    built-in "reset" is the effect's default settings; an effect type the
    registry does not know has none. A category searches only that library.
    The settings returned are a copy, the caller's to change.
    """
    search_builtin = category is None or category == "ledfx_presets"
    search_user = category is None or category == "user_presets"

    if search_builtin:
        if preset_id == RESET_PRESET_ID:
            if not effects.knows(effect_type):
                return None
            return PresetSettings(generate_default_config(effects, effect_type), None)
        builtin = ledfx_presets.get(effect_type, {}).get(preset_id)
        if builtin is not None:
            return PresetSettings(dict(builtin["config"]), None)

    if search_user:
        user = user_presets.get(effect_type, {}).get(preset_id)
        if user is not None:
            return PresetSettings(dict(user.config), user.parts)

    return None


def resolve_preset(
    effect_type: str,
    preset_id: str,
    *,
    user_presets: Mapping[str, Mapping[str, Preset]],
    effects: "EffectRegistry",
    category: PresetCategory | None = None,
) -> dict[str, object] | None:
    """The settings alone of find_preset, for an effect that has no parts."""
    found = find_preset(
        effect_type,
        preset_id,
        user_presets=user_presets,
        effects=effects,
        category=category,
    )
    return None if found is None else found.config
