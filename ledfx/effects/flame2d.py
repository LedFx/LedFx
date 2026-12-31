import logging
from typing import Annotated

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from pydantic import Field

from ledfx.color import (
    hsv_to_rgb_vect,
    parse_color,
    rgb_to_hsv_vect,
)
from ledfx.configuration.fields import CoercedFloat, CoercedInt, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.settings import BassColor, HighsColor, MidsColor
from ledfx.effects.twod import Twod

_LOGGER = logging.getLogger(__name__)

# ---- Tunables ---------------------------------------------------------------
# The most particles that each of the three colors has at a time
MOST_PARTICLES = 4096
# Resolution-aware spawn scaling. 64x64 is the baseline:
#   DENSITY_EXPONENT = 0.0 -> no scaling (original behavior)
#   DENSITY_EXPONENT = 1.0 -> linear with height (per-pixel-ish density)
DENSITY_EXPONENT = 0.5
# Top-edge randomisation: particles get a personal cutoff up to this fraction of height.
# This breaks the perfectly flat top edge without extra allocations.
TOP_TRIM_FRAC = 0.40
INV_TWOPI = 1.0 / (2.0 * np.pi)

# Particle dynamics / visuals
MIN_VELOCITY_OFFSET = 0.5
MAX_VELOCITY_OFFSET = 1.2
MIN_LIFESPAN = 2.0
MAX_LIFESPAN = 4.0
WOBBLE_RATIO = 0.05
SPAWN_MODIFIER = 4.0
# In how many steps a particle changes its color over its life
SHADES = 2048

# The rows of Flame2d.particles: what is known of each particle. GROUP says which of
# the three colors it has: 0 for the lows, 1 for the mids, 2 for the highs.
X, Y, AGE, LIFESPAN, VELOCITY_Y, SIZE, WOBBLE_PHASE, GROUP = range(8)


def box_blur(
    planes: NDArray[np.float32], radius: int, axis: int
) -> NDArray[np.float32]:
    """Each LED as the mean of 2 * radius LEDs along an axis, from radius - 1 before it
    to radius after it. Beyond the edges, the LED at the edge goes on."""
    lines = np.moveaxis(planes, axis, 0)
    count = len(lines)
    wide = np.concatenate([lines[:1]] * radius + [lines] + [lines[-1:]] * radius)
    total = wide[1 : count + 1] + wide[2 : count + 2]
    for first in range(3, 2 * radius + 1):
        total += wide[first : first + count]
    total /= 2 * radius
    return np.moveaxis(total, 0, axis)


