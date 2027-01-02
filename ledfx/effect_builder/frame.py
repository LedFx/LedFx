"""What the nodes draw on and with: the grid of pixels, the image a node makes,
and what a node knows of the present frame.

Colors are float32 from 0 to 1. An array can be smaller than the light where
numpy broadcasts it: a gradient that runs across a matrix is one row.
"""

import math
from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
from typing import TYPE_CHECKING, cast

import numpy as np
from numpy.typing import NDArray
from PIL import Image as PilImage
from typing_extensions import override

from ledfx.color import RGB, parse_gradient
from ledfx.effect_builder.formula import Numbers
from ledfx.effect_builder.parameters import Setting
from ledfx.effect_builder.sources import SourceName

if TYPE_CHECKING:
    from ledfx.effect_builder.pictures import Pictures

Floats = NDArray[np.float32]

TABLE_SIZE = 1024
# exp(-3) is 0.05: after its time, 95 % of a change is done.
_TIMES_TO_95_PERCENT = 3.0


@dataclass(frozen=True)
class Grid:
    """The pixels of a light: rows from top to bottom, columns from left to
    right. A strip is one row."""

    rows: int
    columns: int

    @cached_property
    def x(self) -> Floats:
        """The middle of each column, from 0 to 1."""
        return _middles(self.columns).reshape(1, self.columns)

    @cached_property
    def y(self) -> Floats:
        """The middle of each row, from 0 to 1."""
        return _middles(self.rows).reshape(self.rows, 1)

    def halved(self) -> "Grid":
        """Half the rows and half the columns, rounded up."""
        return Grid(-(-self.rows // 2), -(-self.columns // 2))

    @property
    def is_strip(self) -> bool:
        return self.rows == 1

    def along(self, angle: float) -> Floats:
        """How far each pixel is along a line at angle (in degrees: 0 to the
        right, 90 down) that crosses the whole light, from 0 to 1. A strip has
        one direction only."""
        if self.is_strip or angle % 360 == 0:
            return self.x
        if angle % 360 == 90:
            return self.y
        across = np.cos(np.radians(angle)) * self.columns
        down = np.sin(np.radians(angle)) * self.rows
        length = abs(across) + abs(down)
        half = np.float32(0.5)
        return cast(
            Floats,
            (self.x - half) * np.float32(across / length)
            + (self.y - half) * np.float32(down / length)
            + half,
        )

    def pixels_along(self, angle: float) -> float:
        """How many pixels long the line of along() is."""
        if self.is_strip:
            return self.columns
        turn = np.radians(angle)
        return float(abs(np.cos(turn)) * self.columns + abs(np.sin(turn)) * self.rows)


def _middles(count: int) -> Floats:
    return (np.arange(count, dtype=np.float32) + np.float32(0.5)) / np.float32(count)


@dataclass(frozen=True)
class Image:
    """What a node draws. No node changes the image of another."""

    # Rows, columns, and red, green and blue. Already dimmed by covers: a pixel
    # that covers nothing is black, and none is brighter than it covers. Laid
    # over another image it would get brighter than 1 otherwise.
    color: Floats
    # How much each pixel hides what is below. None: all of it.
    covers: Numbers | None = None

    @cached_property
    def strength(self) -> Floats:
        """The brightest channel of each pixel: what it is as a mask."""
        color = self.color
        return np.maximum(np.maximum(color[..., 0], color[..., 1]), color[..., 2])


class EffectImage(Image):
    """What an effect of LedFx shows. As a mask its brightness counts, as in a Blender:
    a pure blue one is nearly dark."""

    @cached_property
    @override
    def strength(self) -> Floats:
        # In Pillow's whole numbers, so that it cuts off where a Blender does.
        whole = np.rint(self.color * np.float32(255)).astype(np.uint8)
        brightness = np.asarray(PilImage.fromarray(whole).convert("L"))
        return np.multiply(brightness, np.float32(1 / 255), dtype=np.float32)


DARK = Image(np.zeros((1, 1, 3), dtype=np.float32), np.float32(0))


def per_channel(numbers: Numbers) -> Floats:
    """numbers as a factor for a color: the same for red, green and blue."""
    return np.expand_dims(numbers, -1)


def share_left(passed: float, time_ms: float) -> float:
    """How much is left after passed seconds of what takes time_ms to go."""
    if time_ms <= 0:
        return 0.0
    return math.exp(-_TIMES_TO_95_PERCENT * passed * 1000 / time_ms)


@lru_cache(maxsize=256)
def color_table(gradient: str) -> Floats:
    """The colors of a gradient, or of one color, in even steps, as CSS draws
    them. Shared, so read only."""
    parsed = parse_gradient(gradient)
    if isinstance(parsed, RGB):
        table = np.tile(np.array(parsed, dtype=np.float32), (TABLE_SIZE, 1))
    else:
        colors = np.array([color[:3] for color, _place in parsed.colors], dtype=float)
        places = [place for _color, place in parsed.colors]
        steps = np.linspace(0, 1, TABLE_SIZE)
        channels = [np.interp(steps, places, colors[:, i]) for i in range(3)]
        table = np.stack(channels, axis=1).astype(np.float32)
    table = np.clip(table / np.float32(255), 0, 1)
    table.flags.writeable = False
    return table


def look_up(table: Floats, places: Numbers) -> Floats:
    """The colors at places, from 0 to 1, in a color_table."""
    steps = (places * np.float32(TABLE_SIZE)).astype(np.intp)
    return np.take(table, steps, axis=0, mode="clip")


@dataclass(frozen=True)
class Moment:
    """What a node knows of the present frame."""

    grid: Grid
    # Seconds since the frame before.
    passed: float
    # The hits that came since the frame before.
    hits: AbstractSet[SourceName]
    # How loud each tone is, from low to high, about 0 to 1. Not to be changed.
    spectrum: Floats
    # Each setting that is no plain value, worked out, by its id().
    worked_out: Mapping[int, Numbers]
    # The value of each palette id that the effect uses.
    palette: Mapping[str, str]
    # The pictures that are there by now, by src.
    pictures: "Pictures" = field(default_factory=dict)
    # Where the music is in its bar of four beats, 0 to 1. None: no beat is heard,
    # or no node asks for it.
    bar: float | None = None

    def number(self, setting: Setting) -> float:
        """A setting that is one number for the whole light."""
        return float(self.per_pixel(setting))

    def per_pixel(self, setting: Setting) -> Numbers:
        """A setting that can differ from pixel to pixel."""
        if isinstance(setting, float):
            return np.float32(setting)
        return self.worked_out[id(setting)]

    def colors(self, value: str) -> Floats:
        """The color_table of a color or gradient setting."""
        return color_table(self.palette.get(value, value))
