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
def text_size(font_path: str, text: str, size: int) -> tuple[float, float]:
    left, top, right, bottom = ImageFont.truetype(font_path, size).getbbox(text)
    return right - left, bottom - top


def size_by_trying_all(
    font_path: str, text: str, largest: int, space: tuple[int, int]
) -> int:
    for size in range(largest, number.SMALLEST_FONT - 1, -1):
        width, height = text_size(font_path, text, size)
        if width <= space[0] and height <= space[1]:
            return size
    return number.SMALLEST_FONT


@pytest.fixture
def tries(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    sizes: list[int] = []
    truetype = ImageFont.truetype

    def counted(font: str, size: int) -> ImageFont.FreeTypeFont:
        sizes.append(size)
        return truetype(font, size)

    monkeypatch.setattr(ImageFont, "truetype", counted)
    return sizes


@pytest.mark.parametrize("text", TEXTS)
@pytest.mark.parametrize("font", FONT_MAPPINGS)
def test_the_size_is_the_largest_that_fits(font: str, text: str) -> None:
    path = FONT_MAPPINGS[font]
    for space in SPACES:
        for largest in (space[1], space[1] // 2):
            found = number.largest_font_size(path, text, largest, space)
            assert found == size_by_trying_all(path, text, largest, space), space


@pytest.mark.parametrize("text", TEXTS)
@pytest.mark.parametrize("font", FONT_MAPPINGS)
def test_a_space_as_wide_as_the_text_is_filled(font: str, text: str) -> None:
    path = FONT_MAPPINGS[font]
    for size in range(5, 440, 29):
        width, _ = text_size(path, text, size)
        space = (int(width), 438)
        found = number.largest_font_size(path, text, 438, space)
        assert found == size_by_trying_all(path, text, 438, space), space


def test_hinting_at_the_first_size_skips_no_size_that_fits() -> None:
    """Technique is wide for its size at 438 and narrow at 412."""
    path = FONT_MAPPINGS["Technique"]
    width, _ = text_size(path, "88:88:88", 412)
    space = (int(width), 438)
    found = number.largest_font_size(path, "88:88:88", 438, space)
    # The width depends on the version of FreeType, so 412 need not be the largest.
    assert found == size_by_trying_all(path, "88:88:88", 438, space) >= 412


@pytest.mark.parametrize("space", [(1, 4096), (256, 256), (60, 4096)])
@pytest.mark.parametrize("font", FONT_MAPPINGS)
def test_a_few_tries_are_enough(
    tries: list[int], font: str, space: tuple[int, int]
) -> None:
    number.largest_font_size(FONT_MAPPINGS[font], "-999.99", space[1], space)
    assert len(tries) <= 12


def test_a_size_the_font_cannot_have_is_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    truetype = ImageFont.truetype

    def only_small(font: str, size: int) -> ImageFont.FreeTypeFont:
        if size > 20:
            raise OSError("too large")
        return truetype(font, size)

    monkeypatch.setattr(ImageFont, "truetype", only_small)
    path = FONT_MAPPINGS["Roboto Regular"]
    assert number.largest_font_size(path, "9", 25, (100, 100)) == 20
