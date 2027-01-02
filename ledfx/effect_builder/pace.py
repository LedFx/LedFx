"""Keeps a built effect from taking more time than its light has for it."""

from enum import IntEnum
from statistics import median


class Pace(IntEnum):
    """How an effect is drawn, from the best to the least work."""

    FULL = 0
    # At half the width and half the height, and enlarged.
    HALF_SIZE = 1
    # Every second frame, at full size. For one whose time goes into effects of LedFx,
    # which are drawn at full size in any case.
    EVERY_SECOND_FRAME = 2
    # At half the size, and only every second frame.
    HALF_RATE = 3

    @property
    def is_half_size(self) -> bool:
        return self in (Pace.HALF_SIZE, Pace.HALF_RATE)

    @property
    def leaves_out_frames(self) -> bool:
        return self in (Pace.EVERY_SECOND_FRAME, Pace.HALF_RATE)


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
        # Of taken, by effects of LedFx in its layers.
        self._taken_by_effects: list[float] = []
        self._worked = 0.0
        self._stretch_began: float | None = None
        # Since when there was time enough, and room for the better pace.
        self._fits_since: float | None = None
        self._room_since: float | None = None
        self._tried_at: float | None = None
        self._failed_tries = 0

    def drew(
        self,
        taken: float,
        worked: float,
        budget: float,
        now: float,
        by_effects: float = 0.0,
    ) -> None:
        """A frame took so many seconds, of the budget that it has. by_effects is what
        effects of LedFx in its layers took of them. worked is how long its own thread
        worked for the rest: on a busy computer taken is longer."""
        if self._stretch_began is None:
            self._stretch_began = now
        self._taken.append(taken)
        self._taken_by_effects.append(by_effects)
        self._worked += worked
        if now - self._stretch_began < _STRETCH_S or len(self._taken) < _FEWEST_FRAMES:
            return
        usual, usually_worked = median(self._taken), self._worked / len(self._taken)
        usually_by_effects = median(self._taken_by_effects)
        self._taken = []
        self._taken_by_effects = []
        self._worked = 0.0
        self._stretch_began = now
        if self._tried_at is not None and now - self._tried_at >= _HOLDS_AFTER_S:
            self._tried_at = None
            self._failed_tries = 0
        # With every second frame left out, there is the time of two for each.
        time_for_each = budget * 2 if self.pace.leaves_out_frames else budget
        effects_take_most = usually_by_effects > usual / 2
        self._judge(usual, usually_worked, time_for_each, effects_take_most)
        if self.pace is Pace.FULL:
            return
        better = self._better_pace(effects_take_most)
        if self._is_time_for_a_try(better, usual, usually_by_effects, budget, now):
            self._go_to(better)
            self._tried_at = now

    def _judge(
        self,
        usual: float,
        usually_worked: float,
        budget: float,
        effects_take_most: bool,
    ) -> None:
        within = usual <= budget
        # A draft loses its light then, which it mustn't for what others do. Nor for
        # its effects of LedFx: each may run on that light by itself.
        is_to_blame = usually_worked > budget
        self.too_slow = not within and is_to_blame and self.pace is Pace.HALF_RATE
        if within:
            return
        # Coarser layers help however long the effects beside them take, if they are
        # too much by themselves.
        slower = self._slower_pace(effects_take_most and not is_to_blame)
        if slower is not self.pace:
            self._go_to(slower)
            if self._tried_at is not None:
                self._tried_at = None
                self._failed_tries += 1

    def _slower_pace(self, effects_take_most: bool) -> Pace:
        """The next one that helps, or the present one if none does."""
        match self.pace:
            case Pace.FULL:
                return Pace.EVERY_SECOND_FRAME if effects_take_most else Pace.HALF_SIZE
            case Pace.EVERY_SECOND_FRAME if effects_take_most:
                return self.pace
            case _:
                return Pace.HALF_RATE

    def _better_pace(self, effects_take_most: bool) -> Pace:
        if self.pace is not Pace.HALF_RATE:
            return Pace.FULL
        return Pace.EVERY_SECOND_FRAME if effects_take_most else Pace.HALF_SIZE

    def _go_to(self, pace: Pace) -> None:
        self.pace = pace
        self._fits_since = None
        self._room_since = None

    def _is_time_for_a_try(
        self, better: Pace, usual: float, by_effects: float, budget: float, now: float
    ) -> bool:
        # A guess: full size has four times the pixels.
        is_larger = self.pace.is_half_size and not better.is_half_size
        at_better = by_effects + (usual - by_effects) * 4 if is_larger else usual
        room = budget * 2 if better.leaves_out_frames else budget
        self._fits_since = _since(self._fits_since, usual <= room, now)
        self._room_since = _since(
            self._room_since, at_better <= room * _ENOUGH_ROOM, now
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
