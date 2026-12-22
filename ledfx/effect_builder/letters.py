"""A line of text as light: drawn once with one of LedFx's fonts, and kept for all
the frames that show it."""

import math
import unicodedata
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
from itertools import groupby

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
    # The mean of each column, 0 to 1, as one row: what a strip shows.
    on_a_strip: NDArray[np.float32]
    # Whether it is read from the right to the left.
    from_the_right: bool


# Kept for the next to ask: whoever tries an effect out draws its letters, and not
# the thread that then shows it. The one that shows them keeps them as well.
@lru_cache(maxsize=8)
def draw_letters(text: str, font: Font, height: int) -> Letters:
    """text in a line of height pixels, with room above and below the letters as
    the font has it. Spaces around it don't count, nor do several in a row."""
    from_the_right = reads_right_to_left(text)
    covers = _drawn(words_from_the_left(text), font, height)
    on_a_strip = covers.mean(axis=0, keepdims=True, dtype=np.float32) / np.float32(255)
    for shared in (covers, on_a_strip):
        shared.flags.writeable = False
    return Letters(covers, on_a_strip, from_the_right)


class _Reads(Enum):
    """The direction a word is read in."""

    LEFT_TO_RIGHT = 0
    RIGHT_TO_LEFT = 1
    # A number among words read from the right: the next word is to its left.
    NUMBER = 2
    # A dash, say: it goes with the words around it.
    AS_ITS_PLACE = 3


def words_from_the_left(text: str) -> list[str]:
    """The words of text in the order they stand in, as the bidirectional
    algorithm of Unicode has it: in a Hebrew line, English words keep their own
    order, and so do Hebrew words in an English one. Each word is laid out by
    itself later, so a sign at its end stays with it, and the characters that
    override a direction change no order."""
    words = text.split()
    line = _Reads.LEFT_TO_RIGHT
    if reads_right_to_left(text):
        line = _Reads.RIGHT_TO_LEFT
    # How deep each word and each space is in what is read the other way: even
    # from the left, odd from the right.
    levels: list[int] = []
    items: list[str] = []
    directions = _directions(words, line)
    for index, (word, direction) in enumerate(zip(words, directions, strict=True)):
        if index:
            items.append("")
            levels.append(
                _level(_between(directions[index - 1], direction, line), line)
            )
        items.append(word)
        levels.append(_level(direction, line))
    for level in range(max(levels, default=0), 0, -1):
        items, levels = _turned(items, levels, level)
    return [item for item in items if item]


def _directions(words: list[str], line: _Reads) -> list[_Reads]:
    """Of each word in a line that is read as line."""
    directions: list[_Reads] = []
    before = line
    for word in words:
        kinds = [unicodedata.bidirectional(character) for character in word]
        letters = [kind for kind in kinds if kind in ("L", "R", "AL")]
        if letters:
            directions.append(_of_letter(letters[0]))
            before = _of_letter(letters[-1])
        elif "AN" in kinds or ("EN" in kinds and before is _Reads.RIGHT_TO_LEFT):
            directions.append(_Reads.NUMBER)
        elif "EN" in kinds:
            directions.append(_Reads.LEFT_TO_RIGHT)
        else:
            directions.append(_Reads.AS_ITS_PLACE)
    for index, direction in enumerate(directions):
        if direction is _Reads.AS_ITS_PLACE:
            after = (d for d in directions[index:] if d is not _Reads.AS_ITS_PLACE)
            left = directions[index - 1] if index else line
            directions[index] = _between(left, next(after, line), line)
    return directions


def _of_letter(kind: str) -> _Reads:
    return _Reads.LEFT_TO_RIGHT if kind == "L" else _Reads.RIGHT_TO_LEFT


def _between(before: _Reads, after: _Reads, line: _Reads) -> _Reads:
    """How a space or a sign between two words is read: as both, or as the line."""
    from_the_left = [d is _Reads.LEFT_TO_RIGHT for d in (before, after)]
    if all(from_the_left):
        return _Reads.LEFT_TO_RIGHT
    return line if any(from_the_left) else _Reads.RIGHT_TO_LEFT


def _level(direction: _Reads, line: _Reads) -> int:
    if direction is _Reads.RIGHT_TO_LEFT:
        return 1
    if direction is _Reads.NUMBER or line is _Reads.RIGHT_TO_LEFT:
        return 2
    return 0


def _turned(
    items: list[str], levels: list[int], level: int
) -> tuple[list[str], list[int]]:
    """Each stretch that is at least at level turned round."""
    turned: list[tuple[str, int]] = []
    pairs = zip(items, levels, strict=True)
    for is_deep, stretch in groupby(pairs, key=lambda pair: pair[1] >= level):
        in_order = list(stretch)
        turned.extend(in_order[::-1] if is_deep else in_order)
    return [item for item, _ in turned], [level for _, level in turned]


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
