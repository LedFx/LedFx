"""The draws of a recording that can take minutes, in little memory: a row for each second
of each light, and the draws themselves of the last while and of the worst seconds.

Lights stand still now and then. Somebody who records for minutes has one of these
moments in mind, and it must still be there when they stop."""

import heapq
import threading
from array import array
from collections import deque
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

from ledfx.drawing import Draw

# 1 MB of memory, and about as much text. Nine lights fill it in 20 seconds.
MOST_DRAWS = 20_000
# Of each light, as many of its worst seconds as fit into this, but at least one.
_MOST_WORST_DRAWS = 6_000
_MOST_WORST_SECONDS = 3
_DRAWS_OF_A_SECOND = 60


class KeptDraw(NamedTuple):
    """A Draw without its Drawn, which would hold a light that was deleted, or an effect
    that is gone, with all its pixels."""

    light_id: str | None
    is_step: bool
    thread: str
    drew: bool
    began: float
    late: float
    took: float
    worked: float


# What is the same in many draws: the first four of a KeptDraw.
_Kind = tuple[str | None, bool, str, bool]


class Second(NamedTuple):
    """What a light did in one second. Times are in seconds since the recording began."""

    number: int  # 0 is the first one
    frames: int
    longest_gap: float  # from a frame to the next one, which began in this second
    gap_ended: float
    longest_draw: float
    latest: float  # how long after it was due a frame began, at most


_NOTHING_YET = Second(0, 0, 0.0, 0.0, 0.0, 0.0)


class _Seconds:
    """Many of them, in 24 bytes each."""

    def __init__(self) -> None:
        self._values = array("f")

    def add(self, second: Second) -> None:
        self._values.extend(second)

    def copy(self) -> "_Seconds":
        copied = _Seconds()
        copied._values = self._values[:]
        return copied

    def __iter__(self) -> Iterator[Second]:
        values, width = self._values, len(Second._fields)
        for at in range(0, len(values), width):
            number, frames, *times = values[at : at + width]
            yield Second(int(number), int(frames), *times)


class _Draws:
    """Some draws, in 40 bytes each. As objects, Python's garbage collector would go
    through them again and again, and no light is drawn meanwhile."""

    def __init__(self) -> None:
        self._values = array("d")

    def add(self, kind: int, draw: Draw) -> None:
        self._values.extend((kind, draw.began, draw.late, draw.took, draw.worked))

    def copy(self) -> "_Draws":
        copied = _Draws()
        copied._values = self._values[:]
        return copied

    def __len__(self) -> int:
        return len(self._values) // 5

    def as_draws(self, kinds: Sequence[_Kind]) -> Iterator[KeptDraw]:
        for at in range(0, len(self._values), 5):
            kind, began, late, took, worked = self._values[at : at + 5]
            yield KeptDraw(*kinds[int(kind)], began, late, took, worked)


@dataclass(frozen=True)
class DrawnLight:
    """The frames of one light, and the steps of its effect, all together."""

    seconds: Sequence[Second]
    on_s: float  # how long it was on
    came_on: float = 0.0  # the first time, and when it went off for good, if it did
    went_off: float | None = None
    frames: int = 0
    given_up: int = 0  # draws that drew nothing
    took: float = 0.0
    longest_draw: float = 0.0
    late: float = 0.0
    latest: float = 0.0
    worked_on_frames: float = 0.0  # processor time
    worked: float = 0.0  # with the steps
    longest_gap: float = 0.0


@dataclass(frozen=True)
class RecordedDraws:
    lights: Mapping[str, DrawnLight]
    draws: Sequence[KeptDraw]
    left_out: int


@dataclass(eq=False)
class _Source:
    """The frames of one light, or the steps of its effect. One thread at a time draws
    them, so only that one changes what is counted here."""

    is_step: bool
    on_since: float | None = None
    last_began: float | None = None
    seen_on: float = 0.0
    came_on: float | None = None
    went_off: float | None = None
    on_s: float = 0.0
    frames: int = 0
    given_up: int = 0
    took: float = 0.0
    late: float = 0.0
    worked: float = 0.0
    worked_on_frames: float = 0.0
    seconds: _Seconds = field(default_factory=_Seconds)
    # The second that runs, and its draws.
    now: Second = _NOTHING_YET
    draws: _Draws = field(default_factory=_Draws)
    # A heap of the worst seconds whose draws are kept: the gap, the second, the draws. A
    # number that no other has comes before them, as draws can't be compared.
    worst: list[tuple[float, int, int, _Draws]] = field(default_factory=list)

    def goes_on(self, now: float) -> None:
        self.on_since, self.went_off = now, None
        if self.came_on is None:
            self.came_on = now


