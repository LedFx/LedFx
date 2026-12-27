import random
from typing import Annotated, ClassVar

import numpy as np
from pydantic import Field

from ledfx.color import parse_color
from ledfx.configuration.fields import CoercedFloat, CoercedInt, Color, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import FLASHING_NOTE
from ledfx.effects.temporal import TemporalEffect


class RandomFlashEffect(TemporalEffect):
    """
    Randomly activates sections with a flash/lightning-like effect
    """

    NAME = "Random Flash"
    CATEGORY = "Non-Reactive"
    SUMMARY = (
        "Flashes at random places, like lightning, whatever the music does. "
        f"{FLASHING_NOTE}"
    )
    SEARCH_WORDS = ("storm", "thunder", "strobe", "camera")
    HIDDEN_KEYS: ClassVar[list[str]] = ["flip", "mirror", "speed"]
    # based on fixed speed of 5.0
    RUNS_PER_SEC = 50.0

    class Config(TemporalEffect.Config):
        # The one speed this effect runs at (see __init__).
        speed: CoercedFloat = Field(
            5.0, description="Speed of the effect", ge=0.1, le=10
        )
        hit_color: Annotated[
            Color,
            InForms(title="Color of the flash", help="What the LEDs of a flash show."),
        ] = Field("#FFFFFF", description="Hit color")
        hit_duration: Annotated[
            CoercedFloat,
            InForms(
                title="Fade time (seconds)", help="How long a flash takes to fade out."
            ),
        ] = Field(0.5, description="Hit duration", ge=0.1, le=5.0)
        hit_probability_per_sec: Annotated[
            CoercedFloat,
            InForms(
                title="Chance of a flash per second",
                help="At 10% there is one every 10 seconds or so.",
                percent_of=1,
            ),
        ] = Field(0.1, description="Probability of hit per second", ge=0.01, le=1.0)
        hit_relative_size: Annotated[
            CoercedInt,
            InForms(
                title="Size of a flash",
                help="How much of the light one flash covers.",
                percent_of=100,
            ),
        ] = Field(10, description="Hit size relative to LED strip", ge=1, le=100)

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        # overriding speed (from TemporalEffect) to achieve smooth fade
        super().__init__(ledfx, config.with_values(speed=5.0))
        self.last_time = self.now
        self.last_hit_pixels = None

    def config_updated(self, config):
        super().config_updated(config)
        self.hit_color = np.array(parse_color(self.config.hit_color), dtype=float)
        self.hit_relative_size = self.config.hit_relative_size
        self.hit_duration = self.config.hit_duration
        self.probability_per_run = self.__balance_hit_probability_based_on_speed()

    def on_activate(self, pixel_count):
        self.last_time = self.now

    def effect_loop(self):
        # A small part of a few LEDs is less than one.
        hit_absolute_size = max(1, int(self.pixel_count * self.hit_relative_size / 100))

        # handle time variant
        time_passed = self.now - self.last_time

        hit_is_still_active = time_passed < self.hit_duration
        if hit_is_still_active and self.last_hit_pixels is not None:
            # fade
            self.pixels = self.last_hit_pixels * (1 - time_passed / self.hit_duration)

        else:
            pixels = np.zeros((self.pixel_count, 3), dtype=np.float64)

            # A late step has the chance of all the steps it stands for.
            no_hit = (1 - self.probability_per_run) ** self.steps_passed
            is_hit = np.random.random() < 1 - no_hit
            if is_hit:
                # assign pixel hit at random position
                random_pos = random.randrange(self.pixel_count - hit_absolute_size + 1)
                # frame slice based of random_pos will be hit
                pixels[random_pos : random_pos + hit_absolute_size] = self.hit_color

                self.last_hit_pixels = pixels
                self.last_time = self.now
            # Only now, as a frame may take it at any time.
            self.pixels = pixels

    def __balance_hit_probability_based_on_speed(self) -> float:
        # this is the probability per effect run
        return 1 - (1 - self.config.hit_probability_per_sec) ** (1 / self.RUNS_PER_SEC)
