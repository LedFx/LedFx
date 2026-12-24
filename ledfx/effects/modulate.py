import logging
from typing import Annotated, Literal

import numpy as np
from pydantic import Field

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import Effect

_LOGGER = logging.getLogger(__name__)
_rate = 60


@Effect.no_registration
class ModulateEffect(Effect):
    """
    Extension of TemporalEffect that applies brightness modulation
    over the strip. This is intended to allow more static effects like
    Gradient or single_color to have some visual movement.
    """

    # _thread_active = False
    # _thread = None

    class Config(Effect.Config):
        modulate: Annotated[
            bool,
            InForms(
                title="Moving brightness",
                help="A part of the light is darker, and that part moves by itself, "
                "whatever the music does.",
            ),
        ] = Field(False, description="Brightness modulation")
        modulation_effect: Annotated[
            Literal["sine", "breath"],
            InForms(
                title="Pattern of the brightness",
                help="How it moves, while Moving brightness is on.",
                choice_help={
                    "sine": "Bright and dark run along the light.",
                    "breath": "The lit part grows and shrinks.",
                },
            ),
        ] = Field("sine", description="Choose an animation")
        modulation_speed: Annotated[
            CoercedFloat,
            InForms(
                title="Speed of the brightness",
                help="How fast it moves, while Moving brightness is on.",
            ),
        ] = Field(0.5, description="Animation speed", ge=0.01, le=1)

    config = TypedConfig(Config)

    def config_updated(self, config):
        super().config_updated(config)
        self._counter: float = 0

        # temporal array for breathing cycle
        self._breath_cycle = np.linspace(0, 9, 9 * _rate)
        self._breath_cycle[: 3 * _rate] = (
            0.4 * np.sin(self._breath_cycle[: 3 * _rate] - (np.pi / 2)) + 0.6
        )
        self._breath_cycle[3 * _rate :] = (
            np.exp(3 - self._breath_cycle[3 * _rate :]) + 0.2
        )

    def modulate(self, pixels):
        """
        Call this function from the effect
        """
        if not self.config.modulate:
            return pixels

        if self.config.modulation_effect == "sine":
            self._counter += (
                0.1 * self.config.modulation_speed / np.pi * self.steps_passed
            )
            self._counter %= 2 * np.pi
            overlay = np.linspace(
                self._counter + np.pi, self._counter, self.pixel_count
            )
            overlay = np.tile(0.3 * np.sin(overlay) + 0.4, (3, 1)).T
            return pixels * overlay

        elif self.config.modulation_effect == "breath":
            self._counter += self.config.modulation_speed * self.steps_passed
            self._counter %= 9 * _rate - 1

            pixels[
                int(self._breath_cycle[int(self._counter)] * self.pixel_count) :,
                :,
            ] = 0
            return pixels

        else:
            # LOG that unknown mode selected somehow?
            return pixels
