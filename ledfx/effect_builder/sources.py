"""What a setting of a built effect can follow in the sound."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, get_args

SourceName = Literal[
    "bass",
    "lows",
    "mids",
    "highs",
    "volume",
    "pitch",
    "beat",
    "bar",
    "onset",
    "kick",
    "snare",
    "hat",
]


class SourceKind(StrEnum):
    LEVEL = "level"  # from 0 to 1, all the time
    RAMP = "ramp"  # from 0 to 1, and again from 0
    HIT = "hit"  # a moment; 1 when it comes, and then it falls


@dataclass(frozen=True)
class Source:
    label: str
    help: str
    kind: SourceKind
    # How long it takes to follow, unless a setting says otherwise.
    rise_ms: float
    fall_ms: float


def _level(label: str, explained: str) -> Source:
    return Source(label, explained, SourceKind.LEVEL, 0, 200)


def _ramp(label: str, explained: str) -> Source:
    return Source(label, explained, SourceKind.RAMP, 0, 0)


def _hit(label: str, explained: str) -> Source:
    return Source(label, explained, SourceKind.HIT, 0, 300)


SOURCES: Mapping[SourceName, Source] = {
    "bass": _level("Bass", "How loud the bass is"),
    "lows": _level("Low", "How loud the low tones are, including the bass"),
    "mids": _level("Mid", "How loud voices and most instruments are"),
    "highs": _level("High", "How loud cymbals and other high tones are"),
    "volume": _level("Volume", "How loud everything together is"),
    "pitch": _level("Pitch", "How high the clearest tone is"),
    "beat": _ramp("Beat", "Grows from one beat to the next"),
    "bar": _ramp("Bar", "Grows over four beats"),
    "onset": _hit("Any hit", "When any new sound starts"),
    "kick": _hit("Kick", "When the bass drum is hit"),
    "snare": _hit("Snare", "When the snare drum is hit, or hands clap"),
    "hat": _hit("Hi-hat", "When a hi-hat or cymbal is hit"),
}
assert tuple(SOURCES) == get_args(SourceName)
