"""What matrix effects draw: dark where nothing sounds, the same on any
processor, and in the shape the settings ask for."""

from collections.abc import Iterator

import numpy as np
import pytest

from ledfx.effects.equalizer2d import Equalizer2d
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
