"""Finds the button or the fader that somebody uses now, so that they can choose what it
does without knowing its name.

A program that sends OSC says something only when somebody uses it, or again and again by
itself. A lighting desk sends all its channels all the time, and a chase or a fade moves
some of them. So on a desk, one counts that moves alone, and not as it did all along."""

import asyncio
from collections.abc import Callable
from statistics import median
from typing import Literal, NamedTuple, Self

import numpy as np

from ledfx.controls.mappings import ControlKey, DmxKey, OscKey
from ledfx.controls.moves import Moves

# An OSC message that comes again within this many seconds comes by itself, as a clock
# does, or its fader was moving already.
_OSC_QUIET = 2.0
# After a channel of a desk went far, LedFx looks for this long whether others do so too.
_LOOKS_FOR = 0.3
# Others that went far within this many seconds may be part of what runs there.
_RECENT = 4.5
# But one that somebody moved before this one doesn't count once it rests for so long.
_LET_GO = 0.5
# When LedFx has heard a desk for less than this, it waits: the first lamp of a chase
# moves alone.
_KNOWS_AFTER = 4.0
_KNOWS_WELL_AFTER = 20.0
# What runs on a desk shows in what moved within this many seconds.
_RUNS = 12.0
# A lamp has moved about as often as the others. One that did so less often than this share
# of them isn't one of them, once they have moved so many times.
_LESS_OFTEN, _USUAL_TIMES = 0.25, 6
# The same share when all others keep time. Somebody may have tried the fader many times.
_LESS_OFTEN_THAN_STEADY = 0.7
# One that moved fewer times before, and rests, is no program.
_TRIES, _TRIES_OF_A_SET_UP_ONE = 2, 4
_TREMBLES = 2  # a channel that nobody moves can be off by so much
_MOST = 20  # with more at once, nobody can tell

LooksLike = Literal["button", "fader"]


class Used(NamedTuple):
    """What somebody uses now."""

    key: ControlKey
    value: float | None
    lowest: float | None  # since it was found, and None when it sends no number
    highest: float | None
    looks_like: LooksLike


# None, once: something moves on a desk, and LedFx can't tell whether a hand does it.
Tell = Callable[[Used | None], None]


class _Values:
    """What a button or a fader sent."""

    def __init__(self, *values: float | None) -> None:
        self.newest: float | None = None
        self._lowest: float | None = None
        self._highest: float | None = None
        self._is_between = False  # one of them is neither the lowest nor the highest
        for value in values:
            self.add(value)

    @classmethod
    def from_desk(
        cls, newest: int, lowest: int, highest: int, is_between: bool
    ) -> Self:
        """What a channel sent before it was found."""
        values = cls(lowest, highest)
        values.newest, values._is_between = newest, is_between
        return values

    def add(self, value: float | None) -> None:
        self.newest = value
        if value is None:
            return
        if self._lowest is None or self._highest is None:
            self._lowest = self._highest = value
            # A button sends 1 or 127, and no 0.53.
            self._is_between = value != int(value)
        elif value not in (self._lowest, self._highest):
            self._is_between |= self._lowest != self._highest or value != int(value)
            self._lowest = min(self._lowest, value)
            self._highest = max(self._highest, value)

    def of(self, key: ControlKey) -> Used:
        looks_like: LooksLike = "fader" if self._is_between else "button"
        return Used(key, self.newest, self._lowest, self._highest, looks_like)


class Universe(NamedTuple):
    """One that a desk sends, and what its channels did lately."""

    protocol: str
    number: int
    moves: Moves

    def key_of(self, channel: int) -> DmxKey:
        """channel: from 0."""
        return DmxKey(self.number, channel + 1, self.protocol)


_Place = tuple[str, ControlKey]  # the source, and which one there
_DmxPlace = tuple[str, DmxKey]


class _Suspect(NamedTuple):
    """A channel that somebody may move now."""

    place: _DmxPlace
    times_before: int  # that it moved
    is_new: bool  # since the search began
    is_program: bool  # it moves as nobody's hand does
    is_unsure: bool = False


