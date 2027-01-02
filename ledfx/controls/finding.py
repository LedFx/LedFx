"""Finds the button or the fader that somebody uses now, so that they can choose what it
does without knowing its name.

A program that sends OSC says something only when somebody uses it, or again and again by
itself. A lighting desk sends all its channels all the time, and a chase or a fade moves
some of them. So on a desk, one counts that had stood still and then moves by itself."""

import asyncio
from bisect import bisect_left
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from itertools import islice
from typing import Literal, NamedTuple

from ledfx.controls.mappings import ControlKey, DmxKey

# An OSC message that comes again within this many seconds comes by itself, as a clock
# does, or its fader was moving already.
_OSC_QUIET = 2.0
# A channel of a desk that stood still for this long isn't part of what runs there.
_DMX_QUIET = 1.0
_FAR_ENOUGH = 64  # of 255: this is no mixer that trembles
# So long LedFx looks whether others move at the same time.
_LOOKS_FOR = 0.3
# Lamps of a chase or a fade begin to move at the same moment, give or take this much.
_TOGETHER = 0.03
_WAYS = 10  # of each channel are kept
_PAUSE = 0.1  # after this long, a channel that moves on begins anew

LooksLike = Literal["button", "fader"]


class Used(NamedTuple):
    """What somebody uses now."""

    key: ControlKey
    value: float | None
    lowest: float | None  # since it was found, and None when it sends no number
    highest: float | None
    looks_like: LooksLike


# None: several channels of a desk move at the same time.
Tell = Callable[[Used | None], None]


class _Values:
    """What a button or a fader sent."""

    def __init__(self, *values: float | None) -> None:
        self.newest: float | None = None
        self._lowest: float | None = None
        self._highest: float | None = None
        self._is_between = False  # one of them is neither the lowest nor the highest
        self._goes_up: bool | None = None
        self.turns = 0  # how often it began to go the other way
        for value in values:
            self.add(value)

    def add(self, value: float | None) -> None:
        last, self.newest = self.newest, value
        if value is None:
            return
        if last is not None and value != last:
            goes_up = value > last
            self.turns += self._goes_up is not None and self._goes_up != goes_up
            self._goes_up = goes_up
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


class _Way:
    """What a channel of a desk went in one direction, without a pause."""

    def __init__(self, began_at: float, value: float) -> None:
        self.began_at = began_at
        self._value = value
        self.length = 0.0  # with a sign

    def goes_on(self, value: float) -> bool:
        """Whether this is the same direction."""
        return (value - self._value) * self.length >= self.length**2

    def go_on(self, value: float) -> None:
        self.length = value - self._value

    def is_long(self) -> bool:
        return abs(self.length) >= _FAR_ENOUGH / 2


class _Channel:
    """A channel of a desk that moves, or has."""

    def __init__(self, looked_at: float, value: float) -> None:
        self._moved_at = looked_at  # as far as it is known
        self._began_at: float | None = None  # after it stood still
        self._from = value
        self._went_far = False  # from there
        self._ways: deque[_Way] = deque(maxlen=_WAYS)
        self.values = _Values(value)

    def move(self, value: float, last: float, now: float) -> None:
        stood_for = now - self._moved_at
        if stood_for >= _DMX_QUIET:
            self._began_at = now
            self._from = last
            self._went_far = False
            self.values = _Values(last)
        self._moved_at = now
        self.values.add(value)
        self._went_far |= abs(value - self._from) >= _FAR_ENOUGH
        if not self._ways or stood_for >= _PAUSE or not self._ways[-1].goes_on(value):
            self._ways.append(_Way(now, last))
        self._ways[-1].go_on(value)

    def stood_still(self) -> bool:
        return self._began_at is not None

    def may_be_it(self) -> bool:
        return self.stood_still() and self._went_far

    def long_ways(self) -> list[_Way]:
        return [way for way in self._ways if way.is_long()]

    def go_on_from_here(self) -> None:
        """It was one of several. It has to go far again, alone."""
        assert self.values.newest is not None
        self._from = self.values.newest
        self._went_far = False


