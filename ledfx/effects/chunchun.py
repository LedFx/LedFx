"""Chunchun: birds that fly to and fro along the light in a sine wave.

After the effect of the same name by Aircoookie in WLED v0.14.4 (mode_chunchun in
https://github.com/Aircoookie/WLED/blob/v0.14.4/wled00/FX.cpp), the last versions
under the MIT license: Copyright (c) 2016 Christian Schwinne. @stibbetts ported it
to LedFx first, in #1814. That the birds follow the sound is LedFx's own.
"""

from typing import Annotated

import numpy as np
from pydantic import Field
from typing_extensions import override  # typing.override is Python 3.12+

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.audio import (
    AudioAnalysisSource,
    AudioReactiveEffect,
    FrequencyRange,
)
from ledfx.effects.gradient import GradientEffect

# Waves a second at speed 1: WLED counts 65536 a wave, and 14 a millisecond at its
# default speed.
WAVES_A_SECOND = 14_000 / 65_536


class Chunchun(AudioReactiveEffect, GradientEffect):
    NAME = "Chunchun"
    CATEGORY = "Atmospheric"
    SUMMARY = "Little birds that fly back and forth in a wave, faster with the bass."
    SEARCH_WORDS = ("flock", "swarm", "dots", "pendulum", "wled")

    class Config(GradientEffect.Config):
        speed: Annotated[
            CoercedFloat,
            InForms(
                help="How fast the birds fly when it is quiet. At 1 they are back "
                "after about 5 seconds."
            ),
        ] = Field(1.0, description="Speed of the birds", ge=0.1, le=10.0)
        gap_size: Annotated[
            CoercedFloat,
            InForms(
                help="How far apart the birds are. At 0% they all fly as one, and at "
                "100% they are spread over the whole wave.",
                percent_of=1,
            ),
        ] = Field(0.5, description="Part of the wave the birds take up", ge=0.0, le=1.0)
        trail: Annotated[
            CoercedFloat,
            InForms(
                title="Afterglow",
                help="How long the light behind each bird glows. At 0% it goes out "
                "at once.",
                percent_of=1,
            ),
        ] = Field(0.2, description="How much of the last frame stays", ge=0.0, le=0.95)
        frequency_range: FrequencyRange = Field(
            "Lows (beat+bass)", description="Frequency range the birds follow"
        )
        reactivity: Annotated[
            CoercedFloat,
            InForms(
                help="How much faster the birds fly when the sound is louder. At 0 "
                "they ignore it.",
            ),
        ] = Field(2.0, description="How much the sound speeds up", ge=0.0, le=5.0)

    config = TypedConfig(Config)

    def on_activate(self, pixel_count: int) -> None:
        self.wave = 0.0
        self.power = 0.0

    @override
    def config_updated(self, config: object) -> None:
        super().config_updated(config)
        self.power_func = self.POWER_FUNCS_MAPPING[self.config.frequency_range]

    @override
    def audio_data_updated(self, data: AudioAnalysisSource) -> None:
        self.power = getattr(data, self.power_func)()

    @override
    def render(self) -> None:
        speed = self.config.speed * (1.0 + self.config.reactivity * self.power)
        flown = self.passed * WAVES_A_SECOND * speed
        self.wave = (self.wave + flown) % 1.0

        # Each bird follows the one before it.
        count = 2 + self.pixel_count // 8
        birds = np.arange(count)
        behind = (birds + 1) * self.config.gap_size / count
        colors = self.get_gradient_color_vectorized1d(birds / count)

        before = np.zeros((self.pixel_count, 3)) if self.pixels is None else self.pixels
        pixels = before * self.still_there(self.config.trail)
        if self.config.trail:
            self._draw_ways(pixels, behind, colors, min(flown, 1.0))
        # Of several birds on one LED, numpy keeps the last, as WLED does.
        pixels[self._leds_at(behind)] = colors
        self.pixels = pixels
        self.roll_gradient()

    def _leds_at(self, behind: np.ndarray) -> np.ndarray:
        """The LEDs so far behind the start of the flock, in waves."""
        places = (np.sin(2 * np.pi * (self.wave - behind)) + 1) / 2 * self.pixel_count
        return np.minimum(places.astype(int), self.pixel_count - 1)

    def _draw_ways(
        self, pixels: np.ndarray, behind: np.ndarray, colors: np.ndarray, flown: float
    ) -> None:
        """Light the way of each bird since the last frame, at most back to the next
        bird: with many LEDs a bird passes several of them in a frame."""
        # The birds are fastest in the middle, with pi * pixel_count LEDs a wave.
        ago = np.arange(0.0, flown, 1 / (4 * self.pixel_count))[::-1]
        light = self.still_there(self.config.trail) ** (ago / flown)
        # The oldest first, so that the newest light shows where ways cross. Past the
        # next bird's place, only the last one goes on, as it has no next one.
        together = ago < self.config.gap_size / len(behind)
        for birds, then in ((slice(-1, None), ~together), (slice(None), together)):
            leds = self._leds_at(np.add.outer(ago[then], behind[birds]))
            pixels[leds] = np.multiply.outer(light[then], colors[birds])
