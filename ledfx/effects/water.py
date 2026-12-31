from collections import deque
from typing import Annotated

import numpy as np
from pydantic import Field

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import USUAL_FRAMES_IN_A_STEP, smooth
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.hsv_effect import HSVEffect
from ledfx.effects.math import triangle
from ledfx.effects.waiting import MOST_BLOCKS_WAITING


class Water(AudioReactiveEffect, HSVEffect):
    """A rippling water effect.

    Bass, mid, and high intensity levels create droplets evenly spaced along the
    span.

    References:
        * https://mikro.naprvyraz.sk/docs/Coding/1/WATER.TXT
        * https://github.com/Zygo/xscreensaver/blob/master/hacks/ripples.c
    """

    NAME = "Water"
    CATEGORY = "Atmospheric"
    SUMMARY = (
        "Ripples that spread from the middle and both ends with the bass, and "
        "elsewhere with mids and highs."
    )
    SEARCH_WORDS = ("waves", "pond", "sea", "ocean", "liquid", "drops")
    USES_MELBANK_RANGE = True

    class Config(HSVEffect.Config):
        speed: Annotated[
            CoercedFloat,
            InForms(
                help="How fast the ripples spread: 1, 2 or 3 times as fast. A number "
                "between two counts as the lower one."
            ),
        ] = Field(1, description="Effect Speed modifier", ge=1, le=3)
        vertical_shift: Annotated[
            CoercedFloat,
            InForms(
                title="Glow between the ripples",
                help="Higher keeps the light brighter where there is no ripple. Below "
                "0 it is darker, and only high ripples show.",
                percent_of=1,
            ),
        ] = Field(0.12, description="Vertical Shift", ge=-0.2, le=1)
        bass_size: Annotated[
            CoercedFloat,
            InForms(
                title="Height of the bass ripples",
                help="Higher is brighter. At 0 the bass makes no ripples.",
            ),
        ] = Field(8, description="Size of bass ripples", ge=0, le=15)
        mids_size: Annotated[
            CoercedFloat,
            InForms(
                title="Height of the mids ripples",
                help="Higher is brighter. At 0 the mids make no ripples.",
            ),
        ] = Field(6, description="Size of mids ripples", ge=0, le=15)
        high_size: Annotated[
            CoercedFloat,
            InForms(
                title="Height of the highs ripples",
                help="Higher is brighter. At 0 the highs make no ripples.",
            ),
        ] = Field(3, description="Size of high ripples", ge=0, le=15)
        viscosity: Annotated[
            CoercedFloat,
            InForms(
                title="Reach of the ripples",
                help="Higher lets them run further before they fade away.",
            ),
        ] = Field(6, description="Viscosity of ripples", ge=2, le=12)

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)
        # For each block of audio, a list of (pixel location, water height value).
        # A light that drew nothing for a while does not catch up on the audio.
        self.drops_queue: deque[list[tuple[int, float]]] = deque(
            maxlen=MOST_BLOCKS_WAITING
        )
        # Cache computed config values
        self._damp_factor = None
        self._speed_int = 1

    def on_activate(self, pixel_count):
        # Double buffered rendering
        self._buffer = np.zeros((2, pixel_count))
        self._cur_buffer = 0
        # Emitter positions are (percentage of span, speed and direction)
        self._mids_emitters = [(0.25, 1.0), (0.75, -1.0)]
        self._high_emitters = [
            (0.125, 1.5),
            (0.375, -2.5),
            (0.625, 2.5),
            (0.875, -1.5),
        ]
        # Pre-compute config-dependent values
        self._damp_factor = self._damp_in_a_step()
        self._speed_int = int(self.config.speed)

    def config_updated(self, config):
        """Cache computed config values to avoid repeated calculations"""
        super().config_updated(config)
        self._damp_factor = self._damp_in_a_step()
        self._speed_int = int(self.config.speed)

    def _damp_in_a_step(self) -> float:
        """One in how many parts a ripple loses in a step, from that in a usual frame."""
        left = (1 - 1 / 2**self.config.viscosity) ** USUAL_FRAMES_IN_A_STEP
        return 1 / (1 - left)

    def deactivate(self):
        self.drops_queue.clear()
        return super().deactivate()

    def audio_data_updated(self, data):
        # Just bail out with uselessly-small pixel counts.
        if self.pixel_count < 5:
            return

        intensities = np.fromiter((i.max() ** 2 for i in self.melbank_thirds()), float)
        np.clip(intensities, 0, 1, out=intensities)

        # Bass emitters stay at start, end, and middle.
        bass_height = intensities[0] * self.config.bass_size
        drops = [
            (1, bass_height),
            (self.pixel_count // 2, bass_height),
            (self.pixel_count - 2, bass_height),
        ]

        # Emit drops and move the emitter
        for i in range(len(self._mids_emitters)):
            mid_pos, mid_speed = self._mids_emitters[i]
            pos = 1 + int(mid_pos * (self.pixel_count - 2))
            drops.append((pos, intensities[1] * self.config.mids_size))
            mid_pos += 0.0002 * mid_speed * self.config.speed
            if mid_pos < 0.0:
                mid_pos += 1.0
            elif mid_pos > 1.0:
                mid_pos -= 1.0
            self._mids_emitters[i] = (mid_pos, mid_speed)

        for i in range(len(self._high_emitters)):
            high_pos, high_speed = self._high_emitters[i]
            pos = 1 + int(high_pos * (self.pixel_count - 2))
            drops.append((pos, intensities[2] * self.config.high_size))
            high_pos += 0.0002 * high_speed * self.config.speed
            if high_pos < 0.0:
                high_pos += 1.0
            elif high_pos > 1.0:
                high_pos -= 1.0
            self._high_emitters[i] = (high_pos, high_speed)

        self.drops_queue.append(drops)

    def render_hsv(self):
        for _ in range(self.whole_steps()):
            # Run water calculations
            for _ in range(self._speed_int):
                # Flip buffers for each rendering pass.
                self._cur_buffer = 1 - self._cur_buffer
                self._do_ripple(self._buffer, self._cur_buffer, self._damp_factor)
            # The drops of one block of audio, which comes about once a step.
            self._create_next_drops()

        # Those of blocks that came faster.
        while self.drops_queue:
            self._create_next_drops()

        # Render - cache the current buffer reference
        current_buf = self._buffer[self._cur_buffer]
        shift_v = self.config.vertical_shift

        # Hues are a triangle of the raw values which makes for some nice effects.
        self.hsv_array[:, 0] = triangle(current_buf)

        # Shift the values buffer up by the shift amount and then scale to fit.
        # Values can still be out of bounds, so we clamp.
        # Important: Keep unclipped version for saturation calculation
        np.add(current_buf, shift_v, out=self.hsv_array[:, 2])
        np.divide(self.hsv_array[:, 2], 1 + shift_v, out=self.hsv_array[:, 2])

        # Saturation starts at 1.0, and then for over-bright values (above 1),
        # reduce saturation to make it look hot.
        # MUST use unclipped transformed value for saturation calculation
        np.add(self.hsv_array[:, 2], shift_v, out=self.hsv_array[:, 1])
        np.multiply(self.hsv_array[:, 1], -1, out=self.hsv_array[:, 1])
        np.add(self.hsv_array[:, 1], 2.0, out=self.hsv_array[:, 1])
        np.clip(self.hsv_array[:, 1], 0.0, 1.0, out=self.hsv_array[:, 1])

        # Now clip the value channel (after saturation calc uses unclipped version)
        np.clip(self.hsv_array[:, 2], 0.0, 1.0, out=self.hsv_array[:, 2])

    def _create_next_drops(self) -> None:
        try:
            drops = self.drops_queue.popleft()
        except IndexError:
            return  # none waits, or the effect was turned off during this frame
        for position, height in drops:
            self._create_drop(position, height)

    def _create_drop(self, position, height):
        self._buffer[0][position] = self._buffer[0][position - 1] = self._buffer[0][
            position + 1
        ] = height
        self._buffer[1][position] = self._buffer[1][position - 1] = self._buffer[1][
            position + 1
        ] = height

    def _do_ripple(self, buf, buf_idx, damp_factor):
        """Apply ripple algorithm to the given buffer

        Arguments:
            buf: the double buffer to operate on
            buf_idx: the current destination buffer.
            damp_factor: the viscocity of the liquid.  Higher is less viscous.
        """

        src = 1 if buf_idx == 0 else 0
        dest = 0 if buf_idx == 0 else 1

        # The 2D version of this algorithm uses the north and south neighbors.
        # Since we don't have that here, I dropped in the value at the current
        # position.  This slows down the waves somewhat and still looks nice.
        # Vectorized implementation - MUCH faster than Python for loop
        buf[dest][1:-1] = (
            (buf[src][:-2] + buf[src][2:] + buf[src][1:-1] * 2) / 2
        ) - buf[dest][1:-1]

        buf[dest] = smooth(buf[dest], 1.0)
        buf[dest] -= buf[dest] / damp_factor
