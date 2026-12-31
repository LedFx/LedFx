import logging
from typing import Annotated

import numpy as np
from PIL import Image
from pydantic import Field

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.audio import FrequencyRange
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.twod import Twod

_LOGGER = logging.getLogger(__name__)

# float32 does twice as many pixels at a time as float64. But in silence the waves of
# a small light are nearly even: spread over the whole gradient, its rounding shows.
LEDS_FOR_FLOAT32 = 64 * 64


class Plasma2d(Twod, GradientEffect):
    NAME = "Plasma2d"
    CATEGORY = "Matrix"
    SUMMARY = "Swirling waves of color that move on their own and zoom with the bass."
    SEARCH_WORDS = ("psychedelic", "lava", "liquid", "retro")
    HIDDEN_KEYS = Twod.HIDDEN_KEYS + [
        "background_color",
        "background_brightness",
        "background_mode",
        "gradient_roll",
        "gradient_roll_bass",
    ]
    ADVANCED_KEYS = Twod.ADVANCED_KEYS + []

    class Config(Twod.Config, GradientEffect.Config):
        frequency_range: FrequencyRange = Field(
            "Lows (beat+bass)", description="Frequency range for the beat detection"
        )
        density_vertical: Annotated[
            CoercedFloat,
            InForms(
                title="Waves across", help="Higher gives more waves from left to right."
            ),
        ] = Field(0.1, description="Lets pretend its vertical density", ge=0.01, le=0.3)
        twist: Annotated[
            CoercedFloat,
            InForms(
                title="Waves down", help="Higher gives more waves from top to bottom."
            ),
        ] = Field(0.07, description="Like a slice of lemon", ge=0.01, le=0.3)
        radius: Annotated[
            CoercedFloat,
            InForms(
                title="Rings", help="Higher gives more rings, which start in a corner."
            ),
        ] = Field(
            0.2,
            description="If you squint its the distance from the center",
            ge=0.01,
            le=1.0,
        )
        density: Annotated[
            CoercedFloat,
            InForms(
                title="Reactivity",
                help="How much smaller and more numerous the waves get as the sound "
                "gets louder.",
            ),
        ] = Field(
            0.5,
            description="kinda how small the plasma is, but who realy knows",
            ge=0.001,
            le=2.0,
        )
        lower: Annotated[
            CoercedFloat,
            InForms(
                title="Detail",
                help="Higher gives more and smaller waves, even in silence.",
            ),
        ] = Field(0.01, description="lower band of density", ge=0.01, le=1.0)

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)

    def config_updated(self, config):
        super().config_updated(config)
        self.density = self.config.density
        self.lower = self.config.lower
        self.power_func = self.POWER_FUNCS_MAPPING[self.config.frequency_range]
        self.density_vertical = self.config.density_vertical
        self.twist = self.config.twist
        self.radius = self.config.radius

    def do_once(self):
        super().do_once()

    def audio_data_updated(self, data):
        # Get filtered bar power
        self.bar = getattr(data, self.power_func)()

    def generate_plasma(self, width, height, time, power):
        # Protect against invalid dimensions
        if width <= 0 or height <= 0:
            return np.zeros((max(1, height), max(1, width)))

        # Calculate the scale
        scale = self.lower + (power * self.density)

        precision = np.float64 if width * height < LEDS_FOR_FLOAT32 else np.float32
        x = np.linspace(0, min(width, width * scale), width, dtype=precision)
        y = np.linspace(0, min(height, height * scale), height, dtype=precision)
        y = y[:, None]
        # The waves repeat after 4 pi, and float32 is too coarse for a long time.
        t = precision(time % (4 * np.pi))

        # sin(a + b) is sin(a) cos(b) + cos(a) sin(b): so the slanted wave needs the
        # sines of one row and one column only.
        a = (x * self.density_vertical + t) * 2.5
        b = y * self.twist * 2.5
        plasma = (
            np.sin(x * 0.1 + t) * np.cos(y * 0.1 - t)
            + np.sin(a) * np.cos(b)
            + np.cos(a) * np.sin(b)
            + np.sin(np.sqrt(x**2 + y**2) * self.radius - t)
        )

        # Normalize the plasma values to the range [0, 1]
        plasma_range = np.max(plasma) - np.min(plasma)
        if plasma_range > 0:
            plasma_normalized = (plasma - np.min(plasma)) / plasma_range
        else:
            plasma_normalized = np.zeros_like(plasma)
        return plasma_normalized

    def draw(self):
        if self.test:
            self.draw_test(self.m_draw)

        plasma_array = self.generate_plasma(
            self.r_width, self.r_height, self.now, self.bar
        )

        color_mapped_plasma = self.get_gradient_rgb2d(plasma_array)

        self.matrix = Image.fromarray(color_mapped_plasma, "RGB")
