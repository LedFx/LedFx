from typing import Annotated

import numpy as np
from pydantic import Field

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import USUAL_FRAME_RATE
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.hsv_effect import HSVEffect


class Crawler(AudioReactiveEffect, HSVEffect):
    NAME = "Crawler"
    CATEGORY = "Atmospheric"
    SUMMARY = "Stripes that crawl and sway along the light, faster with the bass."
    SEARCH_WORDS = ("waves", "lines", "snake", "ambient")

    class Config(HSVEffect.Config):
        speed: Annotated[
            CoercedFloat,
            InForms(
                help="How fast the stripes crawl and sway. Higher also lets the bass "
                "speed them up more."
            ),
        ] = Field(0.5, description="Effect Speed modifier", ge=0.00001, le=1.0)
        reactivity: Annotated[
            CoercedFloat,
            InForms(
                help="How much faster the stripes move while the bass is loud.",
                percent_of=1,
            ),
        ] = Field(0.25, description="Audio Reactive modifier", ge=0.00001, le=1.0)
        sway: Annotated[
            CoercedFloat, InForms(help="How fast the stripes go back and forth.")
        ] = Field(20, description="Sway modifier", ge=0.00001, le=50)
        chop: Annotated[
            CoercedFloat,
            InForms(help="How fast the dark gaps between the stripes move."),
        ] = Field(30, description="Chop modifier", ge=0.00001, le=100)
        stretch: Annotated[
            CoercedFloat,
            InForms(title="Detail", help="Higher gives more and finer stripes."),
        ] = Field(2.5, description="Stretch modifier", ge=0.00001, le=10)

    config = TypedConfig(Config)

    def on_activate(self, pixel_count):
        self.pc = pixel_count
        self.i = np.arange(pixel_count, dtype=np.float64)
        self.i1 = np.linspace(0, 1, pixel_count)

    def audio_data_updated(self, data):
        self.lows_clock = data.slow_lows_clock()

    def render_hsv(self):
        push = USUAL_FRAME_RATE * self.config.reactivity * self.config.speed
        chop_pace = self.config.speed * self.config.chop

        t1 = self.sawtooth("t1", self.config.speed * self.config.sway, push)
        t2 = self.sawtooth("t2", chop_pace, push)
        t3 = self.sawtooth("t3", chop_pace, self.config.reactivity / chop_pace)

        h = np.copy(self.i)
        np.add(h, t3 * self.pc, h)
        np.divide(h, self.pc, h)
        np.multiply(h, self.config.stretch, h)
        np.mod(h, self.config.stretch / 10, h)
        np.add(h, self.i1, h)
        np.add(h, self.sin(t1), h)
        v = np.copy(h)
        np.add(v, t2, v)
        self.array_sin(v)
        np.power(v, 2, v)

        self.hsv_array[:, 0] = h
        self.hsv_array[:, 1] = 1
        self.hsv_array[:, 2] = v
