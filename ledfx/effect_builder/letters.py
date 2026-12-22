"""A line of text as light: drawn once with one of LedFx's fonts, and kept for all
the frames that show it."""

import math
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageDraw, ImageFont

from ledfx.effect_builder.node_types import Font
from ledfx.effects.utils.words import FONT_MAPPINGS, reads_right_to_left

# In pixels. Letters on a larger light are drawn this tall and enlarged: 200 of
# them at 256 pixels take 25 ms, which would hold up every light.
TALLEST = 96
# To find out how tall the line of a font is for its size.
_TRIAL_SIZE = 1000


@dataclass(frozen=True)
class Letters:
    """A line of text."""

    # How much of each pixel is letter, 0 to 255, from the first column with
    # light to the last. As many rows as asked for. Shared, so read only.
    covers: NDArray[np.uint8]
    # Whether it is read from the right to the left.
    from_the_right: bool


# Kept for the next to ask: whoever tries an effect out draws its letters, and not
# the thread that then shows it. The one that shows them keeps them as well.
@lru_cache(maxsize=8)
def draw_letters(text: str, font: Font, height: int) -> Letters:
    """text in a line of height pixels, with room above and below the letters as
    the font has it. Spaces around it don't count, nor do several in a row."""
    from_the_right = reads_right_to_left(text)
    covers = _drawn(_words_from_the_left(text, from_the_right), font, height)
    covers.flags.writeable = False
    return Letters(covers, from_the_right)


def _words_from_the_left(text: str, from_the_right: bool) -> list[str]:
    words = text.split()
    return words[::-1] if from_the_right else words


def _drawn(words: list[str], font_name: Font, height: int) -> NDArray[np.uint8]:
    font = _font_for_a_line(font_name, height)
    space = font.getlength(" ")
    places: list[int] = []
    # The columns with light, which can begin before a word and end after it.
    first, last = math.inf, -math.inf
    pen = 0.0
    for word in words:
        place = round(pen)
        places.append(place)
        left, _top, right, _bottom = font.getbbox(word)
        if right > left:
            first = min(first, place + left)
            last = max(last, place + right)
        pen += font.getlength(word) + space
    if first >= last:  # no letter that shows, as in a line of spaces
        return np.zeros((height, 0), np.uint8)
    start = math.floor(first)
    line = Image.new("L", (math.ceil(last) - start, height))
    draw = ImageDraw.Draw(line)
    for word, place in zip(words, places, strict=True):
        draw.text((place - start, 0), word, font=font, fill=255)
    return _without_dark_ends(np.array(line))


def _without_dark_ends(covers: NDArray[np.uint8]) -> NDArray[np.uint8]:
    lit = np.flatnonzero(covers.any(axis=0))
    if not len(lit):
        return covers[:, :0]
    return covers[:, lit[0] : lit[-1] + 1].copy()


def _font_for_a_line(name: Font, height: int) -> ImageFont.FreeTypeFont:
    """The font at the largest whole size whose line is no taller than height.
    Pixel fonts are sharp at whole sizes only."""
    path = FONT_MAPPINGS[name]
    tall = sum(ImageFont.truetype(path, _TRIAL_SIZE).getmetrics())
    return ImageFont.truetype(path, max(1, height * _TRIAL_SIZE // tall))
