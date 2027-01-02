import itertools
import logging
import math
import time
from typing import TYPE_CHECKING, Annotated, ClassVar, Literal

import numpy as np
import numpy.typing as npt
from pydantic import Field
from typing_extensions import override

from ledfx.color import RGB, parse_color, parse_gradient
from ledfx.color import Gradient as ParsedGradient
from ledfx.configuration.fields import CoercedFloat, Gradient, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import Effect
from ledfx.effects.modulate import ModulateEffect
from ledfx.effects.temporal import TemporalEffect

if TYPE_CHECKING:
    from ledfx.effects.audio import AudioAnalysisSource

_LOGGER = logging.getLogger(__name__)


def stops_from_0_to_1(gradient: ParsedGradient) -> list[tuple[RGB, float]]:
    """The gradient's color stops from 0 to 1, where the curve is drawn: one at
    each end, and those between.
    CSS allows stops outside 0-100%: they shape the part that shows, so one
    outside gives way to the color the gradient has at that end. Of several
    stops at one end, only the innermost shows."""
    stops = list(gradient.colors)
    if not all(math.isfinite(position) for _, position in stops):
        # Nowhere to place it, and nothing to sample: drawn as before. The
        # settings of an effect can hold one.
        return stops
    at_start = [color for color, position in stops if position == 0.0]
    at_end = [color for color, position in stops if position == 1.0]
    start = at_start[-1] if at_start else parse_color(gradient.sample(0.0))
    end = at_end[0] if at_end else parse_color(gradient.sample(1.0))
    inside = [(color, position) for color, position in stops if 0.0 < position < 1.0]
    return [(start, 0.0), *inside, (end, 1.0)]


def indices_of(points: npt.ArrayLike, count: int) -> npt.NDArray[np.int_]:
    """Where points from 0 to 1 are in a gradient of count colors; one beyond an end
    is at that end."""
    return ((count - 1) * np.clip(points, 0, 1)).astype(int)


# After this long without a block of audio, the last bass level says nothing
# about now.
LOWS_VALID_SECONDS = 1.0

# A light with fewer LEDs takes as long for the gradient as one with this many.
FEWEST_LEDS_FOR_SPEED = 50


