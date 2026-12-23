from typing import Annotated, ClassVar, Literal

import numpy as np
from pydantic import Field

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.gradient import GradientEffect


class MultiBarAudioEffect(AudioReactiveEffect, GradientEffect):
    NAME = "Multicolor Bar"
    CATEGORY = "BPM"
    SUMMARY = "Two colors that push each other along the light in time with the beat."
    SEARCH_WORDS = ("wipe", "sweep", "tempo", "rhythm")
    HIDDEN_KEYS: ClassVar[list[str]] = ["gradient_roll", "gradient_roll_bass"]

    class Config(GradientEffect.Config):
        mode: Annotated[
            Literal["cascade", "wipe"],
            InForms(
                help="Where each new color comes in.",
                labels={
                    "cascade": "Always from the start",
                    "wipe": "From each end in turn",
                },
            ),
        ] = Field("wipe", description="Choose from different animations")
        ease_method: Literal["ease_in_out", "ease_in", "ease_out", "linear"] = Field(
            "linear", description="Acceleration profile of bar"
        )
        color_step: CoercedFloat = Field(
            0.125, description="Amount of color change per beat", ge=0.0625, le=0.5
        )

    config = TypedConfig(Config)

    def on_activate(self, pixel_count):
        self.beat_oscillator = 0
        self.beat_now = 0
        self.phase = 0
        self.color_idx = 0

    def audio_data_updated(self, data):
        # Run linear beat oscillator through easing method
        self.beat_oscillator, self.beat_now = (
            data.beat_oscillator(),
            data.bpm_beat_now(),
        )

        # color change and phase
        if self.beat_now:
            self.phase = 1 - self.phase  # flip flop 0->1, 1->0
            # 8 colors, 4 beats to a bar
            self.color_idx += self.config.color_step
            self.color_idx = self.color_idx % 1  # loop back to zero

    def render(self):
        # Run linear beat oscillator through easing method
        if self.config.ease_method == "ease_in_out":
            x = 0.5 * np.sin(np.pi * (self.beat_oscillator - 0.5)) + 0.5
        elif self.config.ease_method == "ease_in":
            x = self.beat_oscillator**2
        elif self.config.ease_method == "ease_out":
            x = -((self.beat_oscillator - 1) ** 2) + 1
        elif self.config.ease_method == "linear":
            x = self.beat_oscillator

        color_fg = self.get_gradient_color(self.color_idx)
        color_bkg = self.get_gradient_color(
            (self.color_idx + self.config.color_step) % 1
        )

        # Compute position of bar start and stop
        if self.config.mode == "wipe":
            if self.phase == 0:
                idx = x
            elif self.phase == 1:
                idx = 1 - x
                color_fg, color_bkg = color_bkg, color_fg

        elif self.config.mode == "cascade":
            idx = x

        # Construct the array
        self.pixels[: int(self.pixel_count * idx), :] = color_bkg
        self.pixels[int(self.pixel_count * idx) :, :] = color_fg
