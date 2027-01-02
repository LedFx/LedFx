"""The effects that LedFx brings to start from."""

import numpy as np
import pytest

from ledfx.color import (
    LEDFX_COLOR_IDS,
    LEDFX_COLORS,
    LEDFX_GRADIENT_IDS,
    LEDFX_GRADIENTS,
)
from ledfx.configuration.fields import RUNTIME_CONTEXT, VirtualId
from ledfx.configuration.models import replace_model
from ledfx.effect_builder.cost import estimate_cost
from ledfx.effect_builder.description import Description, read_description
from ledfx.effect_builder.effect import BuiltEffect
from ledfx.effect_builder.follow import Signals
from ledfx.effect_builder.frame import Grid
from ledfx.effect_builder.program import Memory, compile_program
from ledfx.effect_builder.recipes import RECIPES, Recipe
from ledfx.effect_builder.version import version_of
from ledfx.effects import EffectRegistry
from ledfx.names import comparable_name
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import running_core

EACH = pytest.mark.parametrize("recipe", RECIPES, ids=[r.id for r in RECIPES])
BLEND = "blend-two-effects"  # made of LedFx's own effects, which only a light draws
SIMPLE = [recipe for recipe in RECIPES if recipe.id != BLEND]
EACH_SIMPLE = pytest.mark.parametrize("recipe", SIMPLE, ids=[r.id for r in SIMPLE])
PALETTE = {
    **{LEDFX_COLOR_IDS[name]: value for name, value in LEDFX_COLORS.items()},
    **{LEDFX_GRADIENT_IDS[name]: value for name, value in LEDFX_GRADIENTS.items()},
}


def _read(recipe: Recipe) -> Description:
    settings_of = EffectRegistry(fake_ledfx()).settings_of_layer
    return read_description(recipe.definition, settings_of)


def _signals(level: float, hits: int) -> Signals:
    return Signals(
        levels={"bass": level, "volume": level},
        hits={"kick": hits},
        spectrum=np.full(24, level, np.float32),
    )


def _brightness(recipe: Recipe, grid: Grid, *, loud: bool) -> list[float]:
    """The mean of each frame of a second."""
    program = compile_program(read_description(recipe.definition), grid, PALETTE)
    memory = Memory()
    frames = [
        program.draw(memory, 1 / 60, _signals(float(loud), loud * frame // 15))
        for frame in range(60)
    ]
    return [float(frame.mean()) for frame in frames]


def test_ids_and_names_are_unique_and_free() -> None:
    assert len({recipe.id for recipe in RECIPES}) == len(RECIPES)
    names = {comparable_name(recipe.name) for recipe in RECIPES}
    assert len(names) == len(RECIPES)
    # A copy can be saved under the same name.
    effects = EffectRegistry(fake_ledfx()).classes().values()
    built_in = {comparable_name(effect.NAME) for effect in effects}
    assert not names & built_in


def test_the_ids_never_change() -> None:
    assert [recipe.id for recipe in RECIPES] == [
        "bass-wave",
        "kick-sparks",
        "breathing-colors",
        "loudness-meter",
        "starry-night",
        "tones-in-color",
        "kick-ring",
        "dancing-colors",
        BLEND,
    ]


@EACH
def test_it_has_something_to_turn(recipe: Recipe) -> None:
    dials = _read(recipe).dials
    assert len(dials) >= 2
    assert all(dial.label for dial in dials)
    # What the colors of an album go to.
    assert dials[0].id == "gradient"


@EACH_SIMPLE
@pytest.mark.parametrize("grid", [Grid(1, 60), Grid(16, 16)], ids=["strip", "matrix"])
def test_it_shows_something_with_music(recipe: Recipe, grid: Grid) -> None:
    assert max(_brightness(recipe, grid, loud=True)) > 0.02


@EACH_SIMPLE
def test_most_do_not_need_music(recipe: Recipe) -> None:
    silent = max(_brightness(recipe, Grid(1, 60), loud=False))
    assert (silent > 0.005) == (recipe.id != "tones-in-color")


@EACH_SIMPLE
def test_it_is_light_enough_for_a_matrix_of_64_by_64(recipe: Recipe) -> None:
    program = compile_program(
        read_description(recipe.definition), Grid(64, 64), PALETTE
    )
    assert estimate_cost(program).total < 1000 / 60 / 4


@pytest.mark.parametrize("rows", [1, 16])
def test_two_effects_are_blended_by_a_text(
    monkeypatch: pytest.MonkeyPatch, rows: int
) -> None:
    """On a strip too, though letters need rows."""
    [recipe] = [recipe for recipe in RECIPES if recipe.id == BLEND]
    for core in running_core(monkeypatch):
        core.drawing.stop(1)
        light = core.virtuals.get_or_raise(VirtualId("matrix"))
        light.replace_config(replace_model(light.config, rows=rows, transition_time=0))
        description = read_description(
            recipe.definition, core.effects.settings_of_layer, RUNTIME_CONTEXT
        )
        built = BuiltEffect(core, {}, version_of(description, core.palette))
        light.set_effect(built, transition=False)
        built._render()
        pixels = built.get_pixels()
        assert pixels is not None
        assert pixels.any()
        assert built.failure is None
