from typing import Annotated

import numpy as np
from pydantic import Field

from ledfx.configuration.fields import InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import Mirror
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.settings import BarCount
from ledfx.effects.utils.few_leds import bars_on, covered, has_few_leds


class BandsMatrixAudioEffect(AudioReactiveEffect, GradientEffect):
    NAME = "Bands Matrix"
    CATEGORY = "2D"
    SUMMARY = (
        "Columns in the colors of a gradient, one for each range from bass to treble, "
        "that grow as that range gets louder."
    )
    SEARCH_WORDS = ("equalizer", "spectrum", "bars", "frequency")
    USES_MELBANK_RANGE = True

    class Config(GradientEffect.Config):
        band_count: BarCount = Field(6, description="Number of bands", ge=1, le=16)
        mirror: Mirror = Field(False, description="Mirror the effect")
        flip_gradient: Annotated[
            bool,
            InForms(
                title="Turn the gradient around",
                help="The bars start with the gradient's last colors.",
            ),
        ] = Field(False, description="Flip Gradient")
        flip_horizontal: Annotated[bool, InForms(help="Swaps left and right.")] = Field(
            False, description="Flip horizontally"
        )

    config = TypedConfig(Config)

    def on_activate(self, pixel_count):
        self.r = np.zeros(pixel_count)

    def config_updated(self, config):
        super().config_updated(config)
        # Create the filters used for the effect
        self.flip_gradient = self.config.flip_gradient
        self.flip_horizontal = self.config.flip_horizontal
        self.band_count = self.config.band_count

    def audio_data_updated(self, data):
        size = self.pixel_count
        if has_few_leds(size, self.band_count):
            # So few points would miss most of the sound.
            size = max(size, self._input_mel_length)
        # Grab the filtered melbank
        self.r = self.melbank(filtered=True, size=size)

    def render(self):
        bands_active = min(self.band_count, self.pixel_count)
        heard = np.clip(self.r, 0, 1)
        levels = np.maximum.reduceat(heard, bars_on(len(heard), bands_active).first)

        # Pre-calculate gradient direction multiplier (avoid conditional in loop)
        grad_sign = -1.0 if self.flip_gradient else 1.0
        grad_offset = 1.0 if self.flip_gradient else 0.0

        few_leds = has_few_leds(self.pixel_count, bands_active)
        if few_leds:
            # A band's last lit LED is as bright as the band covers it
            bars = bars_on(self.pixel_count, bands_active)
            colors = self.get_gradient_color_vectorized1d(
                grad_offset + grad_sign * (bars.place / bars.width)
            )
            out = colors * covered(levels, bars, "left")[:, np.newaxis]
        else:
            out = np.zeros((self.pixel_count, 3))
        out_split = np.array_split(out, bands_active, axis=0)

        # Process all bands using vectorized operations
        for i in range(bands_active):
            band_width = len(out_split[i])
            volume = 0 if few_leds else int(levels[i] * band_width)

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
