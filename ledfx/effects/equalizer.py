import numpy as np
from pydantic import Field

from ledfx.configuration.fields import CoercedInt
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.utils.few_leds import Align, bars_on, covered, has_few_leds


class EQAudioEffect(AudioReactiveEffect, GradientEffect):
    NAME = "Equalizer"
    CATEGORY = "2D"
    SUMMARY = (
        "Bars across one gradient, for the ranges from bass to treble, that "
        "grow with their volume."
    )
    SEARCH_WORDS = ("spectrum", "frequency", "columns", "pitch")
    USES_MELBANK_RANGE = True

    class Config(GradientEffect.Config):
        align: Align = Field("left", description="Alignment of bands")
        gradient_repeat: CoercedInt = Field(
            6, description="Repeat the gradient into segments", ge=1, le=16
        )

    config = TypedConfig(Config)

    def on_activate(self, pixel_count):
        self.r = np.zeros(pixel_count)

    def audio_data_updated(self, data):
        # Grab the filtered melbank
        self.r = self.melbank(filtered=True, size=self.pixel_count)
        np.clip(self.r, 0, 1, out=self.r)

    def render(self):
        gradient_repeat = min(self.config.gradient_repeat, self.pixel_count)
        if has_few_leds(self.pixel_count, gradient_repeat):
            bars = bars_on(self.pixel_count, gradient_repeat)
            means = np.add.reduceat(self.r, bars.first) / bars.width[bars.first]
            self.pixels = self.apply_gradient(covered(means, bars, self.config.align))
            return

        r_split = np.array_split(self.r, gradient_repeat)
        for i in range(gradient_repeat):
            band_width = len(r_split[i])
            # length (volume) of band
            volume = int(r_split[i].mean() * band_width)
            r_split[i][:] = 0
            if volume:
                r_split[i][:volume] = 1
            if self.config.align == "center":
                r_split[i] = np.roll(r_split[i], (band_width - volume) // 2, axis=0)
            elif self.config.align == "invert":
                r_split[i] = np.roll(r_split[i], -volume // 2, axis=0)
            elif self.config.align == "right":
                r_split[i] = np.flip(r_split[i], axis=0)
            elif self.config.align == "left":
                pass

        self.pixels = self.apply_gradient(np.hstack(r_split))
