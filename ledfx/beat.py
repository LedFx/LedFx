"""The frame rates that LedFx draws at, the same on every system."""

import math

BEATS_A_SECOND = 60

# How many half beats lie between two frames of a light, and the frame rates that this
# gives. LedFx draws at no other rate.
HALF_BEATS = (1, 2, 3, 4, 5, 6, 8, 10, 12)
FRAME_RATES = tuple(2 * BEATS_A_SECOND // half_beats for half_beats in HALF_BEATS)


def half_beats_between_frames(at_most: float) -> int:
    """How many half beats lie between two frames of a light that is set to at_most
    frames a second."""
    for half_beats, rate in zip(HALF_BEATS, FRAME_RATES, strict=True):
        if rate <= at_most:
            return half_beats
    # Some devices take fewer than the slowest rate. None at all means no device.
    return 2 * math.ceil(BEATS_A_SECOND / max(1, at_most))


def frames_drawn(at_most: float) -> int:
    """How many frames a second a light gets that is set to at_most: the fastest rate
    that isn't above it, or below the slowest one about as many as it is set to."""
    return 2 * BEATS_A_SECOND // half_beats_between_frames(at_most)
