"""The colors of Water come from the height of its waves."""

import numpy as np

from ledfx.effects import USUAL_FRAME_RATE
from ledfx.effects.water import Water
from tests.test_effects_at_any_frame_rate import draw, running


def test_the_hues_of_water_go_up_and_down_with_its_height() -> None:
    effect = running(Water)
    heights = []
    for frame in range(60):
        if frame % 10 == 0:
            effect.drops_queue.append([(30, 7.5), (70, 2.3)])
        draw(effect, 1, USUAL_FRAME_RATE)

        height = effect._buffer[effect._cur_buffer]
        # 0 at whole heights, 1 halfway between them, and just as steep both ways
        wanted = 1 - np.abs(1 - 2 * (height % 1))
        assert effect.hsv_array is not None
        np.testing.assert_allclose(effect.hsv_array[:, 0], wanted, atol=1e-12)
        heights.append(height.copy())
    # Waves on both sides of 0, and higher than one turn of the hues.
    assert np.min(heights) < -0.5
    assert np.max(heights) > 2
