from typing import Annotated, Literal

import numpy as np
from pydantic import Field

from ledfx.configuration.fields import CoercedInt, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.gradient import GradientEffect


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
        align: Literal["left", "right", "invert", "center"] = Field(
            "left", description="Alignment of bands"
        )

    config = TypedConfig(Config)

    def on_activate(self, pixel_count):
        self.r = np.zeros(pixel_count)

    def config_updated(self, config):
        super().config_updated(config)
        self.bkg_color = np.array((0, 0, 0), dtype=float)

    def audio_data_updated(self, data):
        # Grab the filtered melbank
        self.r = self.melbank(filtered=True, size=self.pixel_count)

    def render(self):
        bands_active = min(self.config.band_count, self.pixel_count)
        out = np.tile(self.r, (3, 1)).T
        np.clip(out, 0, 1, out=out)
        out_split = np.array_split(out, bands_active, axis=0)
        for i in range(bands_active):
            band_width = len(out_split[i])
            color = self.get_gradient_color(i / bands_active)
            vol = int(out_split[i].max() * band_width)  # length (vol) of band
            out_split[i][:] = self.bkg_color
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