@Effect.no_registration
class GradientEffect(Effect):
    """
    Simple effect base class that supplies gradient functionality. This
    is intended for effect which instead of outputing exact colors output
    colors based upon some configured color pallet.
    """

    class Config(Effect.Config):
        gradient_source: Annotated[
            Literal["auto", "manual", "album"],
            InForms(
                title="When a track with a cover plays",
                help="LedFx needs to know what's playing.",
                labels={
                    "auto": "As set for now playing",
                    "manual": "Keep this gradient",
                    "album": "Take the colors of the cover",
                },
                advanced=True,
            ),
        ] = Field(
            "auto",
            description="Follow global Now Playing settings, use the saved gradient, or follow album art",
        )
        gradient: Annotated[
            Gradient, InForms(help="The colors that the effect uses.")
        ] = Field(
            "linear-gradient(90deg, rgb(255, 0, 0) 0%, rgb(255, 120, 0) 14%, rgb(255, 200, 0) 28%, rgb(0, 255, 0) 42%, rgb(0, 199, 140) 56%, rgb(0, 0, 255) 70%, rgb(128, 0, 128) 84%, rgb(255, 0, 178) 98%)",
            description="Color gradient to display",
        )
        gradient_roll: Annotated[
            CoercedFloat,
            InForms(
                title="Color speed",
                help="How fast the colors of the gradient move along. At 0 they stay "
                "in place.",
            ),
        ] = Field(0, description="Amount to shift the gradient", ge=0, le=10)
        gradient_roll_bass: Annotated[
            CoercedFloat,
            InForms(
                title="Extra color speed with the bass",
                help="How much faster the colors move while the bass is loud: at 1 "
                "up to twice as fast. Only while Color speed is above 0.",
                advanced=True,
            ),
        ] = Field(
            0,
            description="How much faster the gradient rolls while the bass is loud: at 1 up to twice as fast. Needs Gradient roll above 0",
            ge=0,
            le=10,
        )

    config = TypedConfig(Config)

    _gradient_curve: npt.NDArray[np.float64] | None = None
    _curve_source: str | None = None
    # The curve in whole numbers, one row a color, and the curve it was made from:
    # each change of the gradient makes a new one.
    _rgb_table: npt.NDArray[np.uint8] | None = None
    _rgb_table_of: npt.NDArray[np.float64] | None = None
    _gradient_roll_counter: float = 0
    # How loud the lows last were, 0 to 1, and when that was (time.monotonic).
    # Read only while gradient_roll_bass uses it.
    _gradient_roll_lows: float = 0
    _gradient_roll_lows_at: float = 0
    _gradient_override: str | None = None  # venue color override

    def _ease(self, chunk_len, start_val, end_val, slope=1.5):
        x = np.linspace(0, 1, chunk_len)
        diff = end_val - start_val
        pow_x = np.power(x, slope)
        return diff * pow_x / (pow_x + np.power(1 - x, slope)) + start_val

    def _generate_gradient_curve(
        self, gradient, gradient_length
    ) -> npt.NDArray[np.float64]:
        _LOGGER.debug("Generating new gradient curve: %s", gradient)

        try:
            gradient = parse_gradient(gradient)
        except ValueError:
            gradient = RGB(0, 0, 0)

        if isinstance(gradient, RGB):
            return np.tile(gradient, (gradient_length, 1)).astype(float).T

        gradient_colors = stops_from_0_to_1(gradient)

        # fill in start and end colors if not explicitly given
        if gradient_colors[0][1] != 0.0:
            gradient_colors.insert(0, (gradient_colors[0][0], 0.0))

        if gradient_colors[-1][1] != 1.0:
            gradient_colors.insert(-1, (gradient_colors[-1][0], 1.0))

        # split colors and splits into two separate groups
        gradient_colors, gradient_splits = zip(*gradient_colors)

        # turn splits into real indexes to split array
        gradient_splits = [
            int(gradient_length * position)
            for position in gradient_splits
            if 0 < position < 1
        ]
        # pair colors (1,2), (2,3), (3,4) for color transition of each segment
        gradient_colors_paired = itertools.pairwise(gradient_colors)

        # create gradient array and split it up into the segments
        gradient = np.zeros((gradient_length, 3)).astype(float)
        gradient_segments = np.split(gradient, gradient_splits, axis=0)

        for (color_1, color_2), segment in zip(
            gradient_colors_paired, gradient_segments
        ):
            segment_len = len(segment)
            segment[:, 0] = self._ease(segment_len, color_1[0], color_2[0])
            segment[:, 1] = self._ease(segment_len, color_1[1], color_2[1])
            segment[:, 2] = self._ease(segment_len, color_1[2], color_2[2])

        return gradient.T

    @property
    def gradient_pixel_count(self):
        """Returns the number of pixels for the gradient"""
        return max(self.pixel_count, 256)

    def _current_curve(self) -> npt.NDArray[np.float64]:
        """The gradient's colors, made again if need be. Draw with what this returns:
        a change of the settings can clear _gradient_curve at any time, also while a
        step of a TemporalEffect runs."""
        # Album mode is a live overlay. Never write the cover into the saved
        # gradient: it doubles as the fallback while artwork is unavailable.
        source = self.config.gradient
        # Auto already receives global writes on artwork changes. Overlaying
        # them again here would hide later picks from older clients.
        if self.config.gradient_source == "album":
            service = getattr(self._ledfx, "now_playing", None)
            if service is not None and service.album_gradient_enabled() is True:
                source = service.get_current().current_gradient or source
        if self._gradient_override is not None:  # a venue's pad beats all
            source = self._gradient_override
        curve = self._gradient_curve
        if (
            curve is None  # Uninitialized gradient
            or self._curve_source != source
            or len(curve[0]) != self.gradient_pixel_count  # Incorrect size
        ):
            curve = self._generate_gradient_curve(source, self.gradient_pixel_count)
            self._gradient_curve = curve
            self._curve_source = source
        return curve

    def set_gradient_override(self, gradient_str: str):
        """Inject a temporary gradient override; the effect continues animating."""
        with self.lock:
            self._gradient_override = gradient_str
            self._gradient_curve = None  # force rebuild on next frame

    def clear_gradient_override(self):
        """Restore the original gradient from config."""
        with self.lock:
            self._gradient_override = None
            self._gradient_curve = None  # force rebuild from config on next frame

    @override
    def follow_audio(self, audio: "AudioAnalysisSource") -> None:
        if self.config.gradient_roll_bass > 0 and self.config.gradient_roll > 0:
            self._gradient_roll_lows = audio.lows_power()
            self._gradient_roll_lows_at = time.monotonic()

    def _roll_speed(self) -> float:
        """gradient_roll, sped up by the bass while blocks of audio arrive."""
        speed = self.config.gradient_roll
        if (
            self.config.gradient_roll_bass > 0
            and time.monotonic() - self._gradient_roll_lows_at <= LOWS_VALID_SECONDS
        ):
            speed *= 1 + self.config.gradient_roll_bass * self._gradient_roll_lows
        return speed

    def _steps_per_gradient(self) -> int:
        """How many steps at a speed of 1 take the gradient through: one for each
        pixel. The light's own LEDs decide whether it is a small one, as grouping
        can leave a long light with few pixels to draw."""
        virtual = self._virtual
        if virtual is not None and virtual.pixel_count < FEWEST_LEDS_FOR_SPEED:
            return FEWEST_LEDS_FOR_SPEED
        return self.pixel_count

    def roll_gradient(self):
        if self.config.gradient_roll == 0:
            return

        curve = self._current_curve()

        increment = (
            self._roll_speed() / self._steps_per_gradient() * self.gradient_pixel_count
        )
        increment *= self.steps_passed
        self._gradient_roll_counter += increment

        if self._gradient_roll_counter >= 1.0:
            pixels_to_roll = np.floor(self._gradient_roll_counter)
            self._gradient_roll_counter -= pixels_to_roll

            self._gradient_curve = np.roll(curve, int(pixels_to_roll), axis=1)

    def _get_gradient_colors(self, points: npt.ArrayLike) -> npt.NDArray[np.float64]:
        curve = self._current_curve()
        indices = indices_of(points, self.gradient_pixel_count)

        # Gather contiguous RGB triples, retaining the channel-first API.
        return np.moveaxis(np.take(curve.T, indices, axis=0), -1, 0)

    def get_gradient_color(self, point):
        return self._get_gradient_colors(point)

    def get_gradient_color_vectorized2d(self, points):
        colors = self._get_gradient_colors(points)

        # Transpose and reshape to get the correct shape (height, width, color_channels)
        return colors.transpose(1, 2, 0)

    def get_gradient_rgb2d(
        self, points: npt.NDArray[np.floating]
    ) -> npt.NDArray[np.uint8]:
        """get_gradient_color_vectorized2d(points).astype(np.uint8), but faster: the
        gradient has as many colors as the matrix has LEDs, and in whole numbers
        that is an eighth of the memory to look them up in."""
        curve = self._current_curve()
        if self._rgb_table is None or self._rgb_table_of is not curve:
            self._rgb_table = curve.T.astype(np.uint8, order="C")
            self._rgb_table_of = curve
        return np.take(
            self._rgb_table, indices_of(points, self.gradient_pixel_count), axis=0
        )

    def get_gradient_color_vectorized1d(self, points):
        colors = self._get_gradient_colors(points)

        # Transpose and reshape to get the correct shape (length, color_channels)
        return colors.transpose(1, 0)

    def get_gradient(self) -> npt.NDArray[np.float64]:
        # For a single pixel, take the first value from the gradient
        if self.pixel_count == 1:
            return self._get_gradient_colors([0])

        # For low pixel counts, downsample the gradient
        if self.pixel_count < self.gradient_pixel_count:
            points = np.arange(self.pixel_count) / (self.pixel_count - 1)
            return self._get_gradient_colors(points)

        # For large pixel counts, the gradient corresponds to the number of pixels
        return self._current_curve()

    def config_updated(self, config):
        super().config_updated(config)
        if self.config.gradient_roll == 0:
            self._gradient_curve = None  # one that has moved stands as it is set
        # Else it goes on from where it is. _current_curve sees another gradient.

    def apply_gradient(self, y):
        output = self.get_gradient() * y
        # Apply and roll the gradient if necessary
        self.roll_gradient()

        return output.T


class TemporalGradientEffect(TemporalEffect, GradientEffect, ModulateEffect):
    """
    A simple effect that just applies a gradient to the channel. This
    is essentially just the temporal exposure of gradients.
    """

    class Config(TemporalEffect.Config, GradientEffect.Config, ModulateEffect.Config):
        speed: Annotated[
            CoercedFloat,
            InForms(
                help="How fast the colors and the brightness move. It has no effect "
                "while Color speed is 0 and Moving brightness is off."
            ),
        ] = Field(1.0, description="Speed of the effect", ge=0.1, le=10)

    config = TypedConfig(Config)

    NAME = "Gradient"
    CATEGORY = "Non-Reactive"
    SUMMARY = (
        "The colors of a gradient along the light, still or moving, whatever "
        "the music does."
    )
    SEARCH_WORDS = ("blend", "rainbow", "static", "background", "mood")
    HIDDEN_KEYS: ClassVar[list[str]] = ["gradient_roll_bass"]

    def on_activate(self, pixel_count):
        pass

    def effect_loop(self):
        # TODO: Could add some cool effects like twinkle or sin modulation
        # of the gradient.
        # kinda done
        pixels = self.apply_gradient(1)
        self.pixels = self.modulate(pixels)
