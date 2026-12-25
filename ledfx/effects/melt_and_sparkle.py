from typing import Annotated

import numpy as np
from pydantic import Field

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import FLASHING_NOTE, USUAL_FRAME_RATE, smooth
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
                help="How fast the bright stripes flow. The white flashes do not "
                "follow it."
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
                help="Higher leaves less darkness between them.",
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
                help="At 0 it is one LED, and at 100% nearly the whole light.",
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
        # This initial wave depends only on pixel count. Cache its exact
        # arithmetic once per activation, then copy into mutable frame buffers.
        self._initial_wave = np.linspace(0, 1, pixel_count)
        np.subtract(1, self._initial_wave, out=self._initial_wave)
        self.array_sin(self._initial_wave)
        self.h = np.empty(pixel_count)
        self.s = np.ones(pixel_count)
        self.v = np.empty(pixel_count)

        self.strobe_overlay = np.zeros(self.pixel_count)
        self.hits = WaitingHits()

    def config_updated(self, config):
        super().config_updated(config)
        # lows power seems to be on a 0-1 scale
        self._lows_power = 0
        self._last_lows_power = 0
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
        self._last_lows_power = self._lows_power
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

        # Initialization: Hue is a ramp of the gradient from beginning to end,
        # Saturation is full, and Value is a sine version of the hue ramp.
        np.copyto(self.h, self._initial_wave)
        self.s.fill(1)
        np.copyto(self.v, self._initial_wave)

        # Use the bass to roll the hue gradient, then use repeated sine
        # calls to have the hues cycle more often.
        np.add(self.h, bass_factor * self.config.speed * 5, out=self.h)
        self.h = triangle(self.h)
        self.h = triangle(self.h)

        # Value munging: repeated sine operations introduce more separation
        # between lava sections. Adding values offsets the sine waves.
        self.array_sin(self.v)
        np.add(self.v, t1, out=self.v)
        self.array_sin(self.v)
        np.add(self.v, (1.0 - t1), out=self.v)
        self.v = triangle(self.v)
        np.add(self.v, bass_factor, out=self.v)
        self.v = triangle(self.v)

        # The power operation effectively adjusts the amount of black between
        # lava chunks.  We use a power() operation because the
        width_factor = np.power(1 - self.config.lava_width, 2)
        power = 30 * width_factor - (self._mids_power * width_factor)
        np.power(self.v, power, out=self.v)

        # Dim the lava so its max brightness is below the strobes.
        np.multiply(self.v, self.bg_bright, out=self.v)

        # Update strobe overlay array.
        if self.hits.take(self.now):
            # If the config is at 0, we still clip to a minimum of 1 pixel.
            strobe_width = np.clip(
                int(self.config.strobe_width**3 * self.pixel_count),
                1,
                self.pixel_count - 1,
            )
            position = np.random.randint(self.pixel_count - strobe_width)
            self.strobe_overlay[position : position + strobe_width] = 1.0

        # Adjust saturation by the strength of the overlay mask
        np.multiply(self.s, np.subtract(1, self.strobe_overlay), out=self.s)
        # Add strobe_overlay strength to value, cap at 1.0
        np.add(self.v, self.strobe_overlay, out=self.v)
        np.minimum(self.v, 1.0, out=self.v)

        self.hsv_array[:, 0] = self.h
        self.hsv_array[:, 1] = self.s
        self.hsv_array[:, 2] = self.v

        # Blur and decay the strobe. The squares of blurs add up.
        self.strobe_overlay *= self.still_there(self.strobe_decay_rate)
        self.strobe_overlay = smooth(
            self.strobe_overlay, self.strobe_blur * np.sqrt(self.steps_passed)
        )
