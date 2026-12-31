import logging
from typing import Annotated, ClassVar

import numpy as np
from pydantic import Field

from ledfx.color import parse_color
from ledfx.configuration.fields import CoercedFloat, Color, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import FLASHING_NOTE
from ledfx.effects.audio import AudioReactiveEffect, FrequencyRange
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.settings import UseGradient
from ledfx.utils import aggressive_top_end_bias

_LOGGER = logging.getLogger(__name__)


class Filter(AudioReactiveEffect, GradientEffect):
    NAME = "Filter"
    CATEGORY = "Simple"
    SUMMARY = (
        "The whole light in one color, which gets brighter with the bass. "
        f"{FLASHING_NOTE}"
    )
    SEARCH_WORDS = ("pulse", "flash", "throb", "solid")
    HIDDEN_KEYS: ClassVar[list[str]] = [
        "background_color",
        "background_brightness",
        "blur",
        "mirror",
        "flip",
        # we can't use gradient_roll as it is not time invariant
        "gradient_roll",
        "gradient_roll_bass",
    ]

    class Config(GradientEffect.Config):
        color: Annotated[
            Color,
            InForms(
                help="The color of the whole light. It has no effect while Use the "
                "gradient is on."
            ),
        ] = Field("#FF0000", description="Simple color selector")
        frequency_range: FrequencyRange = Field(
            "Lows (beat+bass)", description="Frequency range for derived brightness"
        )
        use_gradient: UseGradient = Field(
            False, description="Use gradient instead of color"
        )
        roll_speed: Annotated[
            CoercedFloat,
            InForms(
                title="Color speed",
                help="How fast the light goes through the gradient: at 1 in a second, "
                "near 0 in a minute. At 0 it keeps the first color. Only works with "
                "Use the gradient.",
            ),
        ] = Field(
            0.0,
            description="0= no gradient roll, range 60 secs to 1 sec",
            ge=0.0,
            le=1.0,
        )
        boost: Annotated[
            CoercedFloat,
            InForms(
                title="Brightness boost",
                help="Makes medium-loud sounds brighter too. At 0, brightness simply "
                "follows loudness.",
                percent_of=1,
            ),
        ] = Field(
            0.0,
            description="Boost the brightness of the effect on a parabolic curve",
            ge=0.0,
            le=1.0,
        )

    config = TypedConfig(Config)

    def on_activate(self, pixel_count):
        self.filtered_power = 0

    def config_updated(self, config):
        super().config_updated(config)
        self.power_func = self.POWER_FUNCS_MAPPING[self.config.frequency_range]
        self.color = np.array(parse_color(self.config.color))
        self.use_gradient = self.config.use_gradient
        self.roll_speed = self.config.roll_speed
        if self.roll_speed > 0:
            # ranging time from 20 to 1 seconds
            self.roll_time = (1 - self.roll_speed) * 59 + 1
        self.boost = self.config.boost

    def audio_data_updated(self, data):
        self.filtered_power = getattr(data, self.power_func)()

    def render(self):

        if self.use_gradient:
            if self.roll_speed > 0:
                # some mod magic to get a value between 0 and 1 according to time passed
                gradient_index = (self.now % self.roll_time) / self.roll_time
            else:
                gradient_index = 0
            color = self.get_gradient_color(gradient_index)
        else:
            color = self.color

        boosted = aggressive_top_end_bias(self.filtered_power, self.boost)

        # just fill the pixels to the selected color multiplied by the brightness
        # we don't care if it is a single pixel or a massive matrix!
        self.pixels[:] = color * boosted
