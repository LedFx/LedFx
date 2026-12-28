"""How a setting follows the sound: what a running effect hears, and levels that
take their time to rise and to fall."""

from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass

from ledfx.effect_builder.frame import Floats, share_left
from ledfx.effect_builder.parameters import Follow
from ledfx.effect_builder.sources import SOURCES, SourceKind, SourceName


@dataclass(frozen=True)
class Signals:
    """What an effect hears at one moment. Every number is finite, and nothing
    in it changes later."""

    # Of each level and ramp, from 0 to 1.
    levels: Mapping[SourceName, float]
    # How often each hit has come so far. A count, so that none is missed or
    # taken twice, however the frames fall.
    hits: Mapping[SourceName, int]
    # How loud each tone is, from low to high, about 0 to 1.
    spectrum: Floats
    # The hits that came last so long ago that they are not to be shown now.
    late: AbstractSet[SourceName] = frozenset()
    # Whether the ramps move with a beat. They rest while the music is silent.
    has_beat: bool = True


@dataclass(frozen=True)
class Response:
    """A source with the times that something takes to follow it."""

    source: SourceName
    rise_ms: float
    fall_ms: float

    @classmethod
    def usual(cls, source: SourceName) -> "Response":
        """As in a formula, and wherever no times are given."""
        return cls(source, SOURCES[source].rise_ms, SOURCES[source].fall_ms)

    @classmethod
    def of(cls, follow: Follow) -> "Response":
        usual = cls.usual(follow.follow)
        return cls(
            follow.follow,
            usual.rise_ms if follow.rise_ms is None else follow.rise_ms,
            usual.fall_ms if follow.fall_ms is None else follow.fall_ms,
        )


# As near to its goal as rise_ms and fall_ms are measured.
_THERE = 0.95
# See drawing._OUT.
_GONE = 1 / 1024


@dataclass(frozen=True)
class FollowedLevel:
    """How far a Response has come."""

    value: float = 0.0
    # A hit came, and the level is still on its way up.
    rising: bool = False

    def after(
        self,
        response: Response,
        signals: Signals,
        new_hits: AbstractSet[SourceName],
        passed: float,
    ) -> "FollowedLevel":
        """The level passed seconds later."""
        source = response.source
        if SOURCES[source].kind is SourceKind.HIT:
            return self._after_hits(response, source in new_hits, passed)
        return self._after_level(response, signals.levels.get(source, 0.0), passed)

    def _after_level(
        self, response: Response, now: float, passed: float
    ) -> "FollowedLevel":
        time_ms = response.rise_ms if now > self.value else response.fall_ms
        return FollowedLevel(now + (self.value - now) * share_left(passed, time_ms))

    def _after_hits(
        self, response: Response, came: bool, passed: float
    ) -> "FollowedLevel":
        if came or self.rising:
            # The frame in which it gets there shows it there, however long the
            # frame is. So a slow light shows a short flash too.
            value = 1 - (1 - self.value) * share_left(passed, response.rise_ms)
            return FollowedLevel(value, rising=value < _THERE)
        value = self.value * share_left(passed, response.fall_ms)
        return FollowedLevel(value if value >= _GONE else 0.0)
