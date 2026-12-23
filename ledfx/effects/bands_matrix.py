from typing import Annotated

import numpy as np
from pydantic import Field

from ledfx.configuration.fields import CoercedInt, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import Mirror
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.gradient import GradientEffect


class BandsMatrixAudioEffect(AudioReactiveEffect, GradientEffect):
    NAME = "Bands Matrix"
    CATEGORY = "2D"
    SUMMARY = (
        "Columns in the colors of a gradient, one for each range from bass to "
        "treble, that grow with its volume."
    )
    SEARCH_WORDS = ("equalizer", "spectrum", "bars", "frequency")
    USES_MELBANK_RANGE = True

    class Config(GradientEffect.Config):
        band_count: Annotated[
            CoercedInt,
            InForms(
                title="Bars",
                help="How many bars there are, each for its own range of the sound, "
                "from bass to treble.",
            ),
        ] = Field(6, description="Number of bands", ge=1, le=16)
        mirror: Mirror = Field(False, description="Mirror the effect")
        flip_gradient: bool = Field(False, description="Flip Gradient")
        flip_horizontal: bool = Field(False, description="Flip horizontally")

    config = TypedConfig(Config)

    def on_activate(self, pixel_count):
        self.r = np.zeros(pixel_count)

    def config_updated(self, config):
        super().config_updated(config)
        # Create the filters used for the effect
        self.bkg_color = np.array((0, 0, 0), dtype=float)
        self.flip_gradient = self.config.flip_gradient
        self.flip_horizontal = self.config.flip_horizontal
        self.band_count = self.config.band_count

    def audio_data_updated(self, data):
        # Grab the filtered melbank
        self.r = self.melbank(filtered=True, size=self.pixel_count)

    def render(self):
        bands_active = min(self.band_count, self.pixel_count)
        out = np.tile(self.r, (3, 1)).T
        np.clip(out, 0, 1, out=out)
        out_split = np.array_split(out, bands_active, axis=0)

        # Pre-calculate gradient direction multiplier (avoid conditional in loop)
        grad_sign = -1.0 if self.flip_gradient else 1.0
        grad_offset = 1.0 if self.flip_gradient else 0.0

        # Process all bands using vectorized operations
        for i in range(bands_active):
            band_width = len(out_split[i])
            volume = int(out_split[i].max() * band_width)

            # Fill entire band with background color first (avoids conditional)
            out_split[i][:] = self.bkg_color

            # Vectorized gradient calculation for active pixels
            if volume > 0:
                # Calculate gradient values for all positions at once
                positions = np.arange(volume, dtype=np.float32)
                gradient_values = grad_offset + grad_sign * (positions / band_width)
                # Get all gradient colors at once using vectorized method
                out_split[i][:volume] = self.get_gradient_color_vectorized1d(
                    gradient_values
                )

            # Flip every other band (in-place)
            if i & 1:  # Bitwise AND is faster than modulo
                out_split[i] = out_split[i][::-1]

        # Use numpy indexing instead of list reverse for horizontal flip
        if self.flip_horizontal:
            out_split = out_split[::-1]

        self.pixels = np.vstack(out_split)
        self.roll_gradient()
