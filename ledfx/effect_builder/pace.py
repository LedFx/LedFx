"""Keeps a built effect from taking more time than its light has for it."""

from enum import IntEnum
from statistics import median


class Pace(IntEnum):
    """How an effect is drawn, from the best to the least work."""

    FULL = 0
    # At half the width and half the height, and enlarged.
    HALF_SIZE = 1
    # And only every second frame.
    HALF_RATE = 2


# How long a stretch of frames counts together. Its median is looked at, and not
# its mean, since one stall of a busy PC is not the fault of the effect.
_STRETCH_S = 0.5
_FEWEST_FRAMES = 3
# A slowed effect is tried at the better pace after this long: soon if there
# seems to be room for it, else later, as only a try can tell. Each try that fails
# doubles the wait.
_WAIT_S = 10.0
_WAIT_WITHOUT_ROOM_S = 60.0
_LONGEST_WAIT_S = 600.0
_ENOUGH_ROOM = 0.7
# A try has worked once it has held this long.
_HOLDS_AFTER_S = 10.0


class PaceKeeper:
    """Chooses the pace of one running effect by the time its frames take."""

    def __init__(self, pace: Pace = Pace.FULL) -> None:
        self.pace = pace
        # Not even the slowest pace is enough.
        self.too_slow = False
        self._taken: list[float] = []
        self._worked = 0.0
        self._stretch_began: float | None = None
        # Since when there was time enough, and room for the better pace.
        self._fits_since: float | None = None
        self._room_since: float | None = None
        self._tried_at: float | None = None
        self._failed_tries = 0

    def drew(self, taken: float, worked: float, budget: float, now: float) -> None:
        """A frame took so many seconds, of the budget that it has. worked is how
        long its own thread worked: on a busy computer taken is longer."""
        if self._stretch_began is None:
            self._stretch_began = now
        self._taken.append(taken)
        self._worked += worked
        if now - self._stretch_began < _STRETCH_S or len(self._taken) < _FEWEST_FRAMES:
            return
        usual, usually_worked = median(self._taken), self._worked / len(self._taken)
        self._taken = []
        self._worked = 0.0
        self._stretch_began = now
        if self._tried_at is not None and now - self._tried_at >= _HOLDS_AFTER_S:
            self._tried_at = None
            self._failed_tries = 0
        # At half the rate, there is the time of two frames for each.
        time_for_each = budget * 2 if self.pace is Pace.HALF_RATE else budget
        self._judge(usual, usually_worked, time_for_each)
        if self.pace is not Pace.FULL and self._is_time_for_a_try(usual, budget, now):
            self._go_to(Pace(self.pace - 1))
            self._tried_at = now

    def _judge(self, usual: float, usually_worked: float, budget: float) -> None:
        within = usual <= budget
        # A draft loses its light then, which it mustn't for what others do.
        is_to_blame = usually_worked > budget
        self.too_slow = not within and is_to_blame and self.pace is Pace.HALF_RATE
        if not within and self.pace is not Pace.HALF_RATE:
            self._go_to(Pace(self.pace + 1))
            if self._tried_at is not None:
                self._tried_at = None
                self._failed_tries += 1

    def _go_to(self, pace: Pace) -> None:
        self.pace = pace
        self._fits_since = None
        self._room_since = None

    def _is_time_for_a_try(self, usual: float, budget: float, now: float) -> bool:
        # A guess: full size has four times the pixels.
        better = usual * 4 if self.pace is Pace.HALF_SIZE else usual
        self._fits_since = _since(self._fits_since, usual <= budget, now)
        self._room_since = _since(
            self._room_since, better <= budget * _ENOUGH_ROOM, now
        )
        return self._has_waited(self._room_since, _WAIT_S, now) or self._has_waited(
            self._fits_since, _WAIT_WITHOUT_ROOM_S, now
        )

    def _has_waited(self, since: float | None, wait: float, now: float) -> bool:
        longer = min(wait * 2**self._failed_tries, _LONGEST_WAIT_S)
        return since is not None and now - since >= longer


def _since(since: float | None, holds: bool, now: float) -> float | None:
    """Since when something holds, that held since then before."""
    if not holds:
        return None
    return now if since is None else since
