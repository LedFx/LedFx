import logging
import random
from typing import Annotated

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from pydantic import Field
from pyfastnoiselite import pyfastnoiselite as fnl

from ledfx.configuration.fields import (
    CoercedFloat,
    CoercedInt,
    InForms,
)
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.settings import BeatFade
from ledfx.effects.twod import Twod
from ledfx.effects.utils.noise_plane import noise_plane
from ledfx.events import Event, GeneralDiagEvent

_LOGGER = logging.getLogger(__name__)

# this effect is inspired by the WLED soap effect found at
# https://github.com/Aircoookie/WLED/blob/f513cae66eecb2c9b4e8198bd0eb52d209ee281f/wled00/FX.cpp#L7472


# The frame rate at which intensity says what one frame keeps of the last
FRAMES_A_SECOND = 60


class Noise2d(Twod, GradientEffect):
    NAME = "Noise"
    CATEGORY = "Matrix"
    SUMMARY = "Soft clouds of color that drift by themselves and zoom with the bass."
    SEARCH_WORDS = ("fog", "marble", "ambient", "perlin")
    # add keys you want hidden or in advanced here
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
            InForms(help="How fast the pattern flows. At 0, only the bass moves it."),
        ] = Field(1, description="Speed of the effect", ge=0, le=5)
        intensity: Annotated[
            CoercedInt,
            InForms(
                title="Smoothing",
                help="Higher is softer and calmer: more of the last picture stays in "
                "the next.",
            ),
        ] = Field(
            128,
            description="intensity of the effect",
            ge=0,
            le=255,
        )
        stretch: Annotated[
            CoercedFloat,
            InForms(
                title="Contrast",
                help="Higher uses more of the gradient, up to its first and last "
                "colors.",
                percent_of=1,
            ),
        ] = Field(1.5, description="Stretch of the effect", ge=0.5, le=1.5)
        zoom: Annotated[
            CoercedFloat,
            InForms(title="Detail", help="Higher gives more and smaller clouds."),
        ] = Field(2, description="zoom density", ge=0.5, le=20)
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
            2.0, description="audio injection multiplier, 0 is none", ge=0.0, le=4.0
        )

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        self.first_run = True
        self.last_rotate = 0
        self.last_noise: NDArray[np.float64] | None = None
        super().__init__(ledfx, config)

    def config_updated(self, config):
        super().config_updated(config)
        # copy over your configs here into variables
        self.speed = self.config.speed
        # As in WLED's Soap, some of each picture always goes.
        self.kept_per_frame = min(250, self.config.intensity) / 255
        self.stretch = self.config.stretch
        self.zoom = self.config.zoom
        self.multiplier = self.config.multiplier

        self.lows_impulse_filter = self.create_filter(
            alpha_decay=self.config.impulse_decay, alpha_rise=0.99
        )
        self.lows_impulse = 0

        if self.last_rotate != self.config.rotate:
            # as rotate could be non symetrical we better reseed everything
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

            self.first_run = False

        layout = (self.r_height, self.r_width)
        if self.last_noise is not None and self.last_noise.shape != layout:
            self.last_noise = None  # nothing to blend with

    def audio_data_updated(self, data):
        self.lows_impulse = self.lows_impulse_filter.update(
            data.lows_power(filtered=False) * self.multiplier
        )

    def draw(self):
        """
        Generates and renders a frame of the 2D noise effect, updating the LED matrix display.

        If in test mode, draws a diagnostic test pattern and emits a diagnostic event with the current matrix resolution and impulse value. Advances the noise coordinates based on elapsed time and speed, modulates noise scaling with audio input, generates a 2D noise field, normalizes and stretches the noise values, maps them to a color gradient, and updates the display matrix as an RGB image.
        """
        if self.test:
            self.draw_test(self.m_draw)
            if self._ledfx.events.has_listeners(Event.GENERAL_DIAG):
                self._ledfx.events.fire_event(
                    GeneralDiagEvent(
                        f"Noise2d: {self.r_width}x{self.r_height}\nlows_impulse: {self.lows_impulse:.2f}"
                    )
                )

        # time invariant movement throuh the noise space
        self.mov = 0.5 * self.speed * self.passed

        self.noise_x += self.mov
        # handle y only if we are a matrix
        self.noise_z += self.mov

        if self.r_height > 1:
            self.noise_y += self.mov

        coords = noise_plane(
            self.r_width,
            self.r_height,
            span=self.zoom * (1 + self.lows_impulse),
            centre=(self.noise_x, self.noise_y, self.noise_z),
        )

        # Generate noise for all points at once (vectorized)
        noise_flat = self.noise.gen_from_coords(coords)
        noise = noise_flat.reshape(self.r_height, self.r_width)

        # What stays of the last picture, over this frame's time
        if self.last_noise is not None:
            kept = self.kept_per_frame ** (self.passed * FRAMES_A_SECOND)
            noise = kept * self.last_noise + (1 - kept) * noise
        self.last_noise = noise

        # apply the stetch param to expand the range of the color space, as noise is likely not full -1 to 1
        # TODO: look at what color mapping does with out of range values, do we need to cap here
        self.noise_stretched = noise * self.stretch
        # normalise the noise from -1,1 range to 0,1
        self.noise_normalised = (self.noise_stretched + 1) / 2

        # map from 0,1 space into the gradient color space via our nicely vecotrised function
        self.color_array = self.get_gradient_color_vectorized2d(
            self.noise_normalised
        ).astype(np.uint8)

        # transform the numpy array into a PIL image in one easy step
        self.matrix = Image.fromarray(self.color_array, "RGB")
