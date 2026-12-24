from typing import Annotated

from pydantic import Field

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import fill_rainbow
from ledfx.effects.temporal import TemporalEffect


class RainbowEffect(TemporalEffect):
    NAME = "Rainbow"
    CATEGORY = "Non-Reactive"
    SUMMARY = (
        "All the colors of the rainbow run along the light, whatever the music does."
    )
    SEARCH_WORDS = ("spectrum", "colorful", "pride", "party", "cycle")

    class Config(TemporalEffect.Config):
        speed: Annotated[
            CoercedFloat,
            InForms(
                help="How fast the colors run along the light. At 1, each color "
                "comes back after 10 seconds."
            ),
        ] = Field(1.0, description="Speed of the effect", ge=0.1, le=20)
        frequency: Annotated[
            CoercedFloat,
            InForms(
                title="Rainbows",
                help="How many rainbows fit on the light. At 0.5 you see half of one.",
            ),
        ] = Field(1.0, description="Frequency of the effect curve", ge=0.1, le=64)

    config = TypedConfig(Config)

    _hue = 0.1

    def on_activate(self, pixel_count):
        pass

    def effect_loop(self):
        hue_delta = self.config.frequency / self.pixel_count
        self.pixels = fill_rainbow(self.pixels, self._hue, hue_delta)

        self._hue = self._hue + 0.01 * self.steps_passed
