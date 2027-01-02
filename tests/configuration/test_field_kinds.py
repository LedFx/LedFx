"""What a fader sets on the slider of a setting, for every effect there is."""

import pytest
from pydantic import Field

from ledfx.configuration.field_kinds import value_at
from ledfx.configuration.fields import CoercedFloat, CoercedInt
from ledfx.configuration.plugin import PluginConfig
from ledfx.effects import EffectRegistry
from tests.test_utilities.fake_ledfx import fake_ledfx

EFFECTS = EffectRegistry(fake_ledfx()).classes()


@pytest.mark.parametrize("effect_type", sorted(EFFECTS))
def test_an_effect_takes_every_place_of_its_sliders(effect_type: str) -> None:
    model = EFFECTS[effect_type].config_model()
    sliders = 0
    for name, info in model.model_fields.items():
        for share in (0.0, 0.123, 0.5, 0.999, 1.0):
            value = value_at(info, share)
            if value is None:
                break
            sliders += 1
            # As it is, so that a fader that stays there changes nothing.
            assert getattr(model.model_validate({name: value}), name) == value
    assert sliders  # the brightness at least


class Settings(PluginConfig):
    whole: CoercedInt = Field(3, ge=1, le=4)
    part: CoercedFloat = Field(0.5, ge=-1, le=1)
    maybe: CoercedFloat | None = Field(None, ge=0, le=10)
    above_zero: CoercedFloat = Field(1, gt=0, le=1)
    no_end: CoercedFloat = Field(1, ge=0)
    switch: bool = False
    text: str = ""


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("whole", 2),
        ("part", -0.5),
        ("maybe", 2.5),
        ("above_zero", None),
        ("no_end", None),
        ("switch", None),
        ("text", None),
    ],
)
def test_a_quarter_of_the_way(setting: str, value: float | None) -> None:
    assert value_at(Settings.model_fields[setting], 0.25) == value
