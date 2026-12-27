import logging
from typing import Annotated

import numpy as np
import numpy.typing as npt
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import Mirror
from ledfx.effects.audio import AudioReactiveEffect, FrequencyRange
from ledfx.effects.hsv_effect import HSVEffect
from ledfx.effects.math import mod_1
from ledfx.effects.settings import BackgroundColor, Blur

_LOGGER = logging.getLogger(__name__)


class BladePowerPlus(AudioReactiveEffect, HSVEffect):
    NAME = "Blade Power+"
    CATEGORY = "Classic"
    SUMMARY = "A bar of many colors that jumps out with the bass, then fades."
    SEARCH_WORDS = ("volume", "level", "meter", "kick")

    class Config(HSVEffect.Config):
        mirror: Mirror = Field(False, description="Mirror the effect")
        blur: Blur = Field(2, description="Amount to blur the effect", ge=0.0, le=10)
        decay: Annotated[
            CoercedFloat,
            InForms(
                title="Afterglow",
                help="How long the bar glows after a beat. Higher is longer.",
                percent_of=1,
            ),
        ] = Field(0.7, description="Rate of color decay", ge=0, le=1)
        multiplier: Annotated[
            CoercedFloat,
            InForms(
                title="Reactivity",
                help="How far the bar jumps with the sound. At 0 there is none.",
                percent_of=1,
            ),
        ] = Field(
            0.5, description="Make the reactive bar bigger/smaller", ge=0.0, le=1.0
        )
        background_color: BackgroundColor = Field(
            "#000000", description="Color of Background"
        )
        frequency_range: FrequencyRange = Field(
            "Lows (beat+bass)", description="Frequency range for the beat detection"
        )

    config = TypedConfig(Config)

    def on_activate(self, pixel_count):
        self.bar = 0
        # Whether a frame has shown the bar.
        self._bar_shown = True
        # The color of each pixel at full brightness, the gradient it is from, and
        # which color of the gradient it is.
        self._colors: npt.NDArray[np.float64] | None = None
        self._colors_of: npt.NDArray[np.float64] | None = None
        self._places: npt.NDArray[np.intp] | None = None

    def config_updated(self, config):
        super().config_updated(config)
        self._colors = self._places = None  # fix_hues may have changed
        self.power_func = self.POWER_FUNCS_MAPPING[self.config.frequency_range]

    def audio_data_updated(self, data):
        # Get filtered bar power
        bar = getattr(data, self.power_func)() * self.config.multiplier * 2
        # The highest since the last frame: a light that draws less often than
        # audio comes shows a short peak too.
        self.bar = bar if self._bar_shown else max(self.bar, bar)
        self._bar_shown = False

    @override
    def render(self) -> None:
        """What HSVEffect.render would draw. Here the hue of a pixel stays the same,
        at full saturation, so its color is looked up when the gradient changes and
        not in each frame."""
        self._assert_gradient()
        curve = self._gradient_curve
        assert curve is not None
        if self._places is None:
            self._places = self._places_in_the_gradient()
        if self._colors is None or self._colors_of is not curve:
            self._colors = np.take(curve.T, self._places, axis=0)
            self._colors_of = curve

        bar_idx = int(self.bar * self.pixel_count)
        brightness = self.hsv_array[:, 2:]
        brightness *= self.still_there(self.config.decay / 2 + 0.45)
        brightness[:bar_idx] = 1
        self._bar_shown = True

        np.multiply(self._colors, brightness, out=self.pixels)
        self.roll_gradient()

    def _places_in_the_gradient(self) -> npt.NDArray[np.intp]:
        """Which of the gradient's colors each pixel has."""
        hues = np.linspace(0, 1, self.pixel_count)
        if self.config.fix_hues:
            self.fix_hue_fast(hues)
        mod_1(hues, out=hues)
        return np.floor(hues * (self.gradient_pixel_count - 1)).astype(np.intp)
