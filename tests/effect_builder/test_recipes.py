"""The effects that LedFx brings to start from."""

import numpy as np
import pytest

from ledfx.color import (
    LEDFX_COLOR_IDS,
    LEDFX_COLORS,
    LEDFX_GRADIENT_IDS,
    LEDFX_GRADIENTS,
)
from ledfx.effect_builder.cost import estimate_cost
from ledfx.effect_builder.description import read_description
from ledfx.effect_builder.follow import Signals
from ledfx.effect_builder.frame import Grid
from ledfx.effect_builder.program import Memory, compile_program
from ledfx.effect_builder.recipes import RECIPES, Recipe
from ledfx.effects import EffectRegistry
from ledfx.names import comparable_name
from tests.test_utilities.fake_ledfx import fake_ledfx

EACH = pytest.mark.parametrize("recipe", RECIPES, ids=[r.id for r in RECIPES])
PALETTE = {
    **{LEDFX_COLOR_IDS[name]: value for name, value in LEDFX_COLORS.items()},
    **{LEDFX_GRADIENT_IDS[name]: value for name, value in LEDFX_GRADIENTS.items()},
}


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
        "breathing-colours",
        "loudness-meter",
        "starry-night",
        "tones-in-colour",
        "kick-ring",
        "dancing-colours",
    ]


@EACH
def test_it_has_something_to_turn(recipe: Recipe) -> None:
    dials = read_description(recipe.definition).dials
    assert len(dials) >= 2
    assert all(dial.label for dial in dials)
    # What the colours of an album go to.
    assert dials[0].id == "gradient"


@EACH
@pytest.mark.parametrize("grid", [Grid(1, 60), Grid(16, 16)], ids=["strip", "matrix"])
def test_it_shows_something_with_music(recipe: Recipe, grid: Grid) -> None:
    assert max(_brightness(recipe, grid, loud=True)) > 0.02


@EACH
def test_most_do_not_need_music(recipe: Recipe) -> None:
    silent = max(_brightness(recipe, Grid(1, 60), loud=False))
    assert (silent > 0.005) == (recipe.id != "tones-in-colour")


@EACH
def test_it_is_light_enough_for_a_matrix_of_64_by_64(recipe: Recipe) -> None:
    program = compile_program(
        read_description(recipe.definition), Grid(64, 64), PALETTE
    )
    assert estimate_cost(program).total < 1000 / 60 / 4