class Flame2d(Twod):
    """
    A 2D flame effect for LED matrices with audio-reactive wobble.

    Performance notes:
    - All particles are in one array, a row for each of their properties, and are
      moved, colored and drawn together.
    - Their colors come from a table, SHADES for each of the three colors.
    - A particle lights a run of LEDs in its row. Its color is added at the first
      and taken away after the last, and a running sum fills in the LEDs between.
    - Particles of a color that is black wait: they aren't moved or drawn until the
      color comes back.

    Visual notes:
    - Hue/value evolve over particle lifetime to create a flame gradient.
    - Audio power modulates horizontal wobble and vertical lift.
    """

    NAME = "Flame"
    CATEGORY = "Matrix"
    SUMMARY = (
        "Flames in three colors that rise from the bottom and sway more with "
        "bass, mids and highs."
    )
    SEARCH_WORDS = ("fire", "campfire", "torch", "fireplace", "candle")
    # alpha mixing of background color with flame does not work well, just hide it
    HIDDEN_KEYS = Twod.HIDDEN_KEYS + [
        "test",
        "background_color",
        "background_brightness",
        "background_mode",
    ]
    ADVANCED_KEYS = Twod.ADVANCED_KEYS + []

    class Config(Twod.Config):
        spawn_rate: Annotated[
            CoercedFloat,
            InForms(
                title="Flames",
                help="How many flames there are. At 0 there are none.",
                percent_of=1,
            ),
        ] = Field(0.5, description="Particles spawn rate", ge=0.0, le=1.0)
        velocity: Annotated[
            CoercedFloat,
            InForms(
                title="Speed",
                help="How fast the flames rise: at 1 to the top in about a second, at "
                "0.5 in about two.",
            ),
        ] = Field(0.3, description="Trips to top per second", ge=0.1, le=1.0)
        intensity: Annotated[
            CoercedFloat,
            InForms(
                title="Reactivity",
                help="How much the sound makes the flames sway and grow. At 0 they "
                "burn evenly.",
                percent_of=1,
            ),
        ] = Field(
            0.5, description="Application of the audio power input", ge=0.0, le=1.0
        )
        blur_amount: Annotated[
            CoercedInt,
            InForms(
                title="Blur (LEDs)",
                help="How far each flame blurs into the LEDs around it. 0: sharp.",
            ),
        ] = Field(2, description="Blur radius in pixels", ge=0, le=5)
        low_band: BassColor = Field("#FF0000", description="low band flame")
        mid_band: MidsColor = Field("#00FF00", description="mid band flame")
        high_band: HighsColor = Field("#0000FF", description="high band flame")

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        """
        Initialize internal state and performance helpers.
        """
        super().__init__(ledfx, config)

        self.particles = np.empty((8, 0), dtype=np.float32)
        # Those whose color is black now
        self._waiting = self.particles

        # Audio powers (low/mid/high)
        self.audio_pow = np.zeros(3, dtype=np.float32)

        # Per-group fractional spawn accumulators
        self.spawn_accumulator = np.zeros(3, dtype=np.float32)

        self._rng = np.random.default_rng()

    def config_updated(self, config):
        """
        Pull configurable parameters and parse base band colors.
        """
        super().config_updated(config)
        self.spawn_rate = self.config.spawn_rate
        self.velocity = self.config.velocity
        self.blur_amount = self.config.blur_amount
        self.low_color = np.array(parse_color(self.config.low_band), dtype=float)
        self.mid_color = np.array(parse_color(self.config.mid_band), dtype=float)
        self.high_color = np.array(parse_color(self.config.high_band), dtype=float)
        self.intensity = self.config.intensity

    def do_once(self):
        """
        Prepare what depends on the matrix size and the colors.
        """
        super().do_once()

        # Audio wobble amplitude scales with width
        self.wobble_amplitude = max(1.0, WOBBLE_RATIO * self.r_width)

        # The color of a particle over its life, as three lists: red, green and blue.
        # Each has SHADES entries for each group.
        life = (np.arange(SHADES, dtype=np.float32) + 0.5) / SHADES
        shades = []
        burns = []
        for color in (self.low_color, self.mid_color, self.high_color):
            hue, saturation, value = rgb_to_hsv_vect(color)
            burns.append(value > 0)
            shades.append(
                hsv_to_rgb_vect(
                    (hue * (1.0 - life)) % 1.0,
                    saturation * (1.0 - 0.5 * life),
                    value * (1.0 - life * life),
                )
            )
        self._shades = np.concatenate(shades).T.copy()

        self._burns = np.array(burns)
        particles = np.concatenate([self.particles, self._waiting], axis=1)
        burning = self._burns[particles[GROUP].astype(int)]
        self.particles = particles[:, burning]
        self._waiting = particles[:, ~burning]

    def audio_data_updated(self, data):
        """
        Pull latest band powers into a compact float32 vector (low, mid, high).
        """
        self.audio_pow = np.array(
            [
                self.audio.lows_power(),
                self.audio.mids_power(),
                self.audio.high_power(),
            ],
            dtype=np.float32,
        )

    def draw(self):
        """
        Render one frame: move the particles, let new ones start at the bottom, add up
        their colors and blur the picture.
        """
        self._move()
        self._spawn()
        if not self.particles.shape[1]:
            self.matrix = Image.new("RGB", (self.r_width, self.r_height))
            return

        planes = self._flames()
        if self.blur_amount > 0:
            planes = box_blur(planes, self.blur_amount, axis=2)
            planes = box_blur(planes, self.blur_amount, axis=1)
        np.minimum(planes, 255, out=planes)
        picture = np.empty((self.r_height, self.r_width, 3), dtype=np.uint8)
        for channel in range(3):
            picture[:, :, channel] = planes[channel]
        self.matrix = Image.fromarray(picture, mode="RGB")

    def _move(self) -> None:
        """Let the particles rise, and leave out those that are gone."""
        p = self.particles
        p[AGE] += self.passed
        p[Y] -= (self.r_height / p[VELOCITY_Y]) * self.passed
        # Each particle has a height of its own to rise to, so that the flames don't
        # all end in one row.
        cutoff = p[WOBBLE_PHASE] * INV_TWOPI * (self.r_height * TOP_TRIM_FRAC)
        alive = (p[AGE] < p[LIFESPAN]) & (p[Y] >= cutoff)
        if not alive.all():
            self.particles = np.compress(alive, p, axis=1)

    def _spawn(self) -> None:
        """Let new particles start at the bottom."""
        # Resolution-aware spawn scaling (64x64 baseline)
        height_scale = (self.r_height / 64.0) ** DENSITY_EXPONENT
        due = (
            self.r_width * self.spawn_rate * self.passed * SPAWN_MODIFIER * height_scale
        )
        groups = [self.particles]
        for group, burns in enumerate(self._burns):
            if not burns:
                continue
            self.spawn_accumulator[group] += due
            count = int(self.spawn_accumulator[group])
            self.spawn_accumulator[group] -= count
            if count > 0:
                there = int(np.count_nonzero(self.particles[GROUP] == group))
                groups.append(self._born(group, min(count, MOST_PARTICLES - there)))
        if len(groups) > 1:
            self.particles = np.concatenate(groups, axis=1)

    def _born(self, group: int, count: int) -> NDArray[np.float32]:
        """New particles of a group, in the bottom row."""
        new = np.empty((8, count), dtype=np.float32)
        new[X] = self._rng.integers(0, self.r_width, size=count, dtype=np.int32)
        new[Y] = self.r_height - 1
        new[AGE] = 0.0
        new[LIFESPAN] = self._rng.uniform(MIN_LIFESPAN, MAX_LIFESPAN, size=count)
        new[VELOCITY_Y] = 1.0 / (
            self.velocity
            * self._rng.uniform(MIN_VELOCITY_OFFSET, MAX_VELOCITY_OFFSET, size=count)
        )
        new[SIZE] = self._rng.integers(1, 4, size=count)
        new[WOBBLE_PHASE] = self._rng.uniform(0.0, 2 * np.pi, size=count)
        new[GROUP] = group
        return new

    def _flames(self) -> NDArray[np.float32]:
        """The sum of all particles on each LED: red, green and blue x rows x columns."""
        width, height = self.r_width, self.r_height
        p = self.particles
        group = p[GROUP].astype(int)

        # Audio-reactive wobble/vertical scale
        scaled_power = (self.audio_pow - 0.3) * self.intensity * 2.0
        wobble = self.wobble_amplitude * (1.0 + scaled_power * 2.0)
        scale = 1.0 + scaled_power

        t = p[AGE] / p[LIFESPAN]
        sway = wobble[group] * np.sin(t * 10.0 + p[WOBBLE_PHASE])
        x = np.round(p[X] + sway).astype(np.int32)
        y = np.round(height - (height - p[Y]) * scale[group]).astype(np.int32)
        size = p[SIZE].astype(np.int32)
        shade = group * SHADES + (t * SHADES).astype(int)

        seen = (x >= 0) & (x < width) & (y >= 0) & (y < height)
        x, y, size, shade = x[seen], y[seen], size[seen], shade[seen]
        # One column more than the matrix has, for what is taken away after the last LED
        row = y * (width + 1)
        first = row + np.maximum(x - size, 0)
        after_last = row + np.minimum(x + size + 1, width)
        leds = np.concatenate([first, after_last])

        planes = np.empty((3, height, width), dtype=np.float32)
        for plane, shades in zip(planes, self._shades):
            color = np.take(shades, shade)
            changes = np.bincount(
                leds, np.concatenate([color, -color]), minlength=height * (width + 1)
            )
            sums = np.cumsum(changes, out=changes).reshape(height, width + 1)
            plane[:] = sums[:, :width]
        return planes
