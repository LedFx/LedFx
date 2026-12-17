"""EffectRegistry.validate_config: the one conversion from raw settings to
an effect type's typed config."""

import pytest
from pydantic import ValidationError

from ledfx.effects import EffectRegistry
from ledfx.effects.rainbow import RainbowEffect
from tests.test_utilities.fake_ledfx import fake_ledfx


@pytest.fixture
def effects() -> EffectRegistry:
    return EffectRegistry(fake_ledfx())


def test_settings_become_the_types_own_config(effects: EffectRegistry) -> None:
    config = effects.validate_config("rainbow", {"blur": 2.5})

    assert isinstance(config, RainbowEffect.Config)
    assert config.as_dict()["blur"] == 2.5


def test_settings_left_out_take_their_defaults(effects: EffectRegistry) -> None:
    config = effects.validate_config("rainbow", {})

    assert config == RainbowEffect.Config.model_validate({})


def test_a_bad_value_is_a_validation_error(effects: EffectRegistry) -> None:
    with pytest.raises(ValidationError):
        effects.validate_config("rainbow", {"speed": "fast"})


def test_an_unknown_type_is_a_key_error(effects: EffectRegistry) -> None:
    with pytest.raises(KeyError):
        effects.validate_config("nosuchtype", {})
