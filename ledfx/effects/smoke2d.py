import logging
import random
from typing import Annotated

import numpy as np
from PIL import Image
from pydantic import Field
from pyfastnoiselite import pyfastnoiselite as fnl

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.settings import BeatFade
from ledfx.effects.twod import Twod
from ledfx.effects.utils.noise_plane import noise_plane

_LOGGER = logging.getLogger(__name__)


class Smoke2d(Twod, GradientEffect):
    NAME = "Smoke"
    CATEGORY = "Matrix"
    SUMMARY = "Smoke that drifts by itself and zooms with the bass."
    SEARCH_WORDS = ("fog", "clouds", "mist", "haze", "ambient")

    HIDDEN_KEYS = Twod.HIDDEN_KEYS + [
        "background_color",
        "background_brightness",
        "background_mode",
        "gradient_roll",
        "gradient_roll_bass",
        "test",
    ]
    ADVANCED_KEYS = Twod.ADVANCED_KEYS + []

    class Config(Twod.Config, GradientEffect.Config):
        speed: Annotated[
            CoercedFloat,
            InForms(help="How fast the smoke drifts. At 0, only the bass moves it."),
        ] = Field(1, description="Speed of movement through noise space", ge=0, le=5)
        stretch: Annotated[
            CoercedFloat,
            InForms(
                title="Contrast",
                help="Higher uses more of the gradient, up to its first and last "
                "colors.",
                percent_of=1,
            ),
        ] = Field(
            1.5,
            description="Stretch of the noise before mapping to gradient (contrast-like)",
            ge=0.5,
            le=3.0,
        )
        zoom: Annotated[
            CoercedFloat,
            InForms(title="Detail", help="Higher gives more and finer smoke."),
        ] = Field(2, description="Zoom density (higher = denser detail)", ge=0.1, le=15)
        impulse_decay: BeatFade = Field(
            0.06,
            description="Decay filter applied to the impulse for development",
            ge=0.01,
            le=0.3,
        )
        multiplier: Annotated[
            CoercedFloat,
            InForms(
                title="Reactivity",
                help="How far the picture zooms out with the bass. At 0 the sound "
                "changes nothing.",
            ),
        ] = Field(
            2.0, description="Audio injection multiplier, 0 is none", ge=0.0, le=4.0
        )

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        self.first_run = True
        self.last_rotate = 0
        super().__init__(ledfx, config)

    def config_updated(self, config):
        super().config_updated(config)

        self.speed = self.config.speed
        self.stretch = self.config.stretch
        self.zoom = self.config.zoom
        self.multiplier = self.config.multiplier

        self.lows_impulse_filter = self.create_filter(
            alpha_decay=self.config.impulse_decay, alpha_rise=0.99
        )
        self.lows_impulse = 0.0

        if self.last_rotate != self.config.rotate:
            self.first_run = True
            self.last_rotate = self.config.rotate

    def do_once(self):
        super().do_once()

        if self.first_run:
            self.noise_x = random.random()
            self.noise_y = random.random()
            self.noise_z = random.random()

            self.noise = fnl.FastNoiseLite()
            self.noise.noise_type = fnl.NoiseType.NoiseType_OpenSimplex2
            self.noise.frequency = 0.6

            # Set FBm fractal type and parameters (hardcoded for optimal performance)
            self.noise.fractal_type = fnl.FractalType.FractalType_FBm
            self.noise.fractal_octaves = 4
            self.noise.fractal_lacunarity = 2.0
            self.noise.fractal_gain = 0.5
            self.noise.fractal_weighted_strength = 0.0
            self.noise.fractal_ping_pong_strength = 2.0

            self.first_run = False

    def audio_data_updated(self, data):
        self.lows_impulse = self.lows_impulse_filter.update(
            data.lows_power(filtered=False) * self.multiplier
        )

    def draw(self):

        # time invariant movement through noise space
        mov = 0.5 * self.speed * self.passed

        self.noise_x += mov
        self.noise_z += mov

        if self.r_height > 1:
            self.noise_y += mov

        coords = noise_plane(
            self.r_width,
            self.r_height,
            span=self.zoom * (1 + self.lows_impulse),
            centre=(self.noise_x, self.noise_y, self.noise_z),
        )

        noise_flat = self.noise.gen_from_coords(coords)
        noise_2d = noise_flat.reshape(self.r_height, self.r_width)

        # Stretch (contrast) then normalize to 0..1 for gradient lookup
        noise_stretched = noise_2d * self.stretch
        noise_norm = (noise_stretched + 1.0) * 0.5

        # Optional: clamp to avoid any gradient lookup surprises if stretch pushes outside range
        # (kept cheap + safe)
        np.clip(noise_norm, 0.0, 1.0, out=noise_norm)

        color_array = self.get_gradient_color_vectorized2d(noise_norm).astype(np.uint8)
        self.matrix = Image.fromarray(color_array, "RGB")
