import logging
import random
from typing import Annotated

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from pydantic import Field

from ledfx.configuration.fields import CoercedFloat, CoercedInt, Gradient, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.settings import BeatFade
from ledfx.effects.twod import Twod

_LOGGER = logging.getLogger(__name__)


# The columns of DigitalRain2d.lines, a row for each line: how far across and down the
# matrix its head is (0 to 1), its speed (1 is the fastest), a number of its own from 0
# to 1 (for when in the beat its head is bright, and which sound pushes it), and the
# red, green and blue of its tail.
ACROSS, DOWN, SPEED, OFFSET = range(4)
COLOR = slice(4, 7)


class DigitalRain2d(Twod, GradientEffect):
    NAME = "Digital Rain"
    CATEGORY = "Matrix"
    SUMMARY = "Lines of code that fall down the matrix, faster with the music."
    SEARCH_WORDS = ("film", "movie", "letters", "green", "hacker")
    # add keys you want hidden or in advanced here
    HIDDEN_KEYS = Twod.HIDDEN_KEYS + ["gradient_roll", "gradient_roll_bass"]
    ADVANCED_KEYS = Twod.ADVANCED_KEYS + ["tail_segments", "impulse_decay"]

    class Config(Twod.Config, GradientEffect.Config):
        gradient: Annotated[
            Gradient,
            InForms(help="The colors of the lines. Each line has one of them."),
        ] = Field(
            "linear-gradient(90deg, rgb(0, 199, 140) 0%, rgb(0, 255, 50) 100%)",
            description="Color gradient to display",
        )
        count: Annotated[
            CoercedFloat,
            InForms(
                title="Lines",
                help="How many lines there can be at the same time, for each LED "
                "across the matrix: at 1.9, nearly two.",
            ),
        ] = Field(
            1.9,
            description="Number of code lines in the matrix as a multiplier of matrix pixel width",
            ge=0.01,
            le=4.0,
        )
        add_speed: Annotated[
            CoercedFloat,
            InForms(
                title="New lines per second", help="Higher fills the matrix sooner."
            ),
        ] = Field(
            30.0, description="Number of code lines to add per second", ge=0.1, le=30.0
        )
        width: Annotated[
            CoercedInt,
            InForms(
                title="Width of a line",
                help="How much of the matrix one line takes from left to right. It is "
                "one LED at least.",
                percent_of=100,
            ),
        ] = Field(1, description="Width of code lines as % of matrix", ge=1, le=30)
        run_seconds: Annotated[
            CoercedFloat,
            InForms(
                help="How long the fastest lines take from top to bottom when there "
                "is no sound."
            ),
        ] = Field(
            2.0,
            description="Minimum number of seconds for a code line to run from top to bottom",
            ge=1,
            le=10.0,
        )
        tail: Annotated[
            CoercedInt,
            InForms(
                title="Length of the tail",
                help="How much of the matrix the tail of a line covers from top to "
                "bottom.",
                percent_of=100,
            ),
        ] = Field(
            67, description="Code line tail length as a % of the matrix", ge=1, le=100
        )
        tail_segments: Annotated[
            CoercedInt,
            InForms(
                title="Steps in the tail",
                help="In how many steps the tail gets darker. More is smoother.",
            ),
        ] = Field(10, description="Number of tail segments", ge=2, le=30)
        impulse_decay: BeatFade = Field(
            0.01,
            description="Decay filter applied to the impulse for development",
            ge=0.01,
            le=0.3,
        )
        multiplier: Annotated[
            CoercedFloat,
            InForms(
                title="Reactivity",
                help="How much faster the lines fall the louder the sound is. At 0 "
                "the sound changes nothing.",
            ),
        ] = Field(
            10, description="audio injection multiplier, 0 is none", ge=0.0, le=10
        )

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)
        self.bar = 0
        self.lines = np.empty((0, 7))
        self.beat_osc = 0.0
        self.impulse = [0.0, 0.0, 0.0]

    def config_updated(self, config):
        super().config_updated(config)
        # copy over your configs here into variables
        self.add_speed = self.config.add_speed
        self.last_added = 0.0
        self.width = self.config.width
        self.run_seconds = self.config.run_seconds
        self.tail = self.config.tail / 100.0
        self.multiplier = self.config.multiplier

        self.lows_impulse_filter = self.create_filter(
            alpha_decay=self.config.impulse_decay, alpha_rise=0.99
        )

        self.mids_impulse_filter = self.create_filter(
            alpha_decay=self.config.impulse_decay, alpha_rise=0.99
        )

        self.high_impulse_filter = self.create_filter(
            alpha_decay=self.config.impulse_decay, alpha_rise=0.99
        )

        self.lows_impulse = 0
        self.mids_impulse = 0
        self.high_impulse = 0

    def do_once(self):
        super().do_once()
        self.count = max(1, int(self.config.count * self.r_width))
        # Pre-calculate fade multipliers for line tail segments based on config
        num_segments = max(2, self.config.tail_segments)
        self.fade_multipliers = np.array(
            [1.0 - i / (num_segments - 1) for i in range(num_segments)]
        )

        # Pre-calculate line geometry based on current dimensions
        self.line_width = max(1, int(self.r_width * (self.config.width / 100.0)))
        tail_length = int(self.r_height * (self.config.tail / 100.0))
        self.tail_pixels = tail_length - self.line_width

        # Calculate segment size for tail rendering (guard against degenerate geometry)
        self.segment = max(0, self.tail_pixels) / num_segments
        self._make_shapes()
        # The picture, each LED as one number of 32 bits. LEDs beside the matrix go
        # into the row after the last.
        self._leds = np.empty((self.r_height + 1, self.r_width), np.uint32)

    def _make_shapes(self) -> None:
        """Work out once what a line looks like. Only its top row depends on where its
        head is: a step is cut towards 0 there, so one from above the matrix can still
        reach it.

        _steps: which step of the tail is 0, 1, 2... LEDs above the head. The number
        after the last step stands for the head.
        The others have a place for each row of the head. From as many rows on as a
        line is long, all is as in the last place.
        _lengths: how many LEDs of the line are on the matrix.
        _top_steps: the step in the top row, if the line reaches it.
        _dots: the step of the single LED in the top row of a wide line, or -1."""
        head = len(self.fade_multipliers)
        above_head = self.line_width - 1
        longest = above_head + int(np.ceil(self.segment * head)) + 2
        y = np.arange(longest + 1)  # the row of the head
        self._steps = np.full(longest, head)
        self._lengths = np.minimum(y, above_head) + 1
        self._top_steps = np.full(len(y), head)
        self._dots = np.full(len(y), -1)
        if self.segment == 0:
            return
        for i in range(head):
            start = np.trunc(y - above_head - self.segment * i).astype(int)
            end = np.trunc(start - self.segment).astype(int)
            # A step without length is one LED, however wide the line is.
            is_dot = (start == end) & (self.line_width > 1)
            self._dots[is_dot & (start == 0)] = i
            self._top_steps[~is_dot & (end <= 0) & (start >= 0)] = i
            length = np.where(is_dot | (start < 0), 0, y - np.maximum(end, 0) + 1)
            np.maximum(self._lengths, length, out=self._lengths)
            if not is_dot[-1]:
                self._steps[longest - start[-1] : longest - end[-1] + 1] = i
        # The head covers the tail.
        for table, covered in (
            (self._steps, head),
            (self._top_steps, head),
            (self._dots, -1),
        ):
            table[: self.line_width] = covered

    def audio_data_updated(self, data):
        # Grab your audio input here, such as bar oscillator
        self.beat_osc = data.beat_oscillator()

        self.lows_impulse = self.lows_impulse_filter.update(
            data.lows_power(filtered=False) * self.multiplier
        )
        self.mids_impulse = self.mids_impulse_filter.update(
            data.mids_power(filtered=False) * self.multiplier
        )
        self.high_impulse = self.high_impulse_filter.update(
            data.high_power(filtered=False) * self.multiplier
        )
        self.impulse = [
            self.lows_impulse,
            self.mids_impulse,
            self.high_impulse,
        ]

    def add_line(self):
        ###
        # Add a new code line to the matrix
        # let off screen deal with line removal
        ###

        if len(self.lines) < self.count:
            offset = random.random()
            color = self.get_gradient_color(offset)
            line = [random.random(), 0.0, 0.1 + offset * 0.9, offset, *color]
            self.lines = np.vstack([self.lines, line])

    def draw(self):
        if self.test:
            self.draw_test(self.m_draw)

        self.last_added += self.passed
        while self.last_added >= 1.0 / self.add_speed:
            self.last_added -= 1.0 / self.add_speed
            self.add_line()

        # Move the lines, and drop those that have left the matrix with their tail
        lines = self.lines
        impulse = np.array(self.impulse)[(lines[:, OFFSET] * 3).astype(int)]
        lines[:, DOWN] += (
            self.passed / self.run_seconds * (1 + impulse) * lines[:, SPEED]
        )
        self.lines = lines[lines[:, DOWN] <= 1 + self.tail]

        if len(self.lines):
            self._draw_lines()

    def _draw_lines(self) -> None:
        """All lines in a few calls: Pillow would need one for each step of each tail,
        some 2,000 on a matrix of 128x128."""
        width, height = self.matrix.size
        leds = self._leds
        leds.fill(0)
        if self.matrix.getbbox():  # a background color, or the test picture
            shown = np.asarray(self.matrix.convert("RGBX"))
            leds[:height] = shown.view(np.uint32)[:, :, 0]

        x = (self.lines[:, ACROSS] * width).astype(int)
        y = (self.lines[:, DOWN] * height).astype(int)
        colors_of = self._colors_of_steps()
        colors = colors_of[:, self._steps]
        place = np.minimum(y, len(self._lengths) - 1)
        lengths = self._lengths[place]
        at_top = np.flatnonzero(lengths > y)
        colors[at_top, y[at_top]] = colors_of[at_top, self._top_steps[y[at_top]]]
        if self.line_width == 1:
            above = np.arange(colors.shape[1])
            rows = y[:, None] - above
            outside = (above >= lengths[:, None]) | (rows >= height)
            places = np.where(outside, height * width, rows * width + x[:, None])
            # Of several lines on an LED, the last one stays.
            leds.reshape(-1)[places.reshape(-1)] = colors.reshape(-1)
        else:
            lefts = x - self.line_width // 2
            tops = y - lengths + 1
            dots = self._dots[place]
            for i, (left, top) in enumerate(zip(lefts, tops, strict=True)):
                part = leds[top : y[i] + 1, max(left, 0) : left + self.line_width]
                part[:] = colors[i, lengths[i] - 1 :: -1, None][: len(part)]
                if dots[i] >= 0:
                    leds[0, x[i]] = colors_of[i, dots[i]]

        self.matrix = Image.frombytes(
            "RGB", (width, height), leds[:height], "raw", "RGBX"
        )

    def _colors_of_steps(self) -> NDArray[np.uint32]:
        """The color of each step of the tail and then of the head, in a row for each
        line."""
        beat = self.beat_osc + self.lines[:, OFFSET]
        beat -= np.floor(beat)
        head = len(self.fade_multipliers)
        colors = np.zeros((len(self.lines), head + 1, 4), np.uint8)
        colors[:, :head, :3] = (
            self.lines[:, None, COLOR] * self.fade_multipliers[:, None]
        )
        # The head is white, and brighter with the beat.
        colors[:, head, :3] = (255 * (0.5 + beat * 0.5))[:, None]
        return colors.view(np.uint32)[:, :, 0]
