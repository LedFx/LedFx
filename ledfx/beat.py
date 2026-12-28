"""When the lights are drawn: on one even beat for all of them, 60 a second.

The sound steers it. While the blocks of sound come evenly, each one gives the beat as
soon as all effects have heard it, so the lights show it at once. Where they come in
lumps, or too seldom, or not at all, LedFx gives the beat itself. No light has a clock of
its own: it is due every so many half beats.

There is no clock, thread or lock here. ledfx/drawing.py tells the time, and holds its
lock."""

import math
from functools import lru_cache

BEATS_A_SECOND = 60
BEAT_S = 1 / BEATS_A_SECOND

# How many half beats lie between two frames of a light, and the frame rates that this
# gives. LedFx draws at no other rate.
HALF_BEATS = (1, 2, 3, 4, 5, 6, 8, 10, 12)
FRAME_RATES = tuple(2 * BEATS_A_SECOND // half_beats for half_beats in HALF_BEATS)

# While the sound is steady, a block that comes up to this long before the beat is due, or
# after, gives it at once, but not sooner than this after the last beat. If none has come
# by then, LedFx gives the beat, half a beat to one and a half after the last one.
NEAR_S = BEAT_S / 4
# With other sound, LedFx gives the beat this long after it is due, which is the middle of
# when the blocks come. The latest are then in it, and don't wait for the next one: on
# Windows the blocks come up to 3.3 ms after the middle, and now and then 1 ms later.
AFTER_THE_SOUND_S = 0.005
# The sound is steady when the blocks come this close to when the beat is due. Not on
# Windows, which hands over sound every 10 ms: 20, 20 and 10 ms lie between the blocks.
STEADY_WITHIN_S = 0.003
# It becomes steady once this share of the last beats had such a block, each of which
# counts for SHARE_OF_ONE_BEAT, and stays so down to the second one: a busy computer that
# hears nothing for an eighth of a second stays with the sound.
STEADY_FROM = 0.8
STEADY_DOWN_TO = 0.6
SHARE_OF_ONE_BEAT = 1 / 30
# Each block pulls the beat towards itself by this share of the distance; all that come
# before it together, at most by so much.
PULL = 0.3
MOST_PULL_S = 0.001


@lru_cache(maxsize=256)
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


class Beat:
    """Counts the beats. Times are seconds on any clock that only goes forward."""

    def __init__(self, now: float) -> None:
        # In half beats: an even one is a beat, an odd one is halfway to the next.
        self.number = 0
        self._due = self._due_unpulled = now
        self._halfway_at = float("inf")
        self._given_at = now
        self._had_a_block = False  # close to the beat that is due
        self._steadiness = 0.0
        self._is_steady = False
        self._waits_for_s = AFTER_THE_SOUND_S
        self._look()

    def is_due_at(self, *, or_halfway: bool) -> float:
        """When to call time_passed next, if no sound comes before that: for the beat, or
        for the moment halfway to it as well, which only some lights need."""
        return self.next_at if or_halfway else self._own_at

    def sound_came(self, now: float) -> bool:
        """All effects have heard a block. Returns whether that is a beat."""
        # From the closest beat, which may be the last one.
        off = (now - self._due + BEAT_S / 2) % BEAT_S - BEAT_S / 2
        pulled = self._due + PULL * off - self._due_unpulled
        self._due = self._due_unpulled + max(-MOST_PULL_S, min(MOST_PULL_S, pulled))
        self._look()
        if abs(off) <= STEADY_WITHIN_S:
            self._had_a_block = True
        if (
            not self._is_steady
            or now < self._due - NEAR_S
            or now < self._given_at + NEAR_S
        ):
            return False
        self._give(now)
        return True

    def time_passed(self, now: float) -> bool:
        """Returns whether that is a beat, or halfway to the next."""
        if now >= self._own_at:
            self._give(now)
            return True
        if now >= self._halfway_at:
            self.number += 1
            self._halfway_at = float("inf")
            self.next_at = self._own_at
            return True
        return False

    def _look(self) -> None:
        """Work out when LedFx gives the next beat itself, and the next of either."""
        soonest, latest = self._given_at + BEAT_S / 2, self._given_at + 1.5 * BEAT_S
        self._own_at = max(soonest, min(self._due + self._waits_for_s, latest))
        self.next_at = min(self._halfway_at, self._own_at)

    def _give(self, now: float) -> None:
        self._given_at = now
        # A busy or sleeping computer misses some. They are left out, but counted, and the
        # next one is due when it would have been: a beat that is given late, as nearly
        # all are by a little, makes no later one late.
        beats = 1 + max(0, int((now - self._due) / BEAT_S))
        self.number += 2 * beats - self.number % 2
        self._due = self._due_unpulled = self._due + beats * BEAT_S
        self._steadiness += SHARE_OF_ONE_BEAT * (self._had_a_block - self._steadiness)
        least = STEADY_DOWN_TO if self._is_steady else STEADY_FROM
        self._is_steady = self._steadiness >= least
        self._had_a_block = False
        self._waits_for_s = NEAR_S if self._is_steady else AFTER_THE_SOUND_S
        next_at = self._due if self._is_steady else self._due + self._waits_for_s
        self._halfway_at = max(next_at - BEAT_S / 2, now + BEAT_S / 4)
        self._look()
