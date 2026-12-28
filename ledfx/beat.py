"""The frame rates that LedFx draws at, the same on every system, and when the blocks of
sound come, so that lights are drawn soon after them."""

import math

# The sound comes in as many blocks a second.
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


# Each block moves the beat by this share of how far off it is: enough to follow a sound
# card whose clock is a little fast, and little enough that one late block moves it by
# less than 1 ms.
PULL_OF_ONE_BLOCK = 0.1
# Lights aim at when most blocks have come, and not at the middle: one that comes just
# after a frame is only seen in the next one. It is learned from each block: up by this
# share of a step for one that comes later, and down by the rest for one that doesn't, so
# it rests where this share of the blocks has come.
HAVE_COME = 0.9
ONE_STEP_S = 0.0001
# And this much later, as a frame that begins just before the block misses it too.
TO_BE_SURE_S = 0.0005
# Blocks that come as unevenly as this, such as those of a browser, have no moment to aim
# at: with 6.7 ms they come at any time.
TOO_UNEVEN_S = 0.0055


class Beat:
    """When the blocks of sound come: a beat that they pull along.

    The sound's thread tells it of each block, and the drawing threads ask it, without a
    lock: it is two numbers."""

    def __init__(self) -> None:
        # The time of any one beat; the others are whole beats away from it. None before
        # the first block.
        self._at: float | None = None
        # How long after its beat most blocks have come.
        self._come_within = 0.0

    def block_came(self, now: float) -> None:
        at = now if self._at is None else self._at
        off = math.remainder(now - at, 1 / BEATS_A_SECOND)
        self._at = at + PULL_OF_ONE_BLOCK * off
        is_later = off > self._come_within
        self._come_within += ONE_STEP_S * (HAVE_COME - (not is_later))

    def is_off_by(self, due: float, between: float) -> float:
        """How long after the best moment a frame is that is due then, of a light with so
        many seconds between two; below 0 if it is before. 0 as long as there is no best
        moment."""
        if self._at is None or self._come_within >= TOO_UNEVEN_S:
            return 0.0
        best = self._at + self._come_within + TO_BE_SURE_S
        return math.remainder(due - best, between)
