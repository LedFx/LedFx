import logging
from typing import Annotated

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from pydantic import Field

from ledfx.configuration.fields import CoercedFloat, CoercedInt, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.audio import FrequencyRange
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.twod import Twod

_LOGGER = logging.getLogger(__name__)

# inspired by 2D Hiphotic effect in WLED
# https://github.com/Aircoookie/WLED/blob/main/wled00/FX.cp


def table_index(theta: NDArray[np.floating]) -> NDArray[np.int64]:
    """Where each angle, 256 to a turn, is in a lookup table. By way of
    int64: a float above 255 cast to uint8 wraps on x86, but not on ARM."""
    return theta.astype(np.int64) & 255


class Plasmawled(Twod, GradientEffect):
    NAME = "PlasmaWled2d"
    CATEGORY = "Matrix"
    SUMMARY = (
        "Swirling waves of color that move and grow with the bass, and stand "
        "still without it."
    )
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
        speed: Annotated[
            CoercedInt,
            InForms(
                help="Higher is slower: at 255 the plasma moves half as fast as at "
                "127. Without sound it stands still, unless Speed reactivity is "
                "0."
            ),
        ] = Field(128, description="Speed multiplier", ge=0, le=255)
        stretch_horizontal: Annotated[
            CoercedInt,
            InForms(
                title="Waves down", help="Higher gives more waves from top to bottom."
            ),
        ] = Field(
            128,
            description="Smaller is less block in horizontal dimension",
            ge=0,
            le=255,
        )
        stretch_vertical: Annotated[
            CoercedInt,
            InForms(
                title="Waves across", help="Higher gives more waves from left to right."
            ),
        ] = Field(
            128, description="Smaller is less block in vertical dimension", ge=0, le=255
        )
        size_multiplication: Annotated[
            CoercedFloat,
            InForms(
                title="Size reactivity",
                help="How much the waves grow with the sound. At 0 they keep their "
                "size.",
                percent_of=1,
            ),
        ] = Field(0.4, description="Sound to size multiplier", ge=0.0, le=1.0)
        speed_multiplication: Annotated[
            CoercedFloat,
            InForms(
                title="Speed reactivity",
                help="How much the sound drives the waves. At 0 they move by "
                "themselves.",
                percent_of=1,
            ),
        ] = Field(0.4, description="Sound to speed multiplier", ge=0.0, le=1.0)

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)

        # all trig calculations are in 8 bit space 0 - 255 so lets create lookup tables
        self.sine_lookup_table = np.array(
            [
                (np.sin(theta * (2.0 * np.pi / 255.0)) * 127.5 + 127.5)
                for theta in range(256)
            ],
            dtype=int,
        )
        self.sine_lookup_table = np.clip(self.sine_lookup_table, 0, 255)
        self.cosine_lookup_table = np.array(
            [
                (np.cos(theta * (2.0 * np.pi / 255.0)) * 127.5 + 127.5)
                for theta in range(256)
            ],
            dtype=int,
        )
        self.cosine_lookup_table = np.clip(self.cosine_lookup_table, 0, 255)

    def sin8(self, theta):
        return self.sine_lookup_table[table_index(theta)]

    def cos8(self, theta):
        return self.cosine_lookup_table[table_index(theta)]

    def config_updated(self, config):
        super().config_updated(config)
        self.configured_speed = self.config.speed
        self.stretch_horizontal = self.config.stretch_horizontal
        self.stretch_vertical = self.config.stretch_vertical
        self.speed_multiplication = self.config.speed_multiplication
        self.size_multiplication = self.config.size_multiplication
        self.power_func = self.POWER_FUNCS_MAPPING[self.config.frequency_range]
        self.speedb = 0
        self.sizeb = 0
        self.time_modifier = 0.0

    def do_once(self):
        super().do_once()
        # defer things that can't be done when pixel_count is not known

    def audio_data_updated(self, data):
        self.power = getattr(data, self.power_func)() * 2
        self.sizeb = self.power * self.size_multiplication
        self.speedb = self.power * self.speed_multiplication

    def draw(self):
        if self.test:
            self.draw_test(self.m_draw)

        # create data, a numpy array of shape (self.r_width, self.r_height, 1)
        data = np.zeros((self.r_height, self.r_width), dtype=np.uint8)

        if self.speed_multiplication > 0.0:
            self.time_modifier += self.speedb * self.steps_passed
            time_val = int(self.time_modifier * 1000)
        else:
            time_val = int(self.now * 1000)

        a = time_val / (self.configured_speed + 1)

        h_stretch = max(
            0.01,
            self.stretch_horizontal - (self.sizeb * self.stretch_horizontal / 3),
        )
        v_stretch = max(
            0.01,
            self.stretch_vertical - (self.sizeb * self.stretch_vertical / 3),
        )

        # original python code was as commented below
        # kudo's to chatgpt for working through vectorisation
        # reduce from cost on 128 x 128 from 40 ms to 1.5 ms

        # for x in range(self.r_height):
        #     for y in range(self.r_width):
        #         data[x][y] = self.sin8(self.cos8( x * self.h_stretch/16 + a / 3) + self.sin8(y * self.v_stretch/16 + a / 4) + a)

        x_indices = np.arange(self.r_height).reshape(-1, 1)  # Column vector
        y_indices = np.arange(self.r_width)  # Row vector

        x_vals = x_indices * h_stretch / 16 + a / 3
        y_vals = y_indices * v_stretch / 16 + a / 4

        # Use vectorized operations to compute indices for lookup tables
        sin_cos_indices = (self.cos8(x_vals) + a) % 256
        sin_indices = (self.sin8(y_vals) + a) % 256

        # Use advanced indexing to access lookup table values
        data = self.sin8(sin_cos_indices + sin_indices) / 255.0

        color_mapped_plasma = self.get_gradient_color_vectorized2d(data).astype(
            np.uint8
        )

        self.matrix = Image.fromarray(color_mapped_plasma, "RGB")
