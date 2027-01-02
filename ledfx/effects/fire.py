from typing import Annotated

import numpy as np
from pydantic import Field

from ledfx.configuration.fields import CoercedFloat, CoercedInt, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import STEPS_A_SECOND, USUAL_FRAMES_IN_A_STEP
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.hsv_effect import HSVEffect


class Fire(AudioReactiveEffect, HSVEffect):
    NAME = "Fire"
    CATEGORY = "Atmospheric"
    SUMMARY = "Flames that burn on their own and flare up with the bass."
    SEARCH_WORDS = ("campfire", "candle", "fireplace", "cozy")

    class Config(HSVEffect.Config):
        speed: Annotated[
            CoercedFloat,
            InForms(
                help="How fast the sparks run along the light. Higher is faster, and "
                "the flames reach further."
            ),
        ] = Field(0.04, ge=0.00001, le=0.5)
        color_shift: Annotated[
            CoercedFloat,
            InForms(
                title="Color shift",
                help="Where in the gradient the flames take their colors from: 0% is "
                "its start, 50% its middle, and 100% its start again.",
                percent_of=1,
            ),
        ] = Field(0.15, ge=0, le=1)
        intensity: Annotated[
            CoercedInt,
            InForms(
                title="Sparks",
                help="How many sparks burn at the same time. More of them make a "
                "brighter fire.",
            ),
        ] = Field(8, ge=1, le=30)
        fade_chance: Annotated[
            CoercedFloat,
            InForms(
                title="Fade speed of the sparks",
                help="How soon a spark goes out to make way for a new one. Higher is "
                "brighter near the start of the light; lower lets sparks run further.",
            ),
        ] = Field(0.5, ge=0.05, le=1.0)

    config = TypedConfig(Config)

    cooling = 0.95
    _lows_power = 0.0
    sparks = np.zeros(0, dtype=np.float32)
    sparkX = np.zeros(0, dtype=np.float32)

    def on_activate(self, pixel_count):
        self.spark_pixels = np.zeros(pixel_count, dtype=np.float32)
        self.h = np.zeros(pixel_count, dtype=np.float32)
        self.s = np.zeros(pixel_count, dtype=np.float32)
        self.v = np.zeros(pixel_count, dtype=np.float32)

    def config_updated(self, config):
        super().config_updated(config)
        # In a step, from that in a usual frame.
        self.fade_chance = (
            1 - (1 - self.config.fade_chance / 10) ** USUAL_FRAMES_IN_A_STEP
        )
        self._lows_filter = self.create_filter(alpha_decay=0.05, alpha_rise=0.99)
        self._set_speed()

        self.spark_count = self.config.intensity
        self.color_shift = self.config.color_shift
        if len(self.sparks) != self.spark_count:
            # Those that burn go on.
            sparks = np.zeros(self.spark_count, dtype=np.float32)
            places = np.random.uniform(0, 5, size=self.spark_count).astype(np.float32)
            burning = self.sparks[: self.spark_count]
            sparks[: len(burning)] = burning
            places[: len(burning)] = self.sparkX[: self.spark_count]
            self.sparks, self.sparkX = sparks, places

    def audio_data_updated(self, data):
        self._lows_power = self._lows_filter.update(
            np.mean(data.lows_power(filtered=False))
        )
        self.cooling = 0.75 + self._lows_power * 0.25
        self._set_speed()

    def _set_speed(self) -> None:
        self.speed = self.config.speed + self._lows_power * 0.01

    def _burn(self) -> None:
        """One step of the fire."""
        delta_scaled = 1000 / STEPS_A_SECOND * self.speed

        pixels = self.spark_pixels
        np.multiply(pixels, self.cooling**USUAL_FRAMES_IN_A_STEP, out=pixels)

        # Vectorized heat diffusion
        if self.pixel_count > 5:
            pixels[5:] = (
                pixels[4:-1] + pixels[3:-2] + pixels[2:-3] * 2 + pixels[1:-4] * 3
            ) / 7

        sparks = self.sparks
        sparkX = self.sparkX
        pixel_limit = self.pixel_count

        # Reset dead sparks
        dead_sparks = sparks <= 0
        sparks[dead_sparks] = np.random.uniform(
            0.5, 1.0, size=np.count_nonzero(dead_sparks)
        )
        sparkX[dead_sparks] = np.random.uniform(
            0, 5, size=np.count_nonzero(dead_sparks)
        )

        # Advance sparks
        step = sparks**2 * delta_scaled * (pixel_limit / 100)
        sparkX += step

        # Fade chance from config simulates lifetime flicker
        random_fade_mask = np.random.rand(self.spark_count) < self.fade_chance
        reset_mask = (sparkX >= pixel_limit) | random_fade_mask
        sparks[reset_mask] = 0
        sparkX[reset_mask] = 0

        # Heat up pixels where sparks pass
        for i in range(self.spark_count):
            j_start = int(sparkX[i] - step[i])
            j_end = int(sparkX[i])
            if j_end > j_start:
                j_range = np.clip(np.arange(j_start, j_end), 0, pixel_limit - 1)
                pixels[j_range] += np.clip(1 - sparks[i] * 0.4, 0, 1) * 0.5

    def render_hsv(self):
        for _ in range(self.whole_steps()):
            self._burn()

        # Map to HSV
        pixels = self.spark_pixels
        np.power(pixels, 2, out=self.h)
        np.clip(self.h, 0, 1, out=self.h)
        np.multiply(self.h, 0.1, out=self.h)
        np.add(self.h, self.color_shift, out=self.h)

        np.subtract(pixels, 1, out=self.s)
        np.multiply(self.s, 2, out=self.s)
        np.subtract(1, self.s, out=self.s)

        np.multiply(pixels, 2, out=self.v)

        # Heat has no upper limit; saturation and value end at 0 and 1.
        self.hsv_array[:, 0] = self.h
        self.hsv_array[:, 1] = np.clip(self.s, 0, 1)
        self.hsv_array[:, 2] = np.clip(self.v, 0, 1)
