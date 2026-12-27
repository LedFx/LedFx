import timeit
from typing import Annotated, NamedTuple

import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from ledfx.configuration.fields import InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import Effect
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.lows_clock import LowsClock
from ledfx.effects.math import mod_1

"""
# Example plots of the wavefunctions

import numpy as np
import matplotlib.pyplot as plt

period = 60
x=np.linspace(0,1,period)
duty = 0.5
_time     = np.hstack((x,x,x))
_triangle = 1-2*np.abs(_time-0.5)
_sin      = 0.5*np.sin(_time*2*np.pi)+0.5
_square   = 0.5*np.sign(duty-_time)+0.5

plt.plot(_time)
plt.plot(_sin)
plt.plot(_square)
plt.plot(_triangle)
"""


# How long a phase takes to go around once at a pace of 1, in seconds.
LOOP_SECONDS = 65.536

# How long a light takes to get back in step with others after a change of speed.
CATCH_UP_SECONDS = 2.0

# For a sine from 0 to 1. numpy is quicker with these than with Python's own numbers,
# which counts for few LEDs. With a full half, the top in float32 would be 1, which as
# a hue is 0. This way it is the last number before 1.
TWO_PI = np.float32(2 * np.pi)
ALMOST_HALF = np.float32(0.5 - 2.0**-24)
HALF = np.float32(0.5)


class _Sawtooth(NamedTuple):
    position: float
    pace: float
    bass_push: float
    # When the pace last changed, and how far ahead of all other lights with this
    # pace the sawtooth was then, in loops.
    changed_at: float
    ahead: float


