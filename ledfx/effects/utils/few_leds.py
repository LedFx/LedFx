"""Bars that show levels by their length, on a light with few LEDs.

A bar in whole LEDs has too few lengths there: on one LED it is on or off.
So the LEDs at its ends are as bright as the share of them that it covers.
"""

from functools import lru_cache
from typing import Annotated, Literal, NamedTuple

import numpy as np
from numpy.typing import NDArray

from ledfx.configuration.fields import InForms

Align = Annotated[
    Literal["left", "right", "invert", "center"],
    InForms(help="Where in its part of the light each bar starts."),
]

# Bars with fewer LEDs than this, on average, have partly lit ends. On longer
# ones each step is small, and a sharp end looks better.
FEW_LEDS = 8


class Bars(NamedTuple):
    """Where the bars of a light are, as np.array_split() divides its LEDs."""

    # The first LED of each bar.
    first: NDArray[np.intp]
    # For each LED: its bar, its place in that bar, and that bar's LEDs.
    bar: NDArray[np.intp]
    place: NDArray[np.intp]
    width: NDArray[np.intp]


def has_few_leds(pixel_count: int, bars: int) -> bool:
    """Whether a light of pixel_count LEDs is too small for this many sharp bars."""
    return pixel_count < bars * FEW_LEDS


@lru_cache(maxsize=64)
def bars_on(pixel_count: int, bars: int) -> Bars:
    """The bars of a light. For reading only: every caller gets the same arrays."""
    widths = np.array([len(leds) for leds in np.array_split(range(pixel_count), bars)])
    first = np.cumsum(widths) - widths
    bar = np.repeat(np.arange(bars), widths)
    return Bars(first, bar, np.arange(pixel_count) - first[bar], widths[bar])


def covered(
    levels: NDArray[np.float64], bars: Bars, align: Align
) -> NDArray[np.float64]:
    """How much of each LED its bar covers, from 0 to 1, when each bar is as long
    as its level says, from 0 to 1. "invert" has half of a bar at either end."""
    width = bars.width
    length = levels[bars.bar] * width
    if align == "left":
        return _overlap(bars.place, 0, length)
    if align == "right":
        return _overlap(bars.place, width - length, width)
    if align == "center":
        return _overlap(bars.place, (width - length) / 2, (width + length) / 2)
    return _overlap(bars.place, 0, length / 2) + _overlap(
        bars.place, width - length / 2, width
    )


def _overlap(
    place: NDArray[np.intp],
    start: NDArray[np.float64] | int,
    end: NDArray[np.float64] | NDArray[np.intp],
) -> NDArray[np.float64]:
    """How much of the LED at each place lies between start and end."""
    return np.maximum(np.minimum(place + 1, end) - np.maximum(place, start), 0.0)
