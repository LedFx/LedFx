from typing import Annotated

import numpy as np
from pydantic import Field

from ledfx.configuration.fields import CoercedInt, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.utils.few_leds import Align, bars_on, covered, has_few_leds


class BandsAudioEffect(AudioReactiveEffect, GradientEffect):
    NAME = "Bands"
    CATEGORY = "2D"
    SUMMARY = (
        "Bars side by side, one for each range from bass to treble, that grow "
        "with its volume."
    )
    SEARCH_WORDS = ("equalizer", "spectrum", "columns", "frequency")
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
        align: Align = Field("left", description="Alignment of bands")

    config = TypedConfig(Config)

    def on_activate(self, pixel_count):
        self.r = np.zeros(pixel_count)

    def audio_data_updated(self, data):
        size = self.pixel_count
        if has_few_leds(size, self.config.band_count):
            # So few points would miss most of the sound.
            size = max(size, self._input_mel_length)
        # Grab the filtered melbank
        self.r = self.melbank(filtered=True, size=size)

    def render(self):
        bands_active = min(self.config.band_count, self.pixel_count)
        heard = np.clip(self.r, 0, 1)
        levels = np.maximum.reduceat(heard, bars_on(len(heard), bands_active).first)
        if has_few_leds(self.pixel_count, bands_active):
            self.pixels = self._partly_lit(levels)
            self.roll_gradient()
            return

        out = np.zeros((self.pixel_count, 3))
        out_split = np.array_split(out, bands_active, axis=0)
        for i in range(bands_active):
            band_width = len(out_split[i])
            color = self.get_gradient_color(i / bands_active)
            vol = int(levels[i] * band_width)  # length (vol) of band
            if vol:
                out_split[i][:vol] = color
            if self.config.align == "center":
                out_split[i] = np.roll(out_split[i], (band_width - vol) // 2, axis=0)
            elif self.config.align == "invert":
                out_split[i] = np.roll(out_split[i], -vol // 2, axis=0)
            elif self.config.align == "right":
                out_split[i] = np.flip(out_split[i], axis=0)
            elif self.config.align == "left":
                pass

        self.pixels = np.vstack(out_split)
        self.roll_gradient()

    def _partly_lit(self, levels):
        """The bands on few LEDs, where a band's end LED is partly lit."""
        bars = bars_on(self.pixel_count, len(levels))
        colors = self.get_gradient_color_vectorized1d(
            np.arange(len(levels)) / len(levels)
        )
        shares = covered(levels, bars, self.config.align)
        return colors[bars.bar] * shares[:, np.newaxis]
