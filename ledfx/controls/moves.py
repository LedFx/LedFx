"""What the channels of a lighting desk did lately, to tell a hand from a program.

A desk sends all its channels all the time, and a chase moves some of them again and
again. LedFx remembers that all along, as nobody can tell it from the first move that
comes once somebody looks for a fader. So it has to cost next to nothing."""

from typing import NamedTuple

import numpy as np
import numpy.typing as npt

CHANNELS = 512
FAR = 64  # of 255: this is no mixer that trembles
# A channel that needs longer than this for that is a slow fade, and no hand.
_IN_TIME = 3.0
# After this long, a channel that changes once more makes a new move.
_PAUSE = 1.0
MOST_MOVES = 32  # of each channel are kept
_LATELY = 120.0  # as far back as they count
# Somebody who moves a fader doesn't go on for so long without a pause.
_ENDLESS = 8.0
# Channels that began a move within this many seconds move together.
_TOGETHER = 0.5
_NEWEST = 6  # so many of the last pauses are compared
# Pauses are alike with a difference of this share of them, and this many seconds.
_ALIKE, _ALIKE_SECONDS = 0.05, 0.2

Mask = npt.NDArray[np.bool_]


class Sent(NamedTuple):
    """What a channel sent lately."""

    newest: int
    lowest: int
    highest: int
    is_between: bool  # one of them was neither the lowest nor the highest


class Moves:
    """Of the channels of one universe. They are counted from 0 here."""

    def __init__(self, dmx: bytes, now: float) -> None:
        self.known_since = now
        self._values = _all_channels(dmx)
        self._changed_at = np.full(CHANNELS, -np.inf)
        # A move goes far from here. It is the place some time ago.
        self._from = self._values.copy()
        self._from_at = np.full(CHANNELS, -np.inf)
        self._far_at = np.full(CHANNELS, -np.inf)  # when it went far last
        self._began_at = np.full((CHANNELS, MOST_MOVES), -np.inf)
        self._paused_for = np.full((CHANNELS, MOST_MOVES), np.inf)  # before each move
        self._count = np.zeros(CHANNELS, np.int64)  # of its moves
        self._lowest = self._values.copy()
        self._highest = self._values.copy()
        self._is_between = np.zeros(CHANNELS, np.bool_)
        self._direction = np.zeros(CHANNELS, np.int16)
        self._turns = np.zeros(CHANNELS, np.int64)

    def add(self, dmx: bytes, now: float) -> bool:
        """What it sends now. Whether a channel went far with that."""
        values = _all_channels(dmx)
        at = np.flatnonzero(values != self._values)
        if at.size == 0:
            return False
        last, value = self._values[at], values[at]
        self._values = values
        rested_for = now - self._changed_at[at]
        self._changed_at[at] = now
        is_late = (now - self._from_at[at] > _IN_TIME) | (rested_for > _PAUSE)
        late = at[is_late]
        self._from[late] = last[is_late]
        self._from_at[late] = now
        rested = late[now - self._far_at[late] > _PAUSE]
        self._lowest[rested] = self._highest[rested] = self._from[rested]
        self._is_between[rested] = False
        self._direction[rested] = self._turns[rested] = 0

        lowest, highest = self._lowest[at], self._highest[at]
        is_new = (value != lowest) & (value != highest)
        self._is_between[at] |= is_new & (lowest != highest)
        self._lowest[at] = np.minimum(lowest, value)
        self._highest[at] = np.maximum(highest, value)
        direction = np.sign(value - last)
        self._turns[at] += direction == -self._direction[at]
        self._direction[at] = direction

        is_far = np.abs(value - self._from[at]) >= FAR
        far = at[is_far]
        if far.size == 0:
            return False
        paused_for = now - self._far_at[far]
        is_move = paused_for > _PAUSE
        begins = far[is_move]
        place = self._count[begins] % MOST_MOVES
        self._began_at[begins, place] = now
        self._paused_for[begins, place] = paused_for[is_move]
        self._count[begins] += 1
        self._far_at[far] = now
        self._from[far] = value[is_far]
        self._from_at[far] = now
        return True

    # ---- for a search ----

    def value(self, channel: int) -> int:
        return int(self._values[channel])

    def sent(self, channel: int) -> Sent:
        """Since it stood still."""
        return Sent(
            int(self._values[channel]),
            int(self._lowest[channel]),
            int(self._highest[channel]),
            bool(self._is_between[channel]),
        )

    def turns(self, channel: int) -> int:
        """How often it went the other way since it stood still."""
        return int(self._turns[channel])

    def strays(self, channel: int) -> int:
        """How far it is from where it was a short while ago."""
        return abs(int(self._values[channel]) - int(self._from[channel]))

    def rest_since(self, when: float) -> Mask:
        return self._changed_at < when

    def went_far_since(self, when: float) -> Mask:
        return self._far_at >= when

    def last_began_since(self, when: float) -> Mask:
        """Those whose last move began then or later."""
        return self._last(self._began_at) >= when

    def times_before(self) -> npt.NDArray[np.int64]:
        """How often each moved lately, before its last move. One that goes on endlessly
        counts as if it had moved all the time."""
        last = self._last(self._began_at)
        since = np.where(np.isfinite(last), last, np.inf) - _LATELY
        times = np.count_nonzero(self._began_at >= since[:, None], axis=1) - 1
        return np.where(self._endless(), MOST_MOVES, times)

    def _endless(self) -> Mask:
        is_moved = self._count > 0
        began = np.where(is_moved, self._last(self._began_at), 0)
        return is_moved & (np.where(is_moved, self._far_at, 0) - began > _ENDLESS)

    def by_themselves(self) -> Mask:
        """Those that move as nobody's hand does: endlessly, or again and again after
        the same pause, as a lamp that blinks. And those that move together with them."""
        began = self._last(self._began_at)
        is_moved = self._count > 0
        paused_for = np.where(np.isfinite(self._paused_for), self._paused_for, -1e9)
        last = self._last(paused_for)[:, None]
        newest = np.partition(self._began_at, -_NEWEST, axis=1)[:, -_NEWEST, None]
        alike = (self._began_at >= newest) & np.isfinite(self._began_at)
        alike &= np.abs(paused_for - last) <= _ALIKE * np.abs(last) + _ALIKE_SECONDS
        # The last one is like itself.
        keeps_time = (last[:, 0] > 0) & (np.count_nonzero(alike, axis=1) > 2)
        found = self._endless() | keeps_time
        # A pan with 16 bits has two channels, side by side.
        both = is_moved[1:] & is_moved[:-1]
        apart = np.where(both, began[1:], 0) - np.where(both, began[:-1], 0)
        together = both & (np.abs(apart) <= _TOGETHER)
        beside = np.zeros(CHANNELS, np.bool_)
        beside[1:] |= found[:-1] & together
        beside[:-1] |= found[1:] & together
        return found | beside

    def _last(self, kept: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
        return kept[np.arange(CHANNELS), (self._count - 1) % MOST_MOVES]


def _all_channels(dmx: bytes) -> npt.NDArray[np.int16]:
    values = np.zeros(CHANNELS, np.int16)
    sent = np.frombuffer(dmx, np.uint8, count=min(len(dmx), CHANNELS))
    values[: sent.size] = sent
    return values