class KeptDraws:
    """Takes each draw on the thread that drew it, and lets go of old ones."""

    def __init__(self, began: float) -> None:
        self._began = began
        self._looked = began  # when are_on was last told which lights are on
        self._sources: dict[tuple[str | None, bool], _Source] = {}
        # Guards what follows, and worst of each source. Held once a second by each.
        self._lock = threading.Lock()
        self._last: deque[tuple[_Source, Second, _Draws]] = deque()
        self._kinds: dict[_Kind, int] = {}  # and its place in the order
        self._in_last = 0
        self._left_out = 0

    def keep(self, draw: Draw) -> None:
        light_id, is_step = draw.drawn.light_id, draw.drawn.is_step
        source = self._source(light_id, is_step)
        number = int(draw.began - self._began)
        if number > source.now.number:
            self._end_second(source, number)
        kind = light_id, is_step, draw.thread, draw.drew
        if (place := self._kinds.get(kind)) is None:
            with self._lock:
                place = self._kinds.setdefault(kind, len(self._kinds))
        source.draws.add(place, draw)
        source.worked += draw.worked
        if source.is_step:
            return
        if not draw.drew:
            source.given_up += 1
            return
        source.frames += 1
        source.took += draw.took
        source.late += draw.late
        source.worked_on_frames += draw.worked
        last_began, now = source.last_began, source.now
        if last_began is not None:
            now = self._with_gap(now, last_began, draw.began)
        if source.on_since is None:
            if draw.began > self._looked:
                source.goes_on(draw.began)
            elif source.came_on is None:  # it was only on between two looks
                source.came_on = source.went_off = draw.began
        source.now = now._replace(
            frames=now.frames + 1,
            longest_draw=max(now.longest_draw, draw.took),
            latest=max(now.latest, draw.late),
        )
        # One that hung is told of after those that began later, or when it is off.
        if source.on_since is not None:
            source.last_began = max(draw.began, last_began or draw.began)

    def are_on(self, light_ids: Collection[str], now: float) -> None:
        """These lights are on now, and no others: what is off doesn't stand still."""
        # First: a frame that began before now and ends meanwhile switches no light on.
        self._looked = now
        for light_id in light_ids:
            source = self._source(light_id, False)
            if source.on_since is None:
                source.goes_on(now)
                source.last_began = now
            source.seen_on = now
        for (light_id, _), source in list(self._sources.items()):
            if light_id not in light_ids and source.on_since is not None:
                last_began = source.last_began or now
                # If it was still on a while after its last frame, it stood still.
                source.went_off = max(last_began, source.seen_on)
                source.now = self._with_gap(source.now, last_began, source.went_off)
                source.on_s += source.went_off - source.on_since
                source.on_since = source.last_began = None

    def _with_gap(self, second: Second, last_began: float, ended: float) -> Second:
        gap = ended - last_began
        if gap <= second.longest_gap:
            return second
        return second._replace(longest_gap=gap, gap_ended=ended - self._began)

    def have_drawn(self) -> set[str | None]:
        """The ids of the lights that have had a frame."""
        return {
            light_id
            for (light_id, _), source in list(self._sources.items())
            if source.frames
        }

    def until(self, ended: float) -> RecordedDraws:
        """What there is until then. Draws can go on meanwhile."""
        sources = list(self._sources.items())
        with self._lock:
            kept = [some for _, _, some in self._last]
            for _, source in sources:
                kept += [some for *_, some in source.worst]
                kept.append(source.draws.copy())  # more can come
            kinds, left_out = list(self._kinds), self._left_out
        draws = [draw for some in kept for draw in some.as_draws(kinds)]
        lights = {
            light_id: self._drawn(light_id, source, ended)
            for (light_id, is_step), source in sources
            if light_id is not None and not is_step
        }
        return RecordedDraws(lights, draws, left_out)

    def _source(self, light_id: str | None, is_step: bool) -> _Source:
        key = light_id, is_step
        return self._sources.get(key) or self._sources.setdefault(key, _Source(is_step))

    def _drawn(self, light_id: str, source: _Source, ended: float) -> DrawnLight:
        with self._lock:  # a second is in one of the two places
            earlier, now = source.seconds.copy(), source.now
        on_s = source.on_s
        if source.on_since is not None and source.last_began is not None:
            on_s += ended - source.on_since
            now = self._with_gap(now, source.last_began, ended)
        seconds = [*earlier, now]
        steps = self._sources.get((light_id, True))
        return DrawnLight(
            seconds=seconds,
            on_s=on_s,
            came_on=(source.came_on or self._began) - self._began,
            went_off=None if source.went_off is None else source.went_off - self._began,
            frames=source.frames,
            given_up=source.given_up,
            took=source.took,
            longest_draw=max(one.longest_draw for one in seconds),
            late=source.late,
            latest=max(one.latest for one in seconds),
            worked_on_frames=source.worked_on_frames,
            worked=source.worked + (0.0 if steps is None else steps.worked),
            longest_gap=max(one.longest_gap for one in seconds),
        )

    def _end_second(self, source: _Source, number: int) -> None:
        ended, draws = source.now, source.draws
        with self._lock:
            source.now, source.draws = _NOTHING_YET._replace(number=number), _Draws()
            if ended.frames:
                source.seconds.add(ended)
            self._last.append((source, ended, draws))
            self._in_last += len(draws)
            while self._in_last > MOST_DRAWS:
                oldest, second, its_draws = self._last.popleft()
                self._in_last -= len(its_draws)
                self._keep_if_worst(oldest, second, its_draws)

    def _keep_if_worst(self, source: _Source, second: Second, draws: _Draws) -> None:
        fitting = _MOST_WORST_DRAWS // (_DRAWS_OF_A_SECOND * len(self._sources))
        most = 0 if source.is_step else max(1, min(fitting, _MOST_WORST_SECONDS))
        heapq.heappush(
            source.worst, (second.longest_gap, second.number, id(draws), draws)
        )
        while len(source.worst) > most:
            self._left_out += len(heapq.heappop(source.worst)[-1])
