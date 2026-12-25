from typing import Annotated, Literal

import numpy as np
from PIL import Image, ImageFilter
from pydantic import Field

from ledfx.configuration.fields import HIDDEN, CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.audio import FrequencyRange
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.twod import Twod


class Concentric(Twod, GradientEffect):
    """
    A 2D effect that renders concentric circles expanding from the center
    on the beat. The colors of the circles are determined by a gradient.
    """

    NAME = "Concentric"
    CATEGORY = "Matrix"
    SUMMARY = "Rings that run out from the middle, faster with the bass."
    SEARCH_WORDS = ("circles", "ripples", "tunnel", "waves", "radar")
    HIDDEN_KEYS = (
        *Twod.HIDDEN_KEYS,  # preserves 'blur', 'mirror', etc.
        "gradient_roll",
        "gradient_roll_bass",
        "background_color",
        "background_brightness",
        "test",
    )

    class Config(Twod.Config, GradientEffect.Config):
        # Its rings cover the whole matrix, and its forms have no background color:
        # only a client that sends one all the same sees a difference.
        # HIDDEN_KEYS would take it out of v1's forms as well.
        background_mode: Annotated[Literal["additive", "overwrite"], HIDDEN] = Field(
            "additive"
        )
        frequency_range: FrequencyRange = Field(
            "Lows (beat+bass)", description="Frequency range for beat detection"
        )
        invert: Annotated[
            bool,
            InForms(
                title="Run inwards",
                help="The rings run to the middle. Off: away from it.",
            ),
        ] = Field(False, description="Invert propagation direction")
        power_multiplier: Annotated[
            CoercedFloat,
            InForms(
                title="Reactivity",
                help="How much faster the rings run the louder the sound is. At 0 the "
                "sound changes nothing.",
                percent_of=1,
            ),
        ] = Field(0.5, description="Frequency range's power multiplier", ge=0.0, le=1.0)
        gradient_scale: Annotated[
            CoercedFloat,
            InForms(
                title="Width of the rings", help="Higher gives fewer and wider rings."
            ),
        ] = Field(1, description="Scales the gradient", ge=0.1, le=10.0)
        stretch_height: Annotated[
            CoercedFloat,
            InForms(
                title="Height of the rings",
                help="At 1 they are round, and above it taller than wide.",
            ),
        ] = Field(1, description="Stretches the gradient vertically", ge=0.1, le=5.0)
        center_smoothing: Annotated[
            CoercedFloat,
            InForms(
                title="Soft middle",
                help="How much the smallest rings run into each other. 0: not at all.",
            ),
        ] = Field(0.5, description="Soften the center point", ge=0.0, le=5.0)
        # To avoid static during breaks etc...
        idle_speed: Annotated[
            CoercedFloat,
            InForms(
                title="Speed",
                help="How fast the rings run by themselves, also in silence.",
            ),
        ] = Field(1, description="Idle motion speed", ge=0.0, le=1)

    config = TypedConfig(Config)

    def on_activate(self, pixel_count):
        super().on_activate(pixel_count)

    def config_updated(self, config):
        super().config_updated(config)
        self.power_func = self.POWER_FUNCS_MAPPING[self.config.frequency_range]
        self.power_multiplier = self.config.power_multiplier
        self.gscale = self.config.gradient_scale
        self.h_stretch = self.config.stretch_height
        self.smoothing = self.config.center_smoothing
        self.idle_speed = self.config.idle_speed
        self.invert = self.config.invert
        self.offset: float = 0
        self.power = 0.0

    def audio_data_updated(self, data):
        self.power = getattr(data, self.power_func)()
        self.power *= self.power_multiplier * 12  # Fined tune

    # Pre-calculate distance Grid
    def do_once(self):
        super().do_once()
        self.center_x = (self.r_width - 1) / 2
        self.center_y = (self.r_height - 1) / 2
        self.y_coords, self.x_coords = np.ogrid[0 : self.r_height, 0 : self.r_width]
        # Create a coordinate grid
        # Calculate distance from the center, applying stretching
        # Dividing by stretch values makes the gradient expand further along that axis

        dist = np.sqrt(
            ((self.x_coords - self.center_x) / self.gscale) ** 2
            + ((self.y_coords - self.center_y) / self.gscale / self.h_stretch) ** 2
        )
        # Soften the center using a scalar-image Gaussian blur
        if self.smoothing > 0:
            # Normalize dist to 0-255 for 8-bit image processing
            dist_max = np.max(dist)
            if dist_max > 0:
                dist_normalized = (dist / dist_max * 255).astype(np.uint8)
                dist_img = Image.fromarray(dist_normalized, mode="L").filter(
                    ImageFilter.GaussianBlur(radius=self.smoothing)
                )
                # Convert back to float and scale back to original range
                dist = np.asarray(dist_img, dtype=np.float32) * (dist_max / 255.0)

        max_radius = np.hypot(self.center_x, self.center_y / self.h_stretch)
        if max_radius > 0:
            dist /= max_radius

        # Above 1 with a gradient_scale below 1: draw repeats the gradient.
        self.dist = np.power(dist, 0.9)  # mild smoothing, lower values = softer

    def draw(self):
        # Wave expansion
        self.offset += (self.power + self.idle_speed) * self.passed
        self.offset %= 1.0
        color_points = (
            self.dist + (self.offset if self.invert else -self.offset)
        ) % 1.0

        # Get colors from the gradient and reshape to the matrix dimensions
        pixels = self.get_gradient_color_vectorized2d(color_points).astype(np.uint8)
        self.matrix = Image.fromarray(pixels)