class ControlFinder:
    """Finds one, and then tells of all that it sends. A program on a desk can look like a
    hand. So when somebody uses another one later, that takes the place of a channel. What
    sends OSC is sure, and stays. Loop only.

    is_set_up: whether something is set up for a button or a fader already."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        tell: Tell,
        is_set_up: Callable[[ControlKey], bool],
    ) -> None:
        self._loop = loop
        self._tell = tell
        self._is_set_up = is_set_up
        self._since = loop.time()  # it looks for what somebody moves from then on
        self._found: _Place | None = None
        self._values = _Values()
        self._told_of_none = False
        self._universes: dict[str, Universe] = {}  # by their source
        self._decides: asyncio.TimerHandle | None = None

    def end(self) -> None:
        if self._decides is not None:
            self._decides.cancel()
            self._decides = None

    def forget(self, source: str) -> None:
        """Nothing comes from there any more."""
        self._universes.pop(source, None)

    def _take(self, place: _Place, values: _Values) -> None:
        self._found, self._values = place, values
        self._since = self._loop.time()
        self._tell(values.of(place[1]))

    def heard(
        self, key: ControlKey, value: float | None, *, quiet_for: float, source: str
    ) -> None:
        """An OSC message, see Controls.heard."""
        if self._found == (source, key):
            self._values.add(value)
            self._tell(self._values.of(key))
        elif quiet_for > _OSC_QUIET and (
            self._found is None or isinstance(self._found[1], DmxKey)
        ):
            self._take((source, key), _Values(value))

    def desk_sent(self, source: str, universe: Universe, *, went_far: bool) -> None:
        """A desk sends something else than before. went_far: as Moves.add says."""
        self._universes[source] = universe
        if self._found is not None and self._found[0] == source:
            key = self._found[1]
            assert isinstance(key, DmxKey)
            value = universe.moves.value(key.channel - 1)
            if value != self._values.newest:
                self._values.add(value)
                self._tell(self._values.of(key))
        if went_far and self._decides is None:
            self._decides = self._loop.call_later(_LOOKS_FOR, self._decide)

    def _decide(self) -> None:
        self._decides = None
        if self._found is not None and isinstance(self._found[1], OscKey):
            return
        now = self._loop.time()
        known_for = min(
            (
                now - universe.moves.known_since
                for universe in self._universes.values()
                if universe.moves.went_far_since(now - _RECENT).any()
            ),
            default=_KNOWS_AFTER,
        )
        if known_for < _KNOWS_AFTER:
            wait = _KNOWS_AFTER - known_for
            self._decides = self._loop.call_later(wait, self._decide)
            return
        suspects = self._suspects(now, known_for)
        is_any_new = any(one.is_new for one in suspects)
        place = self._one_of(suspects) if is_any_new else None
        if place is None:
            if self._found is None and not self._told_of_none:
                self._told_of_none = True
                self._tell(None)
        elif place != self._found:
            key = place[1]
            sent = self._universes[place[0]].moves.sent(key.channel - 1)
            self._take(place, _Values.from_desk(*sent))

    def _suspects(self, now: float, known_for: float) -> list[_Suspect]:
        """The channels that somebody may move now. Those that go on as they did all along
        are left out."""
        moving: list[_Suspect] = []
        # How often each channel moved that did lately, and where it is.
        runs: dict[_DmxPlace, int] = {}
        unsteady: set[_DmxPlace] = set()
        is_known = known_for >= _KNOWS_WELL_AFTER
        for source, universe in self._universes.items():
            moves = universe.moves
            times = moves.times_before()
            by_itself = moves.by_themselves()
            is_recent = moves.went_far_since(now - _RECENT)
            is_new = moves.last_began_since(self._since)
            lately = moves.went_far_since(now - _RUNS)
            # Somebody let go of it, and uses the one that they want. More than one may be
            # a chase.
            before = lately & ~is_new
            is_one = is_known and np.count_nonzero(before) == 1
            let_go = before & (is_one and not by_itself.any())
            if self._found is not None and self._found[0] == source:
                key = self._found[1]
                assert isinstance(key, DmxKey)
                let_go[key.channel - 1] = True
            is_recent &= ~(let_go & moves.rest_since(now - _LET_GO))
            for channel in np.flatnonzero(lately).tolist():
                key = universe.key_of(channel)
                place = source, key
                count = int(times[channel])
                is_program = bool(by_itself[channel])
                # Somebody may have tried others before this one.
                is_over = count < _TRIES and not is_recent[channel]
                is_done = count < _TRIES_OF_A_SET_UP_ONE and self._is_set_up(key)
                if is_program or place == self._found or not (is_over or is_done):
                    runs[place] = count
                    if not is_program and place != self._found:
                        unsteady.add(place)
                if is_recent[channel]:
                    is_new_one = bool(is_new[channel])
                    moving.append(_Suspect(place, count, is_new_one, is_program))
        # One that moves by itself can only be it when nothing else moves, but for the other
        # half of a fader with 16 bits.
        if len(runs) > 2:
            moving = [one for one in moving if not one.is_program]
        if len(moving) > _MOST:
            return [one._replace(is_unsure=True) for one in moving]
        counts = sorted(runs.values())
        judged = [self._judge(one, runs, counts, unsteady) for one in moving]
        suspects = [one for one in judged if one is not None]
        # A fader that was set up just now, before the next one, is no other suspect.
        return [
            one for one in suspects if one.is_new or not self._is_set_up(one.place[1])
        ]

    def _judge(
        self,
        one: _Suspect,
        runs: dict[_DmxPlace, int],
        counts: list[int],
        unsteady: set[_DmxPlace],
    ) -> _Suspect | None:
        """None when it is part of what runs there. runs: how often each channel moved,
        counts: the same, sorted, and unsteady: those that don't move by themselves."""
        source, key = one.place
        beside = {
            (source, key._replace(channel=channel))
            for channel in range(key.channel - 1, key.channel + 2)
        }
        if beside <= runs.keys():
            beside = {one.place}  # three in a row are an RGB lamp, say
        others = counts.copy()
        for place in beside & runs.keys():
            others.remove(runs[place])
        if not others:
            return one
        is_found = one.place == self._found or (
            # Or its other half.
            self._found in beside and one.times_before >= _USUAL_TIMES
        )
        if one.is_program or is_found:
            return None
        if runs.keys() - beside == {self._found}:
            # It may take the place of the one before, but no lamp does again and again.
            return one if one.times_before < max(_USUAL_TIMES, others[0]) else None
        if self._found in runs and self._found not in beside:
            others.remove(runs[self._found])
        usual = median(others)
        if one.times_before >= _USUAL_TIMES > usual:
            return None  # what moves so much oftener than the others is a program
        is_steady = unsteady <= beside
        if usual < _USUAL_TIMES and not is_steady:
            return one._replace(is_unsure=True)
        share = _LESS_OFTEN_THAN_STEADY if is_steady else _LESS_OFTEN
        return one if one.times_before < max(1, usual * share) else None

    def _one_of(self, suspects: list[_Suspect]) -> _DmxPlace | None:
        """The one that somebody moves, if only one can be it."""
        if len(suspects) > 2 or any(one.is_unsure for one in suspects):
            return None
        first = min(suspects, key=lambda one: one.place)
        source, key = first.place
        moves = self._universes[source].moves
        channel = key.channel - 1
        # A fader with 16 bits has two channels. The second is so fine that it goes up and
        # down again and again on the way of the first.
        if len(suspects) == 2:
            is_pair = max(suspects, key=lambda one: one.place).place == (
                source,
                key._replace(channel=key.channel + 1),
            )
            if not is_pair:
                return None
            is_fine = moves.turns(channel) == 0 and moves.turns(channel + 1) > 1
            return first.place if is_fine else None
        rest = moves.rest_since(self._loop.time() - _LET_GO)
        moves_too = channel > 0 and not rest[channel - 1]
        if moves_too and moves.strays(channel - 1) > _TREMBLES:
            if moves.turns(channel) > 1 and moves.turns(channel - 1) == 0:
                return source, key._replace(channel=key.channel - 1)
            return None
        return first.place
