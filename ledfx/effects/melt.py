from typing import Annotated

import numpy as np
from pydantic import Field

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import USUAL_FRAME_RATE
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.hsv_effect import HSVEffect


class Melt(AudioReactiveEffect, HSVEffect):
    NAME = "Melt"
    CATEGORY = "Atmospheric"
    SUMMARY = "Stripes of color that flow into each other, faster with the bass."
    SEARCH_WORDS = ("liquid", "waves", "psychedelic", "ambient")

    class Config(HSVEffect.Config):
        speed: Annotated[
            CoercedFloat,
            InForms(
                help="How fast the stripes flow by themselves. What the bass adds is "
                "up to Reactivity."
            ),
        ] = Field(0.5, description="Effect Speed modifier", ge=0.001, le=1)
        reactivity: Annotated[
            CoercedFloat,
            InForms(
                help="How much speed the bass adds to the flow. It is as much at "
                "every Speed.",
                percent_of=1,
            ),
        ] = Field(0.5, description="Audio Reactive modifier", ge=0.0001, le=1)

    config = TypedConfig(Config)

    def on_activate(self, pixel_count):
        self.hl = pixel_count
        self.c1 = np.linspace(0, 1, pixel_count)

    def audio_data_updated(self, data):
        self.lows_clock = data.slow_lows_clock()

    def render_hsv(self):
        push = USUAL_FRAME_RATE * self.config.reactivity / self.config.speed

        t1 = self.sawtooth("t1", self.config.speed * 5, push)
        t2 = self.sawtooth("t2", self.config.speed * 6.5, push)

        self.c1[:] = np.linspace(0, 1, self.pixel_count)
        # np.subtract(self.c1, self.hl, out=self.c1)
        # np.abs(self.c1, out=self.c1)
        # np.divide(self.c1, self.hl, out=self.c1)
        np.subtract(1, self.c1, out=self.c1)

        self.v = np.copy(self.c1)
        np.add(self.c1, t2, out=self.c1)

        self.array_sin(self.v)
        np.add(self.v, t1, out=self.v)
        self.array_sin(self.v)
        np.add(self.v, t1, out=self.v)
        self.array_sin(self.v)
        np.power(self.v, 2, out=self.v)

        self.hsv_array[:, 0] = self.c1
        self.hsv_array[:, 1] = 1
        self.hsv_array[:, 2] = self.v
