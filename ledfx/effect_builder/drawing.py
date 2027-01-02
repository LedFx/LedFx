"""How each type of node draws its image.

A node that remembers something from frame to frame, such as how far its waves
have come, has it in the fields of its Drawer. Everything else is worked out
anew. What moves adds up its steps, so a speed that follows the sound changes
the speed and never makes a jump.
"""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from functools import cache, cached_property
from typing import TYPE_CHECKING, cast

import numpy as np
from numpy.typing import NDArray

from ledfx.effect_builder.beats import BeatCount
from ledfx.effect_builder.formula import Numbers
from ledfx.effect_builder.frame import (
    DARK,
    Floats,
    Grid,
    Image,
    Moment,
    look_up,
    per_channel,
    share_left,
)
from ledfx.effect_builder.letters import TALLEST, Letters, draw_letters
from ledfx.effect_builder.node_types import (
    BarsParams,
    BlendMode,
    GeneratorParams,
    GradientParams,
    LayerParams,
    NoiseParams,
    Params,
    PictureParams,
    ShapeParams,
    SolidParams,
    SparksParams,
    SpectrumParams,
    StepsParams,
    TextParams,
    WavesParams,
)
from ledfx.effect_builder.parameters import Setting
from ledfx.effect_builder.pictures import Picture

if TYPE_CHECKING:
    from pyfastnoiselite.pyfastnoiselite import FastNoiseLite

_HALF = np.float32(0.5)
_ONE = np.float32(1)
_TWO = np.float32(2)
_FULL_TURN = np.float32(2 * np.pi)
# A spark this weak is out. Without an end, its level would come to numbers so
# small that some processors take many times as long for them.
_OUT = np.float32(1 / 1024)


