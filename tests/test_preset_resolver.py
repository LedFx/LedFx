"""resolve_preset: the one lookup from a preset id to an effect's settings.

Built-in presets come first, then the user's. "reset" is the built-in preset
every effect has: its default settings. A category limits the lookup to one
library, as the v1 presets API asks for.
"""

import pytest

from ledfx.configuration.models import Preset
from ledfx.configuration.presets import RESET_PRESET_ID, resolve_preset
from ledfx.effects import EffectRegistry
from ledfx.presets import ledfx_presets
from ledfx.utils import generate_default_config
from tests.test_utilities.fake_ledfx import fake_ledfx


@pytest.fixture
def effects() -> EffectRegistry:
    return EffectRegistry(fake_ledfx())


def user_preset(preset_id: str, blur: float) -> dict[str, dict[str, Preset]]:
    """A user library holding one rainbow preset."""
    return {"rainbow": {preset_id: Preset(name=preset_id, config={"blur": blur})}}


def test_a_builtin_preset_gives_its_settings(effects: EffectRegistry) -> None:
    settings = resolve_preset("rainbow", "cascade", user_presets={}, effects=effects)

    assert settings == ledfx_presets["rainbow"]["cascade"]["config"]


def test_a_user_preset_gives_its_settings(effects: EffectRegistry) -> None:
    settings = resolve_preset(
        "rainbow", "mine", user_presets=user_preset("mine", 3.3), effects=effects
    )

    assert settings == {"blur": 3.3}


def test_a_builtin_preset_wins_over_a_user_preset_with_its_id(
    effects: EffectRegistry,
) -> None:
    settings = resolve_preset(
        "rainbow", "cascade", user_presets=user_preset("cascade", 3.3), effects=effects
    )

    assert settings == ledfx_presets["rainbow"]["cascade"]["config"]


def test_reset_gives_the_effect_defaults(effects: EffectRegistry) -> None:
    settings = resolve_preset(
        "rainbow",
        RESET_PRESET_ID,
        user_presets=user_preset(RESET_PRESET_ID, 3.3),
        effects=effects,
    )

    assert settings == generate_default_config(effects, "rainbow")


def test_the_user_category_finds_a_user_preset_a_builtin_shadows(
    effects: EffectRegistry,
) -> None:
    settings = resolve_preset(
        "rainbow",
        "cascade",
        user_presets=user_preset("cascade", 3.3),
        effects=effects,
        category="user_presets",
    )

    assert settings == {"blur": 3.3}


def test_the_user_category_has_no_reset_of_its_own(effects: EffectRegistry) -> None:
    """Only the user's own preset named reset, if there is one."""
    no_user_reset = resolve_preset(
        "rainbow",
        RESET_PRESET_ID,
        user_presets={},
        effects=effects,
        category="user_presets",
    )
    user_reset = resolve_preset(
        "rainbow",
        RESET_PRESET_ID,
        user_presets=user_preset(RESET_PRESET_ID, 3.3),
        effects=effects,
        category="user_presets",
    )

    assert no_user_reset is None
    assert user_reset == {"blur": 3.3}


def test_the_builtin_category_ignores_user_presets(effects: EffectRegistry) -> None:
    settings = resolve_preset(
        "rainbow",
        "mine",
        user_presets=user_preset("mine", 3.3),
        effects=effects,
        category="ledfx_presets",
    )

    assert settings is None


def test_the_builtin_category_has_reset_for_an_effect_without_builtins(
    effects: EffectRegistry,
) -> None:
    assert "texter2d" not in ledfx_presets

    settings = resolve_preset(
        "texter2d",
        RESET_PRESET_ID,
        user_presets={},
        effects=effects,
        category="ledfx_presets",
    )

    assert settings == generate_default_config(effects, "texter2d")


def test_an_unknown_preset_is_none(effects: EffectRegistry) -> None:
    assert resolve_preset("rainbow", "nope", user_presets={}, effects=effects) is None


def test_an_unregistered_effect_type_has_no_reset(effects: EffectRegistry) -> None:
    settings = resolve_preset(
        "nosuchtype", RESET_PRESET_ID, user_presets={}, effects=effects
    )

    assert settings is None


def test_changing_the_settings_leaves_the_presets_alone(
    effects: EffectRegistry,
) -> None:
    library = user_preset("mine", 3.3)
    builtin = resolve_preset("rainbow", "cascade", user_presets={}, effects=effects)
    users = resolve_preset("rainbow", "mine", user_presets=library, effects=effects)
    assert builtin is not None and users is not None

    builtin["blur"] = 99.0
    users["blur"] = 99.0

    assert ledfx_presets["rainbow"]["cascade"]["config"]["blur"] != 99.0
    assert library["rainbow"]["mine"].config == {"blur": 3.3}
