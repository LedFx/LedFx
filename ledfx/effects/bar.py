from typing import Annotated, ClassVar, Literal

import numpy as np
from pydantic import Field

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.settings import ColorStep, EaseMethod


class BarAudioEffect(AudioReactiveEffect, GradientEffect):
    NAME = "Bar"
    CATEGORY = "BPM"
    SUMMARY = (
        "A block of color that wipes or bounces along the light in time with the beat."
    )
    SEARCH_WORDS = ("sweep", "tempo", "rhythm", "line")
    HIDDEN_KEYS: ClassVar[list[str]] = ["gradient_roll", "gradient_roll_bass"]

    class Config(GradientEffect.Config):
        mode: Annotated[
            Literal["bounce", "wipe", "in-out"],
            InForms(help="How the bar runs along the light."),
        ] = Field("wipe", description="Choose from different animations")
        ease_method: EaseMethod = Field(
            "ease_out", description="Acceleration profile of bar"
        )
        color_step: ColorStep = Field(
            0.125, description="Amount of color change per beat", ge=0.0625, le=0.5
        )
        beat_skip: Annotated[
            Literal["none", "odds", "even"],
            InForms(title="Skip beats", help="The light stays dark on these beats."),
        ] = Field("none", description="Skips odd or even beats")
        beat_offset: Annotated[
            CoercedFloat,
            InForms(
                title="Shift against the beat",
                help="Shows everything earlier: at 50%, by half a beat.",
                percent_of=1,
            ),
        ] = Field(0, description="Offset the beat", ge=0.0, le=1.0)
        # if add 4, to skip every bar, a bit of extra work is required in audio.py
        skip_every: Annotated[
            Literal[1, 2],
            InForms(
                title="Beats to skip in a row",
                help="With 2, the light is dark for two beats, then lit for two.",
            ),
        ] = Field(1, description="If skipping beats, skip every")
        invert: Annotated[
            bool,
            InForms(
                title="Swap the two halves",
                help="Runs the two beats of the movement in the other order. Of two "
                "Bars that start together, one then fills while the other empties.",
            ),
        ] = Field(
            False,
            description="Swap the two beats of the animation, to run opposite to a Bar that starts at the same time",
        )

    config = TypedConfig(Config)

    def on_activate(self, pixel_count):
        self.beat_oscillator = 0
        self.phase = 0
        self.color_idx = 0
        self.bar_len = 0.3
        self.beat_count = 0
        self.last_beat = 0.0

    @property
    def shown_phase(self) -> int:
        """Which of the animation's two beats to draw: 0 or 1."""
        return 1 - self.phase if self.config.invert else self.phase

    def audio_data_updated(self, data):
        # Run linear beat oscillator through easing method
        self.beat_oscillator = data.beat_oscillator()
        self.beat_oscillator = (self.beat_oscillator + self.config.beat_offset) % 1.0
        self.beat_count = data.beat_counter

        # color change and phase
        if self.last_beat > 0.2 and self.beat_oscillator < 0.1:
            self.phase = 1 - self.phase  # flip flop 0->1, 1->0
            if self.shown_phase == 0:
                # 8 colors, 4 beats to a bar
                self.color_idx += self.config.color_step
                self.color_idx = self.color_idx % 1  # loop back to zero

        self.last_beat = self.beat_oscillator

    def render(self):
        if self.config.ease_method == "ease_in_out":
            x = 0.5 * np.sin(np.pi * (self.beat_oscillator - 0.5)) + 0.5
        elif self.config.ease_method == "ease_in":
            x = self.beat_oscillator**2
        elif self.config.ease_method == "ease_out":
            x = -((self.beat_oscillator - 1) ** 2) + 1
        elif self.config.ease_method == "linear":
            x = self.beat_oscillator

        phase = self.shown_phase
        # Compute position of bar start and stop
        if self.config.mode == "wipe":
            if phase == 0:
                bar_end = x
                bar_start = 0
            else:
                bar_end = 1
                bar_start = x

        elif self.config.mode == "bounce":
            x = x * (1 - self.bar_len)
            if phase == 0:
                bar_end = x + self.bar_len
                bar_start = x
            else:
                bar_end = 1 - x
                bar_start = 1 - (x + self.bar_len)

        elif self.config.mode == "in-out":
            if phase == 0:
                bar_end = x
                bar_start = 0
            else:
                bar_end = 1 - x
                bar_start = 0

        # Construct the bar
        color = self.get_gradient_color(self.color_idx)
        if self.config.beat_skip != "none" and (
            (
                (self.beat_count == 0 or self.beat_count == 1)
                if (self.config.skip_every == 2)
                else not self.beat_count % 2
            )
            == (self.config.beat_skip == "even")
        ):
            color = np.array([0, 0, 0])

        self.pixels = np.zeros(np.shape(self.pixels))
        self.pixels[
            int(self.pixel_count * bar_start) : int(self.pixel_count * bar_end),
            :,
        ] = color
