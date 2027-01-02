from typing import Annotated, Literal

import numpy as np
from pydantic import Field

from ledfx.color import parse_color
from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import Mirror
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.settings import BassColor, Blur, HighsColor, MidsColor


class EnergyAudioEffect(AudioReactiveEffect):
    NAME = "Energy"
    CATEGORY = "Classic"
    SUMMARY = (
        "Three colors, for bass, mids and highs, that each reach further as their part "
        "of the sound gets louder."
    )
    SEARCH_WORDS = ("volume", "level", "meter", "pulse", "bar")
    USES_MELBANK_RANGE = True

    class Config(AudioReactiveEffect.Config):
        blur: Blur = Field(4.0, description="Amount to blur the effect", ge=0.0, le=10)
        mirror: Mirror = Field(True, description="Mirror the effect")
        color_cycler: Annotated[
            bool,
            InForms(
                title="New colors on the beat",
                help="On each beat, the bass, the mids or the highs get a new color, "
                "in turn.",
            ),
        ] = Field(False, description="Change colors in time with the beat")
        color_lows: BassColor = Field(
            "#FF0000", description="Color of low, bassy sounds"
        )
        color_mids: MidsColor = Field("#00FF00", description="Color of midrange sounds")
        color_high: HighsColor = Field("#0000FF", description="Color of high sounds")
        sensitivity: Annotated[
            CoercedFloat,
            InForms(
                title="Response speed",
                help="How fast the colors follow the sound. Higher is livelier, "
                "lower is calmer.",
            ),
        ] = Field(
            0.6, description="Responsiveness to changes in sound", ge=0.3, le=0.99
        )
        mixing_mode: Annotated[
            Literal["additive", "overlap"],
            InForms(
                title="Where the colors meet",
                help="What you see where two of them reach the same LEDs.",
            ),
        ] = Field("additive", description="Mode of combining each frequencies' colors")

    config = TypedConfig(Config)

    color_cycler = 0
    _colors_from: tuple[object, ...] = ()  # the settings that the colors are from

    def on_activate(self, pixel_count):
        self.p = np.zeros((pixel_count, 3))
        self.beat_now = False
        self.lows_idx = 0
        self.mids_idx = 0
        self.highs_idx = 0

        # make sure the p_filter is flushed from prior lifecycles
        # prevent crashes from segment edit / led count changes
        if self._p_filter is not None:
            self._p_filter.value = None

    def config_updated(self, config):
        super().config_updated(config)
        # scale decay value between 0.1 and 0.2
        decay_sensitivity = (self.config.sensitivity - 0.1) * 0.7
        self._p_filter = self.create_filter(
            alpha_decay=decay_sensitivity,
            alpha_rise=self.config.sensitivity,
        )

        lows, mids, high = (
            self.config.color_lows,
            self.config.color_mids,
            self.config.color_high,
        )
        colors_from = (lows, mids, high, self.config.color_cycler)
        if colors_from != self._colors_from:  # else the cycler goes on with its own
            self._colors_from = colors_from
            self.lows_color = np.array(parse_color(lows), dtype=float)
            self.mids_color = np.array(parse_color(mids), dtype=float)
            self.high_color = np.array(parse_color(high), dtype=float)

        self._multiplier = 1.6 - self.config.blur / 17

    def audio_data_updated(self, data):
        # Calculate the low, mids, and high indexes scaling based on the pixel
        # count

        self.lows_idx, self.mids_idx, self.highs_idx = (
            int(self._multiplier * self.pixel_count * np.mean(i))
            for i in self.melbank_thirds(filtered=False)
        )
        # Until the next frame, which may be several blocks of audio away.
        self.beat_now = self.beat_now or data.volume_beat_now()

    def render(self):
        if self.config.color_cycler and self.beat_now:
            # Cycle between 0,1,2 for lows, mids and highs
            self.color_cycler = (self.color_cycler + 1) % 3

            self.beat_now = False

            colors = self._ledfx.palette.colors_to_cycle_through()
            color = parse_color(np.random.choice(colors))

            if self.color_cycler == 0:
                self.lows_color = color
            elif self.color_cycler == 1:
                self.mids_color = color
            elif self.color_cycler == 2:
                self.high_color = color

        # Build the new energy profile based on the mids, highs and lows setting
        # the colors as red, green, and blue channel respectively
        self.p[:, :] = 0
        if self.config.mixing_mode == "additive":
            self.p[: self.lows_idx] = self.lows_color
            self.p[: self.mids_idx] += self.mids_color
            self.p[: self.highs_idx] += self.high_color
        elif self.config.mixing_mode == "overlap":
            self.p[: self.lows_idx] = self.lows_color
            self.p[: self.mids_idx] = self.mids_color
            self.p[: self.highs_idx] = self.high_color

        # Filter and update the pixel values
        self.pixels = self._p_filter.update(self.p, self.steps_passed)
