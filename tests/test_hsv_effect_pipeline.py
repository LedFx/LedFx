"""Check shared gradient HSV output against a scalar saturation/value reference."""

from types import SimpleNamespace
from typing import Literal, cast

import numpy as np
import pytest

from ledfx.effects.hsv_effect import HSVEffect


@pytest.mark.parametrize("count", [1, 17, 1024])
@pytest.mark.parametrize("order", ["C", "F"])
def test_hsv_gradient_saturation_and_value_match_scalar_reference(
    count: int, order: Literal["C", "F"]
) -> None:
    rng = np.random.default_rng(72)
    colors = max(count, 256)
    gradient = np.array(rng.uniform(0, 255, (3, colors)), order=order)
    hues = rng.uniform(-2, 2, count)
    saturations = rng.uniform(-0.1, 1.1, count)
    values = rng.uniform(0, 1, count)
    source = np.column_stack((hues, saturations, values))
    indices = np.floor((hues % 1) * (colors - 1)).astype(int)
    expected = np.array(
        [
            [
                (channel + (max(gradient[:, index]) - channel) * (1 - saturation))
                * value
                for channel in gradient[:, index]
            ]
            for index, saturation, value in zip(indices, saturations, values)
        ]
    )
    effect = SimpleNamespace(
        now=0.0,
        lows_clock=None,
        _drawn_at=0.0,
        _lows_at=0.0,
        render_hsv=lambda: None,
        hsv_array=source,
        config=SimpleNamespace(fix_hues=False),
        pixel_count=count,
        pixels=np.empty((count, 3)),
        _h_indices=np.zeros(count, dtype=int),
        _pixel_max=np.empty((count, 1)),
        _saturation_work=np.empty(count),
        _inverse_saturation=np.empty(count),
        _assert_gradient=lambda: None,
        _gradient_curve=gradient,
        roll_gradient=lambda: None,
    )
    HSVEffect.render(cast(HSVEffect, effect))
    np.testing.assert_array_equal(effect.pixels, expected)
    np.testing.assert_array_equal(effect.hsv_array[:, 1], saturations)
    np.testing.assert_array_equal(effect.hsv_array[:, 2], values)
