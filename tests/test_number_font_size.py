"""Number finds the size of its text in a few tries, and it is the largest one that fits."""

from functools import cache

import pytest
from PIL import ImageFont

from ledfx.effects import number
from ledfx.effects.utils.words import FONT_MAPPINGS

TEXTS = ["9", "999", "999.99", "-999.99", "-9999999999.999999", "88:88", "88:88:88"]
SPACES = [
    *[(3, 7), (16, 16), (32, 8), (8, 32), (64, 64), (128, 64), (100, 37), (256, 256)],
    *[(1, 300), (300, 1), (60, 400), (400, 60)],
]


@cache
def text_size(font_path, text, size):
    left, top, right, bottom = ImageFont.truetype(font_path, size).getbbox(text)
    return right - left, bottom - top


def size_by_trying_all(font_path, text, largest, space):
    for size in range(largest, number.SMALLEST_FONT - 1, -1):
        width, height = text_size(font_path, text, size)
        if width <= space[0] and height <= space[1]:
            return size
    return number.SMALLEST_FONT


@pytest.fixture
def tries(monkeypatch):
    sizes = []
    truetype = ImageFont.truetype

    def counted(font, size):
        sizes.append(size)
        return truetype(font, size)

    monkeypatch.setattr(number.ImageFont, "truetype", counted)
    return sizes


@pytest.mark.parametrize("text", TEXTS)
@pytest.mark.parametrize("font", FONT_MAPPINGS)
def test_the_size_is_the_largest_that_fits(font, text):
    path = FONT_MAPPINGS[font]
    for space in SPACES:
        for largest in (space[1], space[1] // 2):
            found = number.largest_font_size(path, text, largest, space)
            assert found == size_by_trying_all(path, text, largest, space), space


@pytest.mark.parametrize("space", [(1, 4096), (256, 256), (60, 4096)])
@pytest.mark.parametrize("font", FONT_MAPPINGS)
def test_a_few_tries_are_enough(tries, font, space):
    number.largest_font_size(FONT_MAPPINGS[font], "-999.99", space[1], space)
    assert len(tries) <= 12


def test_a_size_the_font_cannot_have_is_skipped(monkeypatch):
    truetype = ImageFont.truetype

    def only_small(font, size):
        if size > 20:
            raise OSError("too large")
        return truetype(font, size)

    monkeypatch.setattr(number.ImageFont, "truetype", only_small)
    path = FONT_MAPPINGS["Roboto Regular"]
    assert number.largest_font_size(path, "9", 25, (100, 100)) == 20
