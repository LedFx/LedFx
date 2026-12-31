from typing import Annotated

import numpy as np
from pydantic import Field

from ledfx.color import parse_color
from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import Mirror
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.settings import BassColor, Blur, HighsColor, MidsColor


class ScrollAudioEffect(AudioReactiveEffect):
    NAME = "Scroll+"
    CATEGORY = "Classic"
    SUMMARY = (
        "Streaks for bass, mids and highs that take the same time to cross a light, "
        "however long it is."
    )
    SEARCH_WORDS = ("waves", "flow", "trail", "stream")
    USES_MELBANK_RANGE = True

    class Config(AudioReactiveEffect.Config):
        blur: Blur = Field(3.0, description="Amount to blur the effect", ge=0.0, le=10)
        mirror: Mirror = Field(True, description="Mirror the effect")
        scroll_per_sec: Annotated[
            CoercedFloat,
            InForms(
                title="Speed",
                help="How fast the streaks run: at 1 they cross the light in a "
                "second, at 0.5 in two.",
            ),
        ] = Field(0.7, description="Device width to scroll per second", ge=0.01, le=2)
        decay_per_sec: Annotated[
            CoercedFloat,
            InForms(
                title="Fade speed",
                help="How fast the streaks fade while they run. At 0 they stay bright "
                "to the end.",
            ),
        ] = Field(
            0.5,
            description="Decay rate of the scroll per second, kind of",
            ge=0.0,
            le=2.0,
        )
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
        self.pixels_incremental: float = 0

    def config_updated(self, config):
        super().config_updated(config)
        self.lows_color = np.array(parse_color(self.config.color_lows), dtype=float)
        self.mids_color = np.array(parse_color(self.config.color_mids), dtype=float)
        self.high_color = np.array(parse_color(self.config.color_high), dtype=float)

        self.lows_cutoff = self.config.threshold / 10
        self.mids_cutoff = self.config.threshold / 8
        self.high_cutoff = self.config.threshold / 7
        self.speed = self.config.scroll_per_sec
        self.decay = self.config.decay_per_sec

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
        # as an amount of the speed setting for seconds for 1 full shift
        speed_factor = self.passed * self.speed
        decay_factor = self.passed * self.decay * 3

        # increment and split out whole pixels to act on
        self.pixels_incremental += speed_factor * self.pixel_count
        pixels_shift = int(self.pixels_incremental)
        self.pixels_incremental -= pixels_shift

        # Roll the effect and apply the decay
        pixels_shift = min(pixels_shift, self.pixel_count)

        if pixels_shift > 0:
            self.pixels[pixels_shift:, :] = self.pixels[:-pixels_shift, :]

        self.pixels *= min(1, max(0, 1 - decay_factor))

        if pixels_shift > 0:
            self.pixels[:pixels_shift] = self.lows_color * self.intensities[0]
            self.pixels[:pixels_shift] += self.mids_color * self.intensities[1]
            self.pixels[:pixels_shift] += self.high_color * self.intensities[2]
