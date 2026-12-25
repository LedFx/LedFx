"""GIF Player and Keybeat2D draw the test pattern over their picture."""

import pytest
from PIL import Image, ImageDraw

from ledfx.effects.gifplayer import GifPlayer
from ledfx.effects.keybeat2d import Keybeat2d
from tests.test_utilities.fake_ledfx import fake_ledfx


@pytest.mark.parametrize("effect_class", [GifPlayer, Keybeat2d])
def test_the_test_pattern_is_drawn(effect_class: type[GifPlayer | Keybeat2d]) -> None:
    effect = effect_class(fake_ledfx(), {"test": True})
    effect.matrix = Image.new("RGB", (8, 8))
    effect.m_draw = ImageDraw.Draw(effect.matrix)

    effect.draw()  # before the GIF arrives

    assert effect.matrix.getpixel((4, 0)) == (255, 255, 255)  # the white frame
