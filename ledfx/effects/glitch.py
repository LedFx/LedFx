from typing import Annotated

import numpy as np
from pydantic import Field

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import USUAL_FRAME_RATE
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.hsv_effect import HSVEffect
from ledfx.effects.math import mod_1


class Glitch(AudioReactiveEffect, HSVEffect):
    NAME = "Glitch"
    CATEGORY = "Atmospheric"
    SUMMARY = (
        "Stripes in hard colors that spread from the middle, faster with the bass."
    )
    SEARCH_WORDS = ("distortion", "broken", "psychedelic", "pattern")

    class Config(HSVEffect.Config):
        speed: Annotated[
            CoercedFloat,
            InForms(
                help="How fast the stripes move by themselves. What the bass adds is "
                "up to Reactivity."
            ),
        ] = Field(0.5, description="Effect Speed modifier", ge=0.00001, le=10.0)
        reactivity: Annotated[
            CoercedFloat,
            InForms(
                help="How much speed the bass adds to the stripes. It is as much at "
                "every Speed.",
                percent_of=1,
            ),
        ] = Field(0.2, description="Audio Reactive modifier", ge=0.00001, le=1.0)
        saturation_threshold: Annotated[
            CoercedFloat,
            InForms(
                title="Strength of the colors",
                help="At 100% all colors are full. Lower lets some of them turn pale.",
                percent_of=1,
            ),
        ] = Field(
            1, description="Ensure the saturation is above this value", ge=0.0, le=1.0
        )

    config = TypedConfig(Config)

    def on_activate(self, pixel_count):
        self.i = np.arange(pixel_count, dtype=np.float64)
        self.i2 = np.linspace(0, 5, pixel_count)
        self.i3 = np.linspace(-1, 0, pixel_count)
        np.subtract(self.i, pixel_count / 2, out=self.i)
        np.divide(self.i, pixel_count, out=self.i)

    def audio_data_updated(self, data):
        self.lows_clock = data.lows_clock()

    def render_hsv(self):
        push = USUAL_FRAME_RATE * self.config.reactivity / self.config.speed

        t2 = self.sawtooth("t2", self.config.speed * 0.5, push)
        t1 = t2 * np.pi * 2
        t3 = self.sawtooth("t3", self.config.speed * 2.5, push)
        t4 = self.sawtooth("t4", self.config.speed * 1.0, push) * np.pi * 2
        t5 = self.sawtooth("t5", self.config.speed * 0.25, push)
        t6 = self.sawtooth("t6", self.config.speed * 10, push)

        h = np.copy(self.i)
        s1 = np.copy(self.i2)
        s2 = np.copy(self.i3)

        m = 0.3 + self.triangle(t2) * 0.2
        c = self.triangle(t3) * 10 + 4 * np.sin(t4)

        np.multiply(h, c, out=h)
        np.mod(h, m, out=h)
        np.add(h, np.sin(t1), out=h)
        np.add(t5, s1, out=s1)
        mod_1(s1, out=s1)
        self.array_triangle(s1)
        np.power(s1, 2, out=s1)
        np.subtract(t6, s2, out=s2)
        mod_1(s2, out=s2)
        self.array_triangle(s2)
        np.power(s2, 4, out=s2)
        np.multiply(s1, s2, out=s1)
        self.array_triangle(s1)
        np.subtract(1, s1, out=s1)
        # np.clip is slower than array slicing on large arrays
        s1[s1 < self.config.saturation_threshold] = self.config.saturation_threshold
        s1[s1 > 1] = 1
        self.hsv_array[:, 0] = h
        self.hsv_array[:, 1] = s1
        self.hsv_array[:, 2] = 1
