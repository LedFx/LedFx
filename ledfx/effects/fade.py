from typing import Annotated, ClassVar

import numpy as np
from pydantic import Field

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.temporal import TemporalEffect


class FadeEffect(TemporalEffect, GradientEffect):
    """
    Fades through the colors of a gradient
    """

    NAME = "Fade"
    CATEGORY = "Non-Reactive"
    SUMMARY = (
        "The whole light goes slowly from one color to the next, whatever the "
        "music does."
    )
    SEARCH_WORDS = ("mood", "calm", "relax", "ambient", "transition")
    HIDDEN_KEYS: ClassVar[list[str]] = ["gradient_roll", "gradient_roll_bass"]

    class Config(TemporalEffect.Config, GradientEffect.Config):
        speed: Annotated[
            CoercedFloat,
            InForms(
                help="How fast the light goes through the gradient. At 1 it takes "
                "about a minute from one end to the other."
            ),
        ] = Field(0.5, description="Rate of change of color", ge=0.1, le=10)

    config = TypedConfig(Config)

    def config_updated(self, config):
        super().config_updated(config)
        self.idx = 0
        self.forward = True

    def on_activate(self, pixel_count):
        pass

    def effect_loop(self):
        self.idx += 0.0015 * self.steps_passed
        if self.idx > 1:
            self.idx = 1
            self.forward = not self.forward
        self.idx = self.idx % 1

        if self.forward:
            i = self.idx
        else:
            i = 1 - self.idx

        color = self.get_gradient_color(i)
        self.pixels = np.tile(color, (self.pixel_count, 1))
