from typing import Annotated

import numpy as np
from pydantic import Field

from ledfx.color import parse_color
from ledfx.configuration.fields import CoercedFloat, CoercedInt, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import USUAL_FRAMES_IN_A_STEP, Mirror
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.settings import BassColor, Blur, HighsColor, MidsColor


class ScrollAudioEffect(AudioReactiveEffect):
    NAME = "Scroll"
    CATEGORY = "Classic"
    SUMMARY = (
        "Streaks that run along the light with every sound, in a different color for "
        "bass, mids and highs."
    )
    SEARCH_WORDS = ("waves", "flow", "trail", "stream")
    USES_MELBANK_RANGE = True

    class Config(AudioReactiveEffect.Config):
        blur: Blur = Field(3.0, description="Amount to blur the effect", ge=0.0, le=10)
        mirror: Mirror = Field(True, description="Mirror the effect")
        speed: Annotated[
            CoercedInt,
            InForms(
                help="How fast the streaks run along the light. Higher is faster, "
                "and they reach further before they fade."
            ),
        ] = Field(3, description="Speed of the effect", ge=1, le=10)
        decay: Annotated[
            CoercedFloat,
            InForms(
                title="Afterglow",
                help="How long the streaks glow while they run. At 100% they are as "
                "bright at the end as at the start.",
                percent_of=1,
            ),
        ] = Field(0.97, description="Decay rate of the scroll", ge=0.8, le=1.0)
        threshold: Annotated[
            CoercedFloat,
            InForms(
                help="Higher leaves out more of the quiet sounds. At 0 every sound "
                "shows.",
                percent_of=1,
            ),
        ] = Field(
            0.0,
            description="Cutoff for quiet sounds. Higher -> only loud sounds are detected",
            ge=0,
            le=1,
        )
        color_lows: BassColor = Field(
            "#FF0000", description="Color of low, bassy sounds"
        )
        color_mids: MidsColor = Field("#00FF00", description="Color of midrange sounds")
        color_high: HighsColor = Field("#0000FF", description="Color of high sounds")

    config = TypedConfig(Config)

    def on_activate(self, pixel_count):
        self.intensities = np.zeros(3)

    def config_updated(self, config):
        super().config_updated(config)
        # TODO: Determine how buffers based on the pixels should be
        # allocated. Technically there is no guarantee that the effect
        # is bound to a device while the config gets updated. Might need
        # to move to a model where effects are created for a device and
        # must be destroyed and recreated to be moved to another device.
        self.lows_color = np.array(parse_color(self.config.color_lows), dtype=float)
        self.mids_color = np.array(parse_color(self.config.color_mids), dtype=float)
        self.high_color = np.array(parse_color(self.config.color_high), dtype=float)

        self.lows_cutoff = self.config.threshold / 10
        self.mids_cutoff = self.config.threshold / 8
        self.high_cutoff = self.config.threshold / 7

    def audio_data_updated(self, data):
        # Divide the melbank into lows, mids and highs
        self.intensities = np.fromiter(
            (i.max() ** 2 for i in self.melbank_thirds()), float
        )
        np.clip(self.intensities, 0, 1, out=self.intensities)

        if self.intensities[0] < self.lows_cutoff:
            self.intensities[0] = 0
        if self.intensities[1] < self.mids_cutoff:
            self.intensities[1] = 0
        if self.intensities[2] < self.high_cutoff:
            self.intensities[2] = 0

    def render(self):
        pixels = self.pixels
        if pixels is None:
            return
        # Roll the effect and apply the decay
        speed = self.config.speed
        decay = self.config.decay**USUAL_FRAMES_IN_A_STEP
        for _ in range(self.whole_steps()):
            pixels[speed:, :] = pixels[:-speed, :]
            pixels *= decay

            pixels[:speed] = (
                self.lows_color * self.intensities[0]
                + self.mids_color * self.intensities[1]
                + self.high_color * self.intensities[2]
            )
