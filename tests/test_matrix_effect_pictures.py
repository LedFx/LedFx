"""What matrix effects draw: dark where nothing sounds, the same on any
processor, and in the shape the settings ask for."""

from collections.abc import Iterator

import numpy as np
import pytest

from ledfx.effects.concentric import Concentric
from ledfx.effects.equalizer2d import Equalizer2d
from ledfx.effects.plasmawled import Plasmawled
from tests.test_utilities.matrix import MatrixEffects, drawn, matrix_effects


@pytest.fixture
def effects() -> Iterator[MatrixEffects]:
    yield from matrix_effects()


# Equalizer2d

POWER_GRADIENTS = ["Off", "Solid", "Progressive", "Stretch"]


@pytest.mark.parametrize("center", [False, True])
@pytest.mark.parametrize("power_gradient", POWER_GRADIENTS)
def test_a_silent_equalizer_is_dark(
    effects: MatrixEffects, power_gradient: str, center: bool
) -> None:
    effect = effects.start(
        Equalizer2d, 8, 32, power_gradient=power_gradient, center=center
    )
    effect.r = np.zeros(8 * 32)

    assert not drawn(effect).any()


@pytest.mark.parametrize("power_gradient", POWER_GRADIENTS)
@pytest.mark.parametrize(("volume", "lit_rows"), [(0.5, 4), (1.0, 8)])
def test_an_equalizer_bar_is_as_tall_as_its_volume(
    effects: MatrixEffects, power_gradient: str, volume: float, lit_rows: int
) -> None:
    effect = effects.start(
        Equalizer2d,
        8,
        32,
        power_gradient=power_gradient,
        gradient="#ffffff",
    )
    effect.r = np.full(8 * 32, volume)

    lit = drawn(effect).any(axis=2).all(axis=1)

    assert lit.tolist() == [False] * (8 - lit_rows) + [True] * lit_rows


# PlasmaWled2d


def test_plasma_looks_the_same_on_any_processor(effects: MatrixEffects) -> None:
    """A float above 255 has no defined uint8: x86 wraps it, ARM takes 255.
    From 2**31 up x86 gives 0, which shows here."""
    effect = effects.start(Plasmawled, 8, 8)
    angles = np.arange(256, dtype=float)
    far_on = 256.0 * 2**30  # after a whole number of turns

    np.testing.assert_array_equal(effect.sin8(angles + far_on), effect.sin8(angles))
    np.testing.assert_array_equal(effect.cos8(angles + far_on), effect.cos8(angles))


def test_plasma_keeps_its_pattern_far_into_the_clock(effects: MatrixEffects) -> None:
    effect = effects.start(Plasmawled, 8, 8, speed_multiplication=0, speed=0)
    drawn(effect)  # lays the matrix out
    # Whole turns of every angle (a, a / 3 and a / 4), after 107 days.
    whole_turns = 256 * 12 * 3_000_000 / 1000

    pictures = []
    for now in (0.0, whole_turns):
        effect.now = now
        effect.draw()
        pictures.append(np.array(effect.matrix))

    np.testing.assert_array_equal(pictures[0], pictures[1])


# Concentric


def test_a_small_gradient_scale_repeats_the_rings(effects: MatrixEffects) -> None:
    effect = effects.start(Concentric, 32, 32, gradient_scale=0.1, idle_speed=0)

    picture = drawn(effect)

    _, pixels_of_a_color = np.unique(picture.reshape(-1, 3), axis=0, return_counts=True)
    assert pixels_of_a_color.max() < 32 * 32 / 10