class Drawer(ABC):
    """One node of a running effect."""

    @abstractmethod
    def draw(
        self, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        """The node's image. images are those of its inputs, by the name of the
        input."""


def _painted(
    params: GeneratorParams, moment: Moment, color: Floats, covers: Numbers | None
) -> Image:
    """An image of color, where it covers and as bright as its setting says."""
    light = moment.per_pixel(params.brightness)
    if covers is not None:
        light = light * covers
    if light.ndim or light != _ONE:
        color = color * per_channel(light)
    return Image(color, covers)


def _fraction(numbers: Floats) -> Floats:
    return numbers - np.floor(numbers)


# ---- the generators --------------------------------------------------------


@dataclass
class SolidDrawer(Drawer):
    def draw(
        self, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        assert isinstance(params, SolidParams)
        color = moment.colors(params.color)[:1].reshape(1, 1, 3)
        return _painted(params, moment, color, None)


@dataclass
class GradientDrawer(Drawer):
    # How far the colors have moved, in whole gradients: 0 to 2, since there
    # and back takes two.
    moved: float = 0.0

    def draw(
        self, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        assert isinstance(params, GradientParams)
        self.moved = (self.moved + moment.number(params.speed) * moment.passed) % 2
        places = (
            moment.grid.along(moment.number(params.angle))
            * np.float32(moment.number(params.repeat))
            - np.float32(self.moved)
            + moment.per_pixel(params.offset)
        )
        if params.mirrored:
            places = _ONE - np.abs(_TWO * _fraction(places * _HALF) - _ONE)
        else:
            places = _fraction(places)
        color = look_up(moment.colors(params.gradient), places)
        return _painted(params, moment, color, None)


@dataclass
class StepsDrawer(Drawer):
    count: BeatCount = field(default_factory=BeatCount)
    step: int = 0
    # The color of the last frame: during a fade, one between two steps.
    shown: Floats | None = None

    def draw(
        self, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        assert isinstance(params, StepsParams)
        before = self.count.beats
        self.count.hear(moment.bar, moment.passed)
        if before is not None and self.count.beats is not None:
            stays = float(Fraction(params.beats))
            # Several steps in one frame show as the last of them.
            self.step += int(self.count.beats // stays - before // stays)
        place = np.float32((self.step % params.count + 0.5) / params.count)
        color = look_up(moment.colors(params.gradient), place)
        if self.shown is not None:
            left = np.float32(share_left(moment.passed, moment.number(params.fade_ms)))
            color = cast(Floats, color + (self.shown - color) * left)
        self.shown = color
        return _painted(params, moment, color.reshape(1, 1, 3), None)


@dataclass
class WavesDrawer(Drawer):
    moved: float = 0.0  # in whole waves, 0 to 1

    def draw(
        self, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        assert isinstance(params, WavesParams)
        self.moved = (self.moved + moment.number(params.speed) * moment.passed) % 1
        along = moment.grid.along(moment.number(params.angle))
        # From the middle, so that waves that grow do not all run to one side.
        turns = (along - _HALF) / np.float32(moment.number(params.width))
        height = _HALF + _HALF * np.cos((turns - np.float32(self.moved)) * _FULL_TURN)
        color = look_up(moment.colors(params.gradient), height)
        covers = _ONE - moment.per_pixel(params.depth) * (_ONE - height)
        return _painted(params, moment, color, cast(Numbers, covers))


@dataclass
class BarsDrawer(Drawer):
    moved: float = 0.0  # in whole bars, 0 to 1

    def draw(
        self, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        assert isinstance(params, BarsParams)
        self.moved = (self.moved + moment.number(params.speed) * moment.passed) % 1
        angle = moment.number(params.angle)
        count = moment.number(params.count)
        along = moment.grid.along(angle)
        color = look_up(moment.colors(params.gradient), along)
        covers = _bars_cover(
            _fraction(along * np.float32(count) - np.float32(self.moved)),
            fill=moment.number(params.fill),
            softness=moment.number(params.softness),
            pixel=count / moment.grid.pixels_along(angle),
        )
        return _painted(params, moment, color, covers)


def _bars_cover(places: Floats, fill: float, softness: float, pixel: float) -> Numbers:
    """How much each pixel shows of a bar that takes the first fill of its
    place. places is where in its place a pixel is, 0 to 1, and pixel how much
    of a place it takes: at the end of a bar it is lit in part, so that a meter
    moves smoothly."""
    if fill >= 1 and softness == 0:
        return _ONE
    half = fill / 2
    from_middle = np.abs(places - np.float32(half))
    from_middle = np.minimum(from_middle, _ONE - from_middle)
    return _inside(np.float32(half) - from_middle, half, softness, pixel)


def _inside(depth: Floats, size: float, softness: float, pixel: float) -> Floats:
    """How much each pixel is lit that lies depth inside the edge of a thing
    that is size from its middle to its edge."""
    pixel = max(pixel, 1e-6)
    ramp = pixel + softness * size
    # A thing smaller than a pixel can light no more of it than its own size.
    most = min(1.0, 2 * size / pixel)
    covers = (depth + np.float32(pixel / 2)) * np.float32(1 / ramp)
    return np.clip(covers, np.float32(0), np.float32(most))


@dataclass
class SparksDrawer(Drawer):
    random: np.random.Generator = field(default_factory=np.random.default_rng)
    # How bright each spark still is, and its place in the gradient.
    levels: Floats = field(default_factory=lambda: np.zeros((0, 0), np.float32))
    hues: Floats = field(default_factory=lambda: np.zeros((0, 0), np.float32))

    def draw(
        self, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        assert isinstance(params, SparksParams)
        grid = moment.grid
        cell = max(1, round(params.size * max(grid.rows, grid.columns)))
        cells = (-(-grid.rows // cell), -(-grid.columns // cell))
        if self.levels.shape != cells:
            self.levels = np.zeros(cells, np.float32)
            self.hues = np.zeros(cells, np.float32)
        self._fade(share_left(moment.passed, moment.number(params.fade_ms)))
        self._light_up(self._count_new(params, moment))
        color = look_up(moment.colors(params.gradient), self.hues)
        return _painted(
            params,
            moment,
            _enlarged(color, cell, grid),
            _enlarged(self.levels, cell, grid),
        )

    def _fade(self, share_left: float) -> None:
        self.levels = self.levels * np.float32(share_left)
        self.levels[self.levels < _OUT] = 0

    def _count_new(self, params: SparksParams, moment: Moment) -> int:
        places = self.levels.size
        chance = 1 - np.exp(-moment.number(params.rate) * moment.passed)
        count = int(self.random.binomial(places, chance))
        burst = moment.number(params.burst)
        if params.on in moment.hits and burst > 0:
            count += max(1, round(burst * places))
        return count

    def _light_up(self, count: int) -> None:
        if count:
            places = self.random.integers(self.levels.size, size=count)
            self.levels.flat[places] = 1
            self.hues.flat[places] = self.random.random(count, dtype=np.float32)


def _enlarged(cells: Floats, cell: int, grid: Grid) -> Floats:
    """Each of cells as a square of cell pixels, cut to the light."""
    if cell == 1:
        return cells
    rows = np.arange(grid.rows) // cell
    columns = np.arange(grid.columns) // cell
    return cells[rows][:, columns]


# Noise is drawn on at most this many places along each side, and enlarged. It
# is smooth, so more would not show, and at full size it costs more than all the
# other layers of an effect.
_NOISE_PLACES = 64
_NOISE_PLACES_OF_A_STRIP = 256
# Where the changes turn round, so that they stay exact in float32.
_NOISE_TURN = 4096.0


@cache
def _noise() -> "FastNoiseLite":
    # Imported here, as Windows can refuse to load this library: then LedFx starts all
    # the same, and only this type of node can't be drawn.
    from pyfastnoiselite import pyfastnoiselite

    maker = pyfastnoiselite.FastNoiseLite()
    maker.noise_type = pyfastnoiselite.NoiseType.NoiseType_OpenSimplex2
    maker.frequency = 1.0
    return maker


@dataclass
class NoiseDrawer(Drawer):
    moved: float = field(
        default_factory=lambda: float(np.random.default_rng().random())
    )

    def draw(
        self, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        assert isinstance(params, NoiseParams)
        self.moved += moment.number(params.speed) * moment.passed
        self.moved %= 2 * _NOISE_TURN
        heights = self._heights(moment.grid, moment.number(params.scale))
        gain = 0.5 + 1.5 * moment.number(params.contrast)
        places = np.clip(_HALF + heights * np.float32(gain), np.float32(0), _ONE)
        color = look_up(moment.colors(params.gradient), places)
        return _painted(params, moment, color, None)

    def _heights(self, grid: Grid, scale: float) -> Floats:
        """From -1 to 1 for each pixel."""
        most = _NOISE_PLACES_OF_A_STRIP if grid.is_strip else _NOISE_PLACES
        rows, columns = min(grid.rows, most), min(grid.columns, most)
        longest = max(grid.rows, grid.columns)
        across = np.linspace(0, scale * grid.columns / longest, columns)
        down = np.linspace(0, scale * grid.rows / longest, rows)
        places = np.empty((3, rows, columns), dtype=np.float32)
        places[0] = across
        places[1] = down[:, np.newaxis]
        places[2] = _NOISE_TURN - abs(_NOISE_TURN - self.moved)
        heights = _noise().gen_from_coords(places.reshape(3, -1)).reshape(rows, columns)
        return _stretched(_stretched(heights, grid.columns).T, grid.rows).T


def _stretched(numbers: Floats, length: int) -> Floats:
    """numbers with length columns, straight lines between the given ones."""
    count = numbers.shape[1]
    if count == length:
        return numbers
    places = np.linspace(0, count - 1, length)
    left = np.minimum(places.astype(np.intp), count - 2)
    share = (places - left).astype(np.float32)
    first = numbers[:, left]
    return cast(Floats, first + (numbers[:, left + 1] - first) * share)


@dataclass
class SpectrumDrawer(Drawer):
    levels: Floats = field(default_factory=lambda: np.zeros(0, np.float32))

    def draw(
        self, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        assert isinstance(params, SpectrumParams)
        grid = moment.grid
        columns = (grid.columns + 1) // 2 if params.mirrored else grid.columns
        self._hear(params, moment, params.bands or columns)
        count = len(self.levels)
        places = np.abs(_TWO * grid.x - _ONE) if params.mirrored else grid.x
        band = np.minimum((places * np.float32(count)).astype(np.intp), count - 1)
        levels = self.levels[band]
        color = look_up(
            moment.colors(params.gradient),
            levels if params.color_by == "level" else places,
        )
        if grid.is_strip:
            covers = levels
        else:  # a bar for each, from the bottom
            rows_below = np.arange(grid.rows - 1, -1, -1, dtype=np.float32)
            lit = levels * np.float32(grid.rows) - rows_below[:, np.newaxis]
            covers = np.clip(lit, np.float32(0), _ONE)
        return _painted(params, moment, color, covers)

    def _hear(self, params: SpectrumParams, moment: Moment, count: int) -> None:
        heard = np.clip(_as_many(moment.spectrum, count), np.float32(0), _ONE)
        if len(self.levels) != count:
            self.levels = heard
            return
        rise = share_left(moment.passed, params.rise_ms)
        fall = share_left(moment.passed, params.fall_ms)
        left = np.where(heard > self.levels, np.float32(rise), np.float32(fall))
        self.levels = cast(Floats, heard + (self.levels - heard) * left)


def _as_many(spectrum: Floats, count: int) -> Floats:
    """The spectrum in count tones. No sound is silence."""
    if not len(spectrum):
        return np.zeros(count, np.float32)
    places = np.linspace(0, len(spectrum) - 1, count)
    return np.interp(places, np.arange(len(spectrum)), spectrum).astype(np.float32)


@dataclass
class ShapeDrawer(Drawer):
    def draw(
        self, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        assert isinstance(params, ShapeParams)
        grid = moment.grid
        # Sizes are shares of the shorter side, or of the length of a strip.
        side = grid.columns if grid.is_strip else min(grid.rows, grid.columns)
        across = (grid.x - np.float32(moment.number(params.x))) * np.float32(
            grid.columns / side
        )
        down = np.zeros((1, 1), np.float32)
        if not grid.is_strip:
            down = (grid.y - np.float32(moment.number(params.y))) * np.float32(
                grid.rows / side
            )
        radius = moment.number(params.size) / 2
        thickness = moment.number(params.thickness)
        softness = moment.number(params.softness)
        pixel = 1 / side
        match params.shape:
            case "circle":
                from_middle = _distance(across, down)
            case "square":
                from_middle = np.maximum(np.abs(across), np.abs(down))
            case "diamond":
                from_middle = np.abs(across) + np.abs(down)
            case "ring":
                middle = max(0.0, radius - thickness / 2)
                from_middle = np.abs(_distance(across, down) - np.float32(middle))
                radius = thickness / 2
            case "line":
                turn = np.radians(moment.number(params.angle))
                cos, sin = np.float32(np.cos(turn)), np.float32(np.sin(turn))
                length = np.abs(down * cos - across * sin)
                ends = _inside(np.float32(radius) - length, radius, softness, pixel)
                from_middle = np.abs(across * cos + down * sin)
                radius = thickness / 2
                within = np.float32(radius) - from_middle
                covers = _inside(within, radius, softness, pixel) * ends
                return self._colored(params, moment, from_middle, radius, covers)
        covers = _inside(np.float32(radius) - from_middle, radius, softness, pixel)
        return self._colored(params, moment, from_middle, radius, covers)

    def _colored(
        self,
        params: ShapeParams,
        moment: Moment,
        from_middle: Floats,
        radius: float,
        covers: Floats,
    ) -> Image:
        places = from_middle * np.float32(1 / max(radius, 1e-6))
        color = look_up(moment.colors(params.gradient), places)
        return _painted(params, moment, color, covers)


def _distance(across: Floats, down: Floats) -> Floats:
    return np.sqrt(across * across + down * down)


# A strip shows a text as it would look on a matrix this many times as wide as
# high, each column of it as one pixel.
_STRIP_IS_WIDER = 8


@dataclass
class TextDrawer(Drawer):
    # How far the text has moved in the direction it is read in, in widths of the
    # light.
    moved: float = 0.0
    letters: Letters | None = None
    # What letters are of: the text, the font and the height.
    _letters_of: tuple[str, str, int] | None = None

    def draw(
        self, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        assert isinstance(params, TextParams)
        grid = moment.grid
        rows = max(1, grid.columns // _STRIP_IS_WIDER) if grid.is_strip else grid.rows
        height = max(1, round(params.size * rows))
        letters = self._drawn_letters(params, min(height, TALLEST))
        width = letters.covers.shape[1]
        if not width:
            return DARK
        enlarged = height / letters.covers.shape[0]
        columns = self._columns(params, moment, letters, enlarged)
        color = look_up(
            moment.colors(params.gradient),
            np.clip(columns / np.float32(width), np.float32(0), _ONE),
        )
        if grid.is_strip:
            covers = _between(letters.on_a_strip, columns, axis=1)
        else:
            covers = _between(letters.covers, columns, axis=1)
            top = moment.number(params.y) * rows - height / 2
            if isinstance(params.y, float):
                top = round(top)
            places = _places(rows, top) / np.float32(enlarged)
            covers = _between(covers, places, axis=0)
        # Two parts of a full 1 can add up to a little more.
        covers = np.minimum(covers, _ONE)
        return _painted(params, moment, color[np.newaxis], covers)

    def _drawn_letters(self, params: TextParams, height: int) -> Letters:
        letters_of = (params.text, params.font, height)
        if self.letters is None or self._letters_of != letters_of:
            self.letters = draw_letters(params.text, params.font, height)
            self._letters_of = letters_of
        return self.letters

    def _columns(
        self, params: TextParams, moment: Moment, letters: Letters, enlarged: float
    ) -> Floats:
        """For each column of the light, its place along the letters, in their own
        pixels. Below 0 and beyond their width there is nothing."""
        across = moment.grid.columns
        width = letters.covers.shape[1] * enlarged
        # Only a plain 0. A speed that follows the sound and comes to 0 stops the
        # text where it is: to its standing place it would jump.
        if params.speed == 0:
            left = moment.number(params.x) * across - width / 2
            # A text that nothing moves is sharp only on whole pixels.
            if isinstance(params.x, float):
                left = round(left)
            return _places(across, left) / np.float32(enlarged)
        # Room for the first and the last column to fade in, also with no gap.
        period = width + max(enlarged, moment.number(params.gap) * across)
        self.moved += moment.number(params.speed) * moment.passed
        self.moved %= period / across
        moved = self.moved * across
        left = across - width + moved if letters.from_the_right else -moved
        # From half a pixel of the letters before the text, where that begins.
        places = _places(across, left - enlarged / 2) % np.float32(period)
        return places / np.float32(enlarged) - _HALF


def _places(count: int, start: float) -> Floats:
    """The middles of count pixels, counted from start."""
    return np.arange(count, dtype=np.float32) + np.float32(0.5 - start)


def _between(image: NDArray[np.uint8] | Floats, places: Floats, axis: int) -> Floats:
    """The rows (axis 0) or columns (axis 1) of image at places, straight between
    the two next to each. Outside image there is no light. Bytes become 0 to 1."""
    count = image.shape[axis]
    places = np.clip(places + _HALF, np.float32(0), np.float32(count + 1))
    before = np.floor(places)
    index = before.astype(np.intp)
    share = places - before
    # How much of the one before and the one after: none of one that isn't there.
    parts = (
        (index - 1, (_ONE - share) * ((index > 0) & (index <= count))),
        (index, share * (index < count)),
    )
    unit = np.float32(1 / 255 if image.dtype == np.uint8 else 1)
    first, second = (
        np.take(image, taken, axis=axis, mode="clip")
        * np.expand_dims(part * unit, 1 - axis)
        for taken, part in parts
    )
    return first + second


@dataclass
class PictureDrawer(Drawer):
    seconds: float = 0.0  # since the first frame of one that moves
    _src: str = ""

    def draw(
        self, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        assert isinstance(params, PictureParams)
        picture = moment.pictures.get(params.image)
        if picture is None:
            return DARK
        if self._src != params.image:
            self._src, self.seconds = params.image, 0.0
        self.seconds += moment.number(params.speed) * moment.passed
        self.seconds %= picture.seconds
        across, down = self._where(params, moment, picture)
        pixels, covered = self._sampled(moment.grid, picture, across, down)
        light = moment.per_pixel(params.brightness)
        shown = pixels[..., :3]
        if covered.min() < _ONE:
            shown = shown * per_channel(covered)
        if light.ndim or light != _ONE:
            shown = shown * per_channel(light)
        return Image(shown, pixels[..., 3] * covered)

    @staticmethod
    def _where(
        params: PictureParams, moment: Moment, picture: Picture
    ) -> "tuple[_Span, _Span]":
        """The columns and the rows of the light that the picture takes. It is as wide
        as a strip, which shows the mean of each column."""
        grid = moment.grid
        across, down = grid.columns / picture.columns, grid.rows / picture.rows
        if grid.is_strip:
            down = across
        elif params.fit == "whole":
            across = down = min(across, down)
        elif params.fit == "fill":
            across = down = max(across, down)
        zoom = moment.number(params.zoom)
        return (
            _Span.around(
                params.x, moment, grid.columns, picture.columns * across * zoom
            ),
            _Span.around(params.y, moment, grid.rows, picture.rows * down * zoom),
        )

    def _sampled(
        self, grid: Grid, picture: Picture, across: "_Span", down: "_Span"
    ) -> tuple[Floats, Floats]:
        """The picture's pixels at those of the light, and how much of each pixel of
        the light it takes."""
        rows, columns = picture.sizes[0].frames.shape[1:3]
        shrunk = columns / across.length
        if not grid.is_strip:
            shrunk = min(shrunk, rows / down.length)
        size = picture.size_for(shrunk)
        number = picture.frame_at(self.seconds)
        if grid.is_strip:
            pixels = across.pick(size.on_a_strip[number][np.newaxis], axis=1)
            covered = across.covered[np.newaxis]
        else:
            # The rows first: what is cut off below and above costs nothing then.
            pixels = across.pick(down.pick(size.frames[number], axis=0), axis=1)
            covered = down.covered[:, np.newaxis] * across.covered
        # Two parts of a full 1 can add up to a little more.
        return np.minimum(pixels, _ONE, out=pixels), covered


@dataclass(frozen=True)
class _Span:
    """Where a picture is along one side of the light, in pixels of the light."""

    count: int  # the light has so many
    start: float
    length: float

    @classmethod
    def around(
        cls, middle: Setting, moment: Moment, count: int, length: float
    ) -> "_Span":
        start = moment.number(middle) * count - length / 2
        # One that nothing moves is sharp only on whole pixels.
        return cls(
            count,
            round(start) if isinstance(middle, float) else start,
            max(length, 1e-3),
        )

    @cached_property
    def covered(self) -> Floats:
        """How much of each pixel the picture takes: at its edge, a part."""
        left = np.arange(self.count, dtype=np.float32)
        end = np.minimum(left + _ONE, np.float32(self.start + self.length))
        return np.clip(end - np.maximum(left, np.float32(self.start)), 0, _ONE)

    def pick(self, image: NDArray[np.uint8] | Floats, axis: int) -> Floats:
        """The rows (axis 0) or columns (axis 1) of image, which fills the span, at
        each pixel: straight between the two next to it. Bytes become 0 to 1."""
        last = image.shape[axis] - 1
        places = _places(self.count, self.start) * np.float32((last + 1) / self.length)
        places = np.clip(places - _HALF, np.float32(0), np.float32(last))
        before = np.floor(places)
        first, share = before.astype(np.intp), places - before
        unit = np.float32(1 / 255 if image.dtype == np.uint8 else 1)
        shape = (-1, 1, 1) if axis == 0 else (1, -1, 1)
        picked = cast(
            Floats,
            image.take(first, axis=axis) * ((_ONE - share) * unit).reshape(shape),
        )
        if share.any():
            after = np.minimum(first + 1, last)
            picked += image.take(after, axis=axis) * (share * unit).reshape(shape)
        return picked


# ---- the layer -------------------------------------------------------------


@dataclass
class LayerDrawer(Drawer):
    def draw(
        self, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        assert isinstance(params, LayerParams)
        below = images.get("below")
        if params.hidden:
            return below or DARK
        strength = moment.per_pixel(params.opacity)
        mask = images.get("mask")
        if mask is not None:
            shown = mask.strength
            if params.mask_cutoff < 1:
                shown = _cut_off(shown, params.mask_cutoff)
            strength = strength * (_ONE - shown if params.invert_mask else shown)
        return _laid_over(below, images["image"], cast(Numbers, strength), params.mode)


def _cut_off(strength: Numbers, cutoff: float) -> Numbers:
    """Fully on or off. It counts in the 255 steps of the lights, as a Blender does."""
    darkest_step = int(255 * (1 - cutoff))
    return (strength * 255 > darkest_step + 0.5).astype(np.float32)


def _laid_over(
    below: Image | None, image: Image, strength: Numbers, mode: BlendMode
) -> Image:
    """image over below, strength of it. With nothing below, there is nothing to
    mix with, and it shows as it is."""
    whole = strength.ndim == 0 and strength == _ONE
    color = image.color if whole else image.color * per_channel(strength)
    covers = strength if image.covers is None else strength * image.covers
    if below is None:
        nothing_shows_through = whole and image.covers is None
        return Image(color, None if nothing_shows_through else covers)
    under = below.color
    match mode:
        case "normal":
            mixed = under * per_channel(_ONE - covers) + color
        case "add":
            mixed = np.minimum(under + color, _ONE)
        case "screen":
            mixed = under + color - under * color
        case "lighten":
            mixed = np.maximum(under, color)
        case "multiply":
            mixed = under * (per_channel(_ONE - covers) + color)
    mixed = cast(Floats, mixed)
    if below.covers is None:
        return Image(mixed)
    if mode == "add":  # both keep their light, so they cover as much as both do
        return Image(mixed, np.minimum(below.covers + covers, _ONE))
    return Image(mixed, cast(Numbers, below.covers + covers * (_ONE - below.covers)))


DRAWERS: Mapping[str, type[Drawer]] = {
    "solid": SolidDrawer,
    "gradient": GradientDrawer,
    "steps": StepsDrawer,
    "waves": WavesDrawer,
    "bars": BarsDrawer,
    "sparks": SparksDrawer,
    "noise": NoiseDrawer,
    "spectrum": SpectrumDrawer,
    "shape": ShapeDrawer,
    "text": TextDrawer,
    "picture": PictureDrawer,
    "layer": LayerDrawer,
}
