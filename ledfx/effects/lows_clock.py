"""A clock that runs as fast as the bass is loud."""

from typing import NamedTuple

# Audio comes 60 times a second. When it stops, the clock stops this long after
# the last block.
LONGEST_BLOCK_SECONDS = 0.1


class _LastBlock(NamedTuple):
    heard_at: float
    clock: float
    lows: float


class LowsClock:
    """In a second of the loudest bass it moves on by a second, in silence not at
    all. The audio source keeps it: effects that follow the bass by it show the
    same on all lights, whenever each was started and whatever its frame rate.

    The audio thread moves it on with hear(), and any thread may read it."""

    def __init__(self) -> None:
        # One object, so that a reader never sees half of a new block.
        self._last_block = _LastBlock(heard_at=0.0, clock=0.0, lows=0.0)

    def hear(self, lows: float, now: float) -> None:
        """A block of audio came, with its lows from 0 to 1."""
        self._last_block = _LastBlock(heard_at=now, clock=self.read(now), lows=lows)

    def read(self, now: float) -> float:
        """The clock in seconds; now is timeit.default_timer(), as Effect.now."""
        heard_at, clock, lows = self._last_block
        since = min(max(now - heard_at, 0.0), LONGEST_BLOCK_SECONDS)
        return clock + lows * since
