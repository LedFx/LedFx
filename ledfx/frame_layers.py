"""What lies over the pixels that an effect draws, on their way to the LEDs."""

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from ledfx.effect_transition import Switching, Transition
from ledfx.effects.oneshots.oneshot import Oneshot


@dataclass(frozen=True)
class Wash:
    """One color in place of the effect: the light is a wash light for DMX."""

    color: NDArray[np.float64]

    def over(self, frame: NDArray[np.floating]) -> NDArray[np.floating]:
        return np.tile(self.color, (len(frame), 1))


@dataclass(frozen=True)
class ColorOverride:
    """A pad's color, as bright on each pixel as what the effect draws there. So its
    beats and pulses still show."""

    # The color of each pixel at its brightest.
    pixels: NDArray[np.float64]

    def over(self, frame: NDArray[np.floating]) -> NDArray[np.floating]:
        luminance = np.max(frame, axis=1, keepdims=True) / 255.0
        return self.pixels * luminance


@dataclass(frozen=True)
class GradientOverride:
    """A pad's gradient. The hue of each pixel picks the color, and the pixel stays as
    bright as it is, so beats and scrolls still show."""

    # The colors from the gradient's start to its end, 0 to 255.
    colors: NDArray[np.float64]

    def over(self, frame: NDArray[np.floating]) -> NDArray[np.floating]:
        f = frame / 255.0  # (N, 3) in [0, 1]
        r, g, b = f[:, 0], f[:, 1], f[:, 2]
        maxc = np.maximum(np.maximum(r, g), b)  # HSV value (brightness)
        minc = np.minimum(np.minimum(r, g), b)
        diff = maxc - minc

        hue = np.zeros(len(frame), dtype=float)
        chromatic = diff > 1e-6
        mr = chromatic & (r == maxc)
        mg = chromatic & (g == maxc) & ~mr
        mb = chromatic & (b == maxc) & ~mr & ~mg
        hue[mr] = ((g[mr] - b[mr]) / diff[mr]) % 6
        hue[mg] = (b[mg] - r[mg]) / diff[mg] + 2
        hue[mb] = (r[mb] - g[mb]) / diff[mb] + 4
        hue /= 6.0  # normalise to [0, 1]

        last = len(self.colors) - 1
        indices = np.clip((hue * last).astype(int), 0, last)
        # Scale gradient color by the effect's per-pixel brightness
        return self.colors[indices] * maxc[:, np.newaxis]


Recolor = Wash | ColorOverride | GradientOverride


@dataclass(frozen=True)
class FrameLayers:
    """What lies over the effect in one frame. The previews show it, and so do the
    lights that draw with this one."""

    # By how many pixels the picture is moved.
    center_offset: int
    # To this effect, from one that still draws.
    transition: Transition | None
    # Of the light, and of all lights.
    brightness: float
    main_brightness: float
    # Over all of them.
    recolor: Recolor | None

    @property
    def only_dim(self) -> bool:
        """Whether the frame is the effect's own, but for its brightness."""
        return (
            not self.center_offset and self.transition is None and self.recolor is None
        )

    @property
    def dimmed_by(self) -> float:
        """The main brightness that is in the frame. A wash light has the brightness
        that DMX gives it."""
        return 1 if isinstance(self.recolor, Wash) else self.main_brightness

    def moved(self, frame: NDArray[np.floating]) -> NDArray[np.floating]:
        """frame where the light shows it, and no brighter than an LED can be. frame is
        changed."""
        np.clip(frame, 0, 255, out=frame)
        if self.center_offset:
            frame = np.roll(frame, self.center_offset, axis=0)
        return frame

    def colored(self, frame: NDArray[np.floating]) -> NDArray[np.floating]:
        """frame as bright as the light is, in its colors. frame is changed."""
        if self.brightness != 1:
            np.multiply(frame, self.brightness, frame)
        if self.main_brightness != 1:
            np.multiply(frame, self.main_brightness, frame)
        return frame if self.recolor is None else self.recolor.over(frame)


@dataclass(frozen=True)
class LedLayers:
    """What lies over a frame on the LEDs only, as it is sent."""

    flashes: Sequence[Oneshot]
    # While the light gets brighter or darker, as it was switched on or off.
    switching: Switching | None
    # In place of the frame: a color for each segment, to find it.
    shows_test_colors: bool

    @property
    def is_empty(self) -> bool:
        """Whether the LEDs show the frame as it is."""
        return not (self.flashes or self.switching or self.shows_test_colors)

    def flash(self, pixels: NDArray[np.floating], start: int, stop: int) -> None:
        """Draw the flashes into pixels, which are the light's from start to stop."""
        for flash in self.flashes:
            flash.apply(pixels, start, stop)

    def dimmed(self, pixels: NDArray[np.float64]) -> NDArray[np.float64]:
        """What of pixels goes to the LEDs. The level is as it is now: the loop may
        turn the light dark at once, also during a frame (Virtual.hide_fade_out)."""
        if self.switching is None:
            return pixels
        return pixels * self.switching.level


@dataclass(frozen=True)
class FinishedFrame:
    """A frame that nothing lies over, as the LEDs get it: in whole numbers, and
    read-only."""

    pixels: NDArray[np.uint8]
    # The main brightness that is in it.
    dimmed_by: float
