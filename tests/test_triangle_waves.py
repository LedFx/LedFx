"""The hues that Water and Melt and Sparkle make with triangle() are in float64: in
float32, the top of a triangle is a whole 1, which is the first color of the gradient
again and not the last."""

from types import ModuleType

import numpy as np
import pytest

from ledfx.effects import USUAL_FRAME_RATE, melt_and_sparkle, water
from ledfx.effects.hsv_effect import HSVEffect
from ledfx.effects.math import triangle
from tests.test_effects_at_any_frame_rate import draw, running


@pytest.mark.parametrize(
    ("module", "effect_type"),
    [(water, water.Water), (melt_and_sparkle, melt_and_sparkle.MeltSparkle)],
)
def test_a_triangle_is_made_in_float64(
    monkeypatch: pytest.MonkeyPatch, module: ModuleType, effect_type: type[HSVEffect]
) -> None:
    given: list[np.dtype] = []

    def noted(values: np.ndarray) -> np.ndarray:
        given.append(values.dtype)
        return triangle(values)

    monkeypatch.setattr(module, "triangle", noted)
    draw(running(effect_type), 2, USUAL_FRAME_RATE)

    assert given
    assert set(given) == {np.dtype(np.float64)}
