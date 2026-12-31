from typing import Annotated

import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import FLASHING_NOTE, USUAL_FRAME_RATE, smooth, smooth_radius
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.hsv_effect import HSVEffect
from ledfx.effects.math import triangle
from ledfx.effects.waiting import WaitingHits


class MeltSparkle(AudioReactiveEffect, HSVEffect):
    NAME = "Melt and Sparkle"
    CATEGORY = "Atmospheric"
    SUMMARY = (
        "Colors that flow and swell with the bass, with flashes of white on "
        "sharp, high sounds. "
        f"{FLASHING_NOTE}"
    )
    SEARCH_WORDS = ("glitter", "strobe", "twinkle", "liquid", "lava")
    USES_MELBANK_RANGE = True

    class Config(HSVEffect.Config):
        speed: Annotated[
            CoercedFloat,
            InForms(
                help="How fast the bright stripes flow. It doesn't change the white "
                "flashes."
            ),
        ] = Field(0.5, description="Effect Speed modifier", ge=0.001, le=1)
        reactivity: Annotated[
            CoercedFloat,
            InForms(
                help="How much the bass speeds up the bright stripes, shifts their "
                "colors and makes them swell.",
                percent_of=1,
            ),
        ] = Field(0.5, description="Audio Reactive modifier", ge=0.0001, le=1)
        bg_bright: Annotated[
            CoercedFloat,
            InForms(
                title="Brightness of the stripes",
                help="Lower lets the white flashes stand out more.",
                percent_of=1,
            ),
        ] = Field(0.4, description="Brightness of the melt effect", ge=0, le=1)
        lava_width: Annotated[
            CoercedFloat,
            InForms(
                title="Width of the stripes",
                help="Higher leaves less dark space between them.",
                percent_of=1,
            ),
        ] = Field(0.5, description="Size of the melting lava sections", ge=0, le=1)
        strobe_threshold: Annotated[
            CoercedFloat,
            InForms(
                title="Threshold for flashes",
                help="How loud the high sounds have to be for a flash. Lower gives "
                "more of them.",
                percent_of=1,
            ),
        ] = Field(
            0.75,
            description="Cutoff for quiet sounds. Higher -> only loud sounds are detected",
            ge=0,
            le=1,
        )
        strobe_rate: Annotated[
            CoercedFloat,
            InForms(
                title="How often it can flash",
                help="Higher lets one flash follow the last sooner. At 0 there is one "
                "a second at most.",
            ),
        ] = Field(0.75, description="Higher numbers -> more strobes", ge=0, le=1)
        strobe_width: Annotated[
            CoercedFloat,
            InForms(
                title="Length of a flash",
                help="At 0 it's one LED, and at 100% the whole light.",
                percent_of=1,
            ),
        ] = Field(
            0.3,
            description="Percussive strobe width, from one pixel to the full length",
            ge=0.0,
            le=1.0,
        )
        strobe_decay_rate: Annotated[
            CoercedFloat,
            InForms(
                title="Fade speed of a flash",
                help="How fast each flash goes out. Higher is shorter and sharper.",
            ),
        ] = Field(
            0.25,
            description="Percussive strobe decay rate. Higher -> decays faster.",
            ge=0,
            le=1,
        )
        strobe_blur: Annotated[
            CoercedFloat,
            InForms(
                title="Blur of the flashes", help="How soft their edges are. 0: sharp."
            ),
        ] = Field(3.5, description="How much to blur the strobes", ge=0, le=10)

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)
        self.hits = WaitingHits()
        # The way the lava moved in the last frame, and where it turned around.
        self._last_direction = self._direction
        self._turned_at = 0.0

    def on_activate(self, pixel_count):
        # The wave that each frame begins with, and its sine, which the brightness
        # begins with. Not the wave with array_sin: the hues are made from it, so it
        # stays in float64.
        self._initial_wave = self.sin(1 - np.linspace(0, 1, pixel_count))
        self._wave_of_the_wave = self._initial_wave.copy()
        self.array_sin(self._wave_of_the_wave)

        self.strobe_overlay = np.zeros(self.pixel_count)
        self.hits = WaitingHits()

    def config_updated(self, config):
        super().config_updated(config)
        # lows power seems to be on a 0-1 scale
        self._lows_power = 0
        self._lows_filter = self.create_filter(alpha_decay=0.1, alpha_rise=0.1)
        self._direction = 1.0

        # intensity comes from melbank so it's not capped at 1.
        self._mids_power = 0
        self._mids_filter = self.create_filter(alpha_decay=0.1, alpha_rise=0.1)

        self.bg_bright = self.config.bg_bright

        self.strobe_cutoff = self.config.strobe_threshold / 10.0
        self.last_strobe_time = float("-inf")  # on the clock of block_time
        self.strobe_wait_time = 1.0 - self.config.strobe_rate
        self.strobe_decay_rate = 1.0 - self.config.strobe_decay_rate
        self.strobe_blur = self.config.strobe_blur

    def audio_data_updated(self, data):
        self._lows_power = self._lows_filter.update(data.lows_power(filtered=False))
        self.lows_clock = data.slow_lows_clock()
        # self._lows_power = 0
        # _LOGGER.debug("bass %s", self._lows_power)

        if self._lows_power > self.strobe_cutoff and np.random.randint(0, 200) == 0:
            self._direction *= -1.0

        now = data.block_time()

        intensities = np.fromiter((i.max() ** 2 for i in self.melbank_thirds()), float)
        np.clip(intensities, 0, 1, out=intensities)
        self._mids_power = self._mids_filter.update(data.mids_power(filtered=True))
        if (
            data.onset()
            and now - self.last_strobe_time > self.strobe_wait_time
            and intensities[2] > self.strobe_cutoff
        ):
            self.hits.add(now)
            self.last_strobe_time = now

    def render_hsv(self):
        push = USUAL_FRAME_RATE * self.config.reactivity * self.config.speed * 0.5

        # t1 is used to animate the lava in time. If the direction is reversed
        # we'll go backwards.
        position = self.sawtooth("t1", self.config.speed * 20, push)
        if self._direction != self._last_direction:
            # The other way from where it is.
            self._turned_at += 2 * self._last_direction * position
            self._last_direction = self._direction
        t1 = (self._direction * position + self._turned_at) % 1.0
        bass_factor = self._lows_power * self.config.reactivity * 0.5

        # The bass moves the hues, and the triangles make them go round more often.
        hues = triangle(self._initial_wave + bass_factor * self.config.speed * 5)
        hues = triangle(hues)

        # The brightness: waves of waves, moved by the time and the bass, put more
        # space between the stripes of lava.
        bright = self._wave_of_the_wave + t1
        self.array_sin(bright)
        bright = triangle(bright + (1.0 - t1))
        bright = triangle(bright + bass_factor)

        # A power sets how much black is between the stripes.
        width_factor = np.power(1 - self.config.lava_width, 2)
        power = 30 * width_factor - (self._mids_power * width_factor)
        bright = _to_the_power(bright, power)

        # Dim the lava so its max brightness is below the strobes.
        bright *= self.bg_bright

        hsv = self.hsv_array
        assert hsv is not None
        hsv[:, 0] = hues
        hsv[:, 1] = 1
        hsv[:, 2] = bright

        if self.hits.take(self.now):
            # If the config is at 0, we still clip to a minimum of 1 pixel.
            strobe_width = np.clip(
                int(self.config.strobe_width**3 * self.pixel_count),
                1,
                self.pixel_count,
            )
            position = np.random.randint(self.pixel_count - strobe_width + 1)
            self.strobe_overlay[position : position + strobe_width] = 1.0
        lit = np.flatnonzero(self.strobe_overlay)
        if len(lit):
            self._draw_strobes(hsv, first=lit[0], last=lit[-1])

    def _draw_strobes(self, hsv: NDArray[np.float64], first: int, last: int) -> None:
        """Lay the strobes over the lava, then let them fade and spread. They are between
        these two LEDs, and the overlay is 0 elsewhere."""
        # The squares of blurs add up.
        blur = self.strobe_blur * np.sqrt(self.steps_passed)
        # The LEDs that they spread to. The rest of a large light stays as it is.
        reach = smooth_radius(blur)
        near = slice(max(first - reach, 0), last + reach + 1)

        strobes = self.strobe_overlay[near]
        hsv[near, 1] -= strobes
        hsv[near, 2] = np.minimum(hsv[near, 2] + strobes, 1.0)

        strobes *= self.still_there(self.strobe_decay_rate)
        strobes[:] = smooth(strobes, blur)
        if strobes.max() < 1e-4:
            strobes.fill(0)  # nobody can see it any more


def _to_the_power(values: NDArray[np.floating], power: float) -> NDArray[np.float32]:
    """values, from 0 to 1, to a power of 0 or more. In float32, numpy works out the
    log and the exp of many values at once, and a power of one after the other."""
    if power == 0:
        return np.ones(len(values), np.float32)
    with np.errstate(divide="ignore"):  # the log of 0 is -inf, and its exp 0 again
        logs = np.log(values.astype(np.float32))
    logs *= power
    return np.exp(logs, out=logs)
