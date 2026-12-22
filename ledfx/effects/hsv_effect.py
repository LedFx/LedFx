import timeit
from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import Effect
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.lows_clock import LowsClock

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
        fix_hues: bool = Field(
            True, description="Use perceptually even hue distribution"
        )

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
        # Pre-allocated working buffers for performance
        self._h_indices: NDArray[np.intp] = np.empty(0, dtype=int)
        self._pixel_max: NDArray[np.float64] = np.empty((0, 1))
        self._saturation_work: NDArray[np.float64] = np.empty(0)
        self._inverse_saturation: NDArray[np.float64] = np.empty(0)

    def on_activate(self, pixel_count):
        self._sawtooths = {}
        self._drawn_at = timeit.default_timer()
        self.hsv_array = np.zeros((pixel_count, 3))
        # Pre-allocate working buffers to avoid repeated allocations
        self._h_indices = np.zeros(pixel_count, dtype=int)
        self._pixel_max = np.zeros((pixel_count, 1))
        self._saturation_work = np.empty(pixel_count)
        self._inverse_saturation = np.empty(pixel_count)
        # self.output = np.zeros((pixel_count, 3))

    def config_updated(self, config):
        # forcibly invalidate the gradient
        self._gradient_curve = None

    def render(self):
        lows_now = self.lows_clock.read(self.now) if self.lows_clock else 0.0
        self._time_passed = self.now - self._drawn_at
        self._lows_passed = lows_now - self._lows_at
        self._drawn_at = self.now
        self._lows_at = lows_now
        self.render_hsv()

        # No copy needed - hsv_array is fully overwritten each frame by child classes
        # Get direct views of HSV columns
        h = self.hsv_array[:, 0]
        s = self.hsv_array[:, 1]
        v = self.hsv_array[:, 2]

        if self.config.fix_hues:
            # fix_hue_fast modifies h in place
            self.fix_hue_fast(h)

        pixels = self.pixels
        assert pixels is not None

        # Look the hues up in the whole gradient, not in one sampled to the
        # pixel count: a light of one pixel shows every hue in turn.
        self._assert_gradient()
        gradient = self._gradient_curve
        assert gradient is not None

        # Convert hues to gradient indexes using pre-allocated buffer
        np.mod(h, 1, out=h)
        np.multiply(h, gradient.shape[1] - 1, out=h)
        np.floor(h, out=h)
        self._h_indices[:] = h.astype(int, copy=False)

        # Grab the colors from the gradient
        np.take(gradient.T, self._h_indices, axis=0, out=pixels)

        # Three explicit channels avoid the costly short-axis reduction and
        # full RGB temporaries. Keep the arithmetic order unchanged so the
        # saturation/value conversion preserves floating-point RGB output.
        maximum = self._pixel_max[:, 0]
        np.maximum(pixels[:, 0], pixels[:, 1], out=maximum)
        np.maximum(maximum, pixels[:, 2], out=maximum)
        np.subtract(1, s, out=self._inverse_saturation)
        for channel in range(3):
            column = pixels[:, channel]
            np.subtract(maximum, column, out=self._saturation_work)
            np.multiply(
                self._saturation_work,
                self._inverse_saturation,
                out=self._saturation_work,
            )
            np.add(column, self._saturation_work, out=column)
            np.multiply(column, v, out=column)

        self.roll_gradient()

    def render_hsv(self):
        """
        To be defined by child class
        Be sure to update self.hsv_array
        """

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
        Perform the 'sin' wavefunction on an array
        """
        np.multiply(2 * np.pi, a, out=a)
        np.sin(a, out=a)
        np.multiply(0.5, a, out=a)
        np.add(0.5, a, out=a)

    def array_square(self, a, duty=0.5):
        """
        Perform the 'square' wavefunction on an array
        """
        np.subtract(duty, a, out=a)
        np.sign(a, out=a)
        np.multiply(0.5, a, out=a)
        np.add(0.5, a, out=a)

    # Perceptual hue utility - for better rainbows

    # The HSV model's hue parameter isn't linear to human perception of equidistant color.
    # fix_hue_fast() stretch reds and compresses greens and blues to produce a more even rainbow.
    # There is an old fix_hue that is more accurate but slower and produced more blocky transitions.
    # See a more complete discussion and intense approaches at:
    # https://stackoverflow.com/questions/5162458/fade-through-more-more-natural-rainbow-spectrum-in-hsv-hsb

    def fix_hue_fast(self, hue):
        """
        Returns 0-1 hue values for hsv()
        Takes a "perceptual hue" (pH) that aspires to progress evenly across a human-perceived rainbow
        This simpler approach is 40% faster than fixH() but to my eyes, bright greens feel over-represented
        and deep blues are under-represented
        We will let the user decide if they want to use it via an option for HSV effects.
        """
        np.mod(hue, 1, out=hue)
        np.subtract(hue, 0.5, out=hue)
        np.divide(hue, 2, out=hue)
        self.array_sin(hue)
        return hue