@Effect.no_registration
class HSVEffect(GradientEffect):
    class Config(GradientEffect.Config):
        fix_hues: Annotated[
            bool,
            InForms(
                title="Less of the middle colors",
                help="A rainbow looks more even with less green in its middle. Off: "
                "all colors of the gradient get the same room.",
            ),
        ] = Field(True, description="Use perceptually even hue distribution")

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)
        # Where each sawtooth of the effect was in the last frame, by its name.
        self._sawtooths: dict[str, _Sawtooth] = {}
        # For an effect that follows the bass: set it in audio_data_updated.
        self.lows_clock: LowsClock | None = None
        # The time and the lows clock at this frame, and how far each has moved
        # since the last one.
        self._drawn_at = self.now
        self._lows_at = 0.0
        self._time_passed = 0.0
        self._lows_passed = 0.0
        self.hsv_array = None
        # Room to work in: seven rows with a number for each LED.
        self._work: NDArray[np.float32] = np.empty((7, 0), np.float32)
        # The gradient in float32, and the one that it was made from.
        self._curve: NDArray[np.float32] = np.empty((3, 0), np.float32)
        self._curve_of: NDArray[np.float64] | None = None

    def on_activate(self, pixel_count):
        self._sawtooths = {}
        self._drawn_at = timeit.default_timer()
        self.hsv_array = np.zeros((pixel_count, 3))
        self._work = np.empty((7, pixel_count), np.float32)

    def render(self):
        lows_now = self.lows_clock.read(self.now) if self.lows_clock else 0.0
        self._time_passed = self.now - self._drawn_at
        self._lows_passed = lows_now - self._lows_at
        self._drawn_at = self.now
        self._lows_at = lows_now
        self.render_hsv()

        pixels = self.pixels
        assert pixels is not None

        # Look the hues up in the whole gradient, not in one sampled to the
        # pixel count: a light of one pixel shows every hue in turn.
        self._assert_gradient()
        gradient = self._gradient_curve
        assert gradient is not None
        if self._curve_of is not gradient:
            self._curve, self._curve_of = gradient.astype(np.float32), gradient
        places = self._places_in_the_gradient(self.hsv_array[:, 0])

        # Each color by itself, and in float32: numpy works on twice as many LEDs at
        # once as in float64, and is off by less than 1/1000 of 255.
        paleness, value, brightest, work, *colors = self._work
        np.subtract(1, self.hsv_array[:, 1], out=paleness)
        np.copyto(value, self.hsv_array[:, 2])
        for of_gradient, color in zip(self._curve, colors, strict=True):
            np.take(of_gradient, places, out=color, mode="clip")
        red, green, blue = colors
        np.maximum(red, green, out=brightest)
        np.maximum(brightest, blue, out=brightest)
        for channel, color in enumerate(colors):
            np.subtract(brightest, color, out=work)
            np.multiply(work, paleness, out=work)
            np.add(color, work, out=color)
            np.multiply(color, value, out=color)
            pixels[:, channel] = color

        self.roll_gradient()

    def render_hsv(self):
        """
        To be defined by child class
        Be sure to update self.hsv_array
        """

    def _places_in_the_gradient(self, hues: NDArray[np.float64]) -> NDArray[np.intp]:
        """Which of the gradient's colors each hue has."""
        last = self.gradient_pixel_count - 1
        # Hues start again after 1. In float64, as float32 makes a 1 of what is just
        # below, and the last color would become the first.
        place = mod_1(hues).astype(np.float32)
        if self.config.fix_hues:
            # The HSV model's hue isn't even to the eye: this gives more room to the
            # reds, and less to the greens and blues, for a more even rainbow. A
            # simple way, that still has much bright green and little deep blue. See
            # https://stackoverflow.com/questions/5162458/fade-through-more-more-natural-rainbow-spectrum-in-hsv-hsb
            # It is (sin((hue - 0.5) * pi) + 1) / 2.
            place -= 0.5
            place *= np.pi
            np.sin(place, out=place)
            place += 1
            place *= last / 2
        else:
            place *= last
        return place.astype(np.intp)

    def sawtooth(self, name: str, pace: float, bass_push: float = 0.0) -> float:
        """
        sawtooth 0->1, looping every 65.536/pace seconds, and faster with the bass:
        at the loudest bass it runs 1 + bass_push times as fast. Call it once a
        frame for each name. An effect with a bass_push sets lows_clock.

        It follows two clocks that all effects share, the time and lows_clock:
        lights with the same settings show the same, whenever each was started
        and whatever its frame rate. When the pace changes with a setting, the
        sawtooth goes on from where it is, and is back in step with those of other
        lights after CATCH_UP_SECONDS.
        """
        now = self._drawn_at
        in_step = (now + bass_push * self._lows_at) * pace / LOOP_SECONDS
        last = self._sawtooths.get(name)
        if last is None:
            changed_at, ahead = now, 0.0
        elif (last.pace, last.bass_push) == (pace, bass_push):
            changed_at, ahead = last.changed_at, last.ahead
        else:
            seconds = self._time_passed + bass_push * self._lows_passed
            position = last.position + seconds * pace / LOOP_SECONDS
            # The short way around: from half a loop behind to half a loop ahead.
            changed_at, ahead = now, (position - in_step + 0.5) % 1.0 - 0.5
        caught_up = min((now - changed_at) / CATCH_UP_SECONDS, 1.0)
        # A smooth step: it starts and ends gently.
        still_ahead = ahead * (1.0 - caught_up**2 * (3.0 - 2.0 * caught_up))
        position = (in_step + still_ahead) % 1.0
        self._sawtooths[name] = _Sawtooth(position, pace, bass_push, changed_at, ahead)
        return position

    def triangle(self, x=1.0):
        """
        Perform the 'triangle' wavefunction on a value

        Converts a sawtooth waveform v between 0.0 and 1.0 to a triangle waveform between 0.0 to 1.0. v "wraps" between 0.0 and 1.0.
        """
        return 1 - 2 * np.abs(x - 0.5)

    def sin(self, x=1.0):
        """
        Perform the 'sin' wavefunction on a value

        Converts a sawtooth waveform v between 0.0 and 1.0 to a sinusoidal waveform between 0.0 to 1.0. Same as (1+sin(v*PI2))/2 but faster. v "wraps" between 0.0 and 1.0.
        """
        return 0.5 * np.sin(x * 2 * np.pi) + 0.5

    def square(self, x=1.0, duty=0.5):
        """
        Perform the 'square' wavefunction on a value

        Converts a sawtooth waveform v to a square wave using the provided duty cycle where duty is a number between 0.0 and 1.0. v "wraps" between 0.0 and 1.0.
        """
        return 0.5 * np.sign(duty - x) + 0.5

    def array_triangle(self, a):
        """
        Perform the 'triangle' wavefunction on an array
        """
        np.subtract(a, 0.5, out=a)
        np.abs(a, out=a)
        np.multiply(a, 2, out=a)
        np.subtract(1, a, out=a)

    def array_sin(self, a):
        """
        Perform the 'sin' wavefunction on an array, in float32: numpy has a sine for
        many values at once only there
        """
        wave = a.astype(np.float32)
        wave *= TWO_PI
        np.sin(wave, out=wave)
        wave *= ALMOST_HALF
        wave += HALF
        a[:] = wave
