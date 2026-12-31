import numpy as np
from pydantic import Field

from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.settings import BarCount
from ledfx.effects.utils.few_leds import Align, bars_on, covered, has_few_leds

# Bars with fewer LEDs than this show their loudest tone. The average of all the
# tones they hear is hardly ever loud enough to see on one or two LEDs.
LOUDEST_BELOW_LEDS = 3


class EQAudioEffect(AudioReactiveEffect, GradientEffect):
    NAME = "Equalizer"
    CATEGORY = "2D"
    SUMMARY = (
        "Bars across one gradient, one for each range from bass to treble, that grow "
        "as that range gets louder."
    )
    SEARCH_WORDS = ("spectrum", "frequency", "columns", "pitch")
    USES_MELBANK_RANGE = True

    class Config(GradientEffect.Config):
        align: Align = Field("left", description="Alignment of bands")
        gradient_repeat: BarCount = Field(
            6, description="Repeat the gradient into segments", ge=1, le=16
        )

    config = TypedConfig(Config)

    def on_activate(self, pixel_count):
        self.r = np.zeros(pixel_count)

    def audio_data_updated(self, data):
        size = self.pixel_count
        if self._shows_loudest():
            # So few points would miss most of the sound.
            size = max(size, self._input_mel_length)
        # Grab the filtered melbank
        self.r = self.melbank(filtered=True, size=size)
        np.clip(self.r, 0, 1, out=self.r)

    def _shows_loudest(self):
        return self.pixel_count < self.config.gradient_repeat * LOUDEST_BELOW_LEDS

    def render(self):
        gradient_repeat = min(self.config.gradient_repeat, self.pixel_count)
        if has_few_leds(self.pixel_count, gradient_repeat):
            heard = bars_on(len(self.r), gradient_repeat)
            if self._shows_loudest():
                levels = np.maximum.reduceat(self.r, heard.first)
            else:
                sums = np.add.reduceat(self.r, heard.first)
                levels = sums / heard.width[heard.first]
            bars = bars_on(self.pixel_count, gradient_repeat)
            self.pixels = self.apply_gradient(covered(levels, bars, self.config.align))
            return

        heard = np.array_split(self.r, gradient_repeat)
        r_split = np.array_split(np.zeros(self.pixel_count), gradient_repeat)
        for i in range(gradient_repeat):
            band_width = len(r_split[i])
            # length (volume) of band
            volume = int(heard[i].mean() * band_width)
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