_Place = tuple[str, ControlKey]  # the source, and which one there
_DmxPlace = tuple[str, DmxKey]


class ControlFinder:
    """Finds one, and then tells of all that it sends. Loop only."""

    def __init__(self, loop: asyncio.AbstractEventLoop, tell: Tell) -> None:
        self._loop = loop
        self._tell = tell
        self._began_at = loop.time()
        self._found: _Place | None = None
        self._values = _Values()
        self._channels: dict[str, dict[DmxKey, _Channel]] = {}  # of each source
        self._decides: asyncio.TimerHandle | None = None

    def end(self) -> None:
        if self._decides is not None:
            self._decides.cancel()

    def forget(self, source: str) -> None:
        """Nothing comes from there any more."""
        self._channels.pop(source, None)

    def heard(
        self,
        key: ControlKey,
        value: float | None,
        *,
        last: float | None,
        quiet_for: float,
        source: str,
    ) -> None:
        """See Controls.heard."""
        if self._found is not None:
            if self._found == (source, key):
                self._values.add(value)
                self._tell(self._values.of(key))
        elif isinstance(key, DmxKey):
            if value is not None and last is not None:
                self._channel_moved(source, key, value, last)
        elif quiet_for > _OSC_QUIET:
            self._take((source, key), _Values(value))

    def _take(self, place: _Place, values: _Values) -> None:
        self.end()
        self._found, self._values = place, values
        self._channels.clear()
        self._tell(values.of(place[1]))

    def _channel_moved(
        self, source: str, key: DmxKey, value: float, last: float
    ) -> None:
        now = self._loop.time()
        channels = self._channels.setdefault(source, {})
        channel = channels.setdefault(key, _Channel(self._began_at, last))
        channel.move(value, last, now)
        if channel.may_be_it() and self._decides is None:
            self._decides = self._loop.call_later(_LOOKS_FOR, self._decide)

    def _decide(self) -> None:
        self._decides = None
        channels = {
            (source, key): channel
            for source, of_source in self._channels.items()
            for key, channel in of_source.items()
        }
        far = [place for place in channels if channels[place].may_be_it()]
        if not far:
            return  # its desk has gone
        starts = sorted(
            (way.began_at, place)
            for place, channel in channels.items()
            for way in channel.long_ways()
        )
        alone = [place for place in far if _began_alone(channels, place, starts)]
        rivals = sorted(alone or far)
        for first in (_before(rivals[0]), rivals[0]):
            if {*rivals} <= {first, _after(first)} and _has_fine_part(channels, first):
                self._take(first, channels[first].values)
                return
        if len(alone) == 1:
            self._take(alone[0], channels[alone[0]].values)
            return
        for place in far:
            channels[place].go_on_from_here()
        self._tell(None)


def _began_alone(
    channels: Mapping[_DmxPlace, _Channel],
    place: _DmxPlace,
    starts: Sequence[tuple[float, _DmxPlace]],
) -> bool:
    """Whether no other channel began to move at the same moment as this one did on the
    way that it is on. starts: when each of them began to go far, in order."""
    began_at = channels[place].long_ways()[-1].began_at
    first = bisect_left(starts, began_at - _TOGETHER, key=lambda start: start[0])
    for at, other in islice(starts, first, None):
        if at > began_at + _TOGETHER:
            break
        if other != place:
            return False
    return True


def _has_fine_part(channels: Mapping[_DmxPlace, _Channel], first: _DmxPlace) -> bool:
    """Whether this channel and the next are one fader with 16 bits. The second is so
    fine that it goes up and down again and again on the way of the first, and goes far
    before it."""
    channel, fine = channels.get(first), channels.get(_after(first))
    return (
        channel is not None
        and fine is not None
        and channel.stood_still()
        and channel.values.turns == 0
        and fine.values.turns >= 2
    )


def _before(place: _DmxPlace) -> _DmxPlace:
    source, (universe, channel) = place
    return source, DmxKey(universe, channel - 1)


def _after(place: _DmxPlace) -> _DmxPlace:
    source, (universe, channel) = place
    return source, DmxKey(universe, channel + 1)
