import timeit
from typing import Annotated

import numpy as np
from numpy.typing import NDArray
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import PluginConfig, TypedConfig
from ledfx.effects.audio import AudioAnalysisSource, AudioReactiveEffect, FrequencyRange
from ledfx.effects.hsv_effect import HSVEffect

# After this long without a block of audio, the last one says nothing about now.
POWER_VALID_SECONDS = 1.0


# Inspired by https://gist.github.com/kriegsman/756ea6dcae8e30845b5a / twinklefox_base from https://github.com/Aircoookie/WLED/blob/main/wled00/FX.cpp
# rewritten in a manner suited to a machine with numpy and more RAM and CPU than a microcontroller
class Twinklefox(AudioReactiveEffect, HSVEffect):
    """Pixels that light up and fade out one by one, each in its own time.

    Each pixel has a phase. From 0 to 1 it is lit, brightest at phase_peak:
    0.33 looks like the original TwinkleFox, 0 like TwinkleCat. Past 1 it is
    dark, until the phase reaches 1 / density: then it starts again with a new
    random hue and speed. So without sound a share `density` of the pixels
    is lit. Sound speeds the phases up, and shortens the dark part: at full
    power and full density_reactivity every dark pixel lights at once.
    """

    NAME = "Twinklefox"
    CATEGORY = "Atmospheric"
    SUMMARY = "LEDs that twinkle in random colors, more and faster with the bass."
    SEARCH_WORDS = ("stars", "christmas", "fairy lights", "glitter", "sparkle")

    class Config(HSVEffect.Config):
        speed: Annotated[
            CoercedFloat, InForms(help="How fast each LED lights up and fades.")
        ] = Field(
            0.25, description="How fast each pixel lights up and fades", ge=0.0, le=1.0
        )
        phase_peak: Annotated[
            CoercedFloat,
            InForms(
                title="Brightest moment",
                help="When in a twinkle the LED is brightest: 0% flashes on and fades "
                "out, 100% fades in and goes out at once.",
                percent_of=1,
            ),
        ] = Field(
            0.33,
            description="When in a twinkle the pixel is brightest: 0 flashes on and fades out, 1 fades in and goes out at once",
            ge=0.0,
            le=1.0,
        )
        density: Annotated[
            CoercedFloat,
            InForms(
                help="What share of the LEDs is lit when it's silent.", percent_of=1
            ),
        ] = Field(
            0.3,
            description="Share of the pixels that is lit when there is no sound",
            ge=0.00001,
            le=1.0,
        )
        frequency_range: FrequencyRange = Field(
            "Lows (beat+bass)", description="Frequency range the twinkles react to"
        )
        speed_reactivity: Annotated[
            CoercedFloat,
            InForms(
                help="How much faster the LEDs twinkle the louder the sound is. At 0 "
                "they keep their speed.",
                percent_of=1,
            ),
        ] = Field(
            0.25, description="How much sound speeds the twinkles up", ge=0.0, le=1.0
        )
        density_reactivity: Annotated[
            CoercedFloat,
            InForms(
                help="How many more LEDs light up as the sound gets louder. At 0, it's "
                "always the same share.",
                percent_of=1,
            ),
        ] = Field(
            0.8,
            description="How much sound adds to the number of lit pixels",
            ge=0.0,
            le=1.0,
        )

    config = TypedConfig(Config)

    # Made by on_activate, one for each pixel.
    phase: NDArray[np.float64] = np.empty(0)
    # The phase at which a pixel starts again without sound: 1 / density.
    cycle = 1.0

    @override
    def on_activate(self, pixel_count: int) -> None:
        super().on_activate(pixel_count)
        self.last_time = timeit.default_timer()
        self.speed_modifier = self._random_speeds(pixel_count)
        # Anywhere in the cycle, or all pixels would start in step.
        self.phase = np.random.rand(pixel_count) * self.cycle
        self.hue = np.random.rand(pixel_count)

    @staticmethod
    def _random_speeds(count: int) -> NDArray[np.float64]:
        return 1.0 + 2.0 * np.random.rand(count)

    @override
    def config_updated(self, config: PluginConfig) -> None:
        super().config_updated(config)
        self._power = 0.0
        self._power_age = 0.0
        self._power_filter = self.create_filter(alpha_decay=0.05, alpha_rise=0.2)
        self.power_func = self.POWER_FUNCS_MAPPING[self.config.frequency_range]

        # From 32.8 s down to 0.5 s; the original at its default speed takes
        # as long as 0.5 does here.
        self.twinkle_seconds = 0.256 * 2 ** (7 - 6 * self.config.speed)
        # Every pixel stays as far through its cycle as it was, which keeps the
        # share of lit pixels right from the first frame.
        old_cycle, self.cycle = self.cycle, 1.0 / self.config.density
        self.phase = self.phase * (self.cycle / old_cycle)
        # Not linear, so that no part of the slider's range does almost nothing.
        self.speed_boost = (2 ** (7 * self.config.speed_reactivity) - 1) / 2

    @override
    def audio_data_updated(self, data: AudioAnalysisSource) -> None:
        self._power = self._power_filter.update(getattr(data, self.power_func)())
        self._power_age = 0.0

    @override
    def render_hsv(self) -> None:
        passed = self.now - self.last_time
        self.last_time = self.now
        self._power_age += passed
        power = self._power if self._power_age <= POWER_VALID_SECONDS else 0.0

        elapsed = passed * (1.0 + power * self.speed_boost)
        step = self.speed_modifier * (elapsed / self.twinkle_seconds)
        self.phase += step

        dark_phase = (self.cycle - 1.0) * (1.0 - self.config.density_reactivity * power)
        cycle = 1.0 + dark_phase
        relit = np.flatnonzero(self.phase > cycle)
        # Not all at 0, or pixels that start in the same frame twinkle in step.
        # A step can be longer than a cycle: at high speeds, or after a pause.
        over = np.minimum(self.phase[relit] - cycle, step[relit])
        self.phase[relit] = over % cycle
        self.hue[relit] = np.random.rand(len(relit))
        self.speed_modifier[relit] = self._random_speeds(len(relit))

        hsv = self.hsv_array
        assert hsv is not None  # made by on_activate
        hsv[:, 0] = self.hue
        hsv[:, 1] = 1.0
        hsv[:, 2] = np.interp(
            self.phase, [0.0, self.config.phase_peak, 1.0], [0.0, 1.0, 0.0], right=0.0
        )
