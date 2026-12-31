"""The effects that a WLED draws itself: which it has, what each of its segments shows,
and choosing another. For WLEDs that LedFx sends the sound to.

LedFx changes the effect of one segment, as WLED's own page does (fxdef): the segment
gets the speed, the intensity and the other settings that the effect comes with, and its
palette if it brings one. Without them some effects are dark: Pixelwave at half the
volume. The segment keeps its colors, and LedFx changes nothing else in the WLED. For
the effect that it shows already, the WLED changes nothing.

The WLED doesn't pass this change on to others (nn). It tells them all that it shows with
its next change, the effect as well. Nothing is saved: after a restart the WLED shows what
it is set to show then.
"""

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Literal, NotRequired

from pydantic import StrictBool, StrictInt, StrictStr, TypeAdapter
from typing_extensions import TypedDict

from ledfx.errors import Conflict, Invalid, NotReady
from ledfx.messages import Message
from ledfx.utils import WLED, WLEDNoAnswer
from ledfx.wled_audio_reactive import (
    ANOTHER_WLED,
    NO_WLED,
    ask,
    is_known_version,
    why_not_ready,
)
from ledfx.wled_discovery import mac_or_none

# In the names, a place that has no effect. WLED looks at how the name begins, and takes
# the next effect for it.
_RESERVED = "RSVD"
# WLED's description of its JSON API has this one too.
_ALSO_RESERVED = "-"
# In what WLED says of an effect that says nothing of it.
_FOR_STRIPS = "1"


class _Info(TypedDict):
    ver: StrictStr
    mac: NotRequired[object]


class _Segment(TypedDict):
    id: StrictInt
    fx: StrictInt
    on: StrictBool
    n: NotRequired[StrictStr]
    start: StrictInt
    stop: StrictInt
    startY: NotRequired[StrictInt]  # only a WLED with a matrix has these two
    stopY: NotRequired[StrictInt]


class _State(TypedDict):
    on: StrictBool
    pl: StrictInt  # its playlist, or -1
    seg: list[_Segment]


_INFO = TypeAdapter(_Info)
_STATE = TypeAdapter(_State)
_TEXTS = TypeAdapter(list[StrictStr])


@dataclass(frozen=True)
class WledEffect:
    """An effect that a WLED draws itself. follows says what of the sound it follows:
    volume is ♪ in WLED, frequencies is ♫. Empty for one that follows none.
    needs_matrix: on a segment that is no matrix (is_matrix) it is mostly a plain
    color."""

    id: int
    name: str
    follows: list[Literal["volume", "frequencies"]]
    needs_matrix: bool


@dataclass(frozen=True)
class WledSegment:
    """Some of a WLED's LEDs, with an effect of their own. name is null for one that
    has none in the WLED."""

    id: int
    name: str | None
    is_on: bool
    wled_effect_id: int
    is_matrix: bool


@dataclass(frozen=True)
class WledEffects:
    """What a WLED can show by itself, and what it shows. is_on: whether the WLED is
    switched on. runs_playlist: it changes its effect by itself, until a person chooses
    one. effects is in WLED's order, and has those that need a matrix only if a segment is
    one."""

    is_on: bool
    runs_playlist: bool
    effects: list[WledEffect]
    segments: list[WledSegment]


async def read_effects(wled: WLED, mac: str | None) -> WledEffects:
    """Raises NotReady for a WLED that does not answer, and Conflict for one that isn't
    the one with this mac, or whose version LedFx doesn't know."""
    with _said_for_people():
        effects = await _effects_of(wled, mac)
        return _shown(effects, await _state_of(wled))


async def choose_effect(
    wled: WLED, mac: str | None, *, segment_id: int, wled_effect_id: int
) -> WledEffects:
    """What it shows then. Raises as read_effects, Invalid for a segment or an effect
    that it doesn't have, and Conflict if it shows another one afterwards."""
    with _said_for_people():
        effects = await _effects_of(wled, mac)
        before = _shown(effects, await _state_of(wled))
    _segment_of(before, segment_id)
    if all(effect.id != wled_effect_id for effect in before.effects):
        raise Invalid(
            Message("wled_without_effect", "This WLED has no such effect."),
            loc=("body", "wled_effect_id"),
        )
    with _said_for_people():
        await ask(wled.choose_effect(segment_id, wled_effect_id))
        after = _shown(effects, await _state_of(wled))
    # Somebody can have deleted the segment meanwhile, or chosen for it too.
    if _segment_of(after, segment_id).wled_effect_id != wled_effect_id:
        raise Conflict(
            Message(
                "wled_shows_another_effect",
                "This WLED is showing a different effect from the one you chose. Try "
                "again.",
            )
        )
    return after


def _segment_of(shown: WledEffects, segment_id: int) -> WledSegment:
    for segment in shown.segments:
        if segment.id == segment_id:
            return segment
    raise Invalid(
        Message("wled_without_segment", "This WLED has no such segment."),
        loc=("body", "segment_id"),
    )


@contextmanager
def _said_for_people() -> Generator[None, None, None]:
    try:
        yield
    except WLEDNoAnswer as error:
        raise NotReady(why_not_ready(error)) from error
    except ValueError as error:  # it refuses, or answers with something else
        raise Conflict(NO_WLED()) from error


async def _effects_of(wled: WLED, mac: str | None) -> list[WledEffect]:
    """All that it has."""
    # One after the other: a WLED has room for one of these answers at a time.
    info = _INFO.validate_python(await ask(wled.get_info()))
    its_mac = mac_or_none(info.get("mac"))
    if mac is not None and its_mac is not None and mac != its_mac:
        raise Conflict(ANOTHER_WLED())
    if not is_known_version(info["ver"]):
        raise Conflict(
            Message(
                "wled_effects_of_unknown_version",
                "LedFx doesn't recognize WLED {version}. Choose the effect in the WLED "
                "itself.",
                version=info["ver"],
            )
        )
    names = _TEXTS.validate_python(await ask(wled.get_effect_names()))
    data = _TEXTS.validate_python(await ask(wled.get_effect_data()))
    return [
        WledEffect(
            id,
            name,
            _follows(flags),
            needs_matrix="2" in flags and _FOR_STRIPS not in flags,
        )
        for id, (name, flags) in enumerate(zip(names, map(_flags, data), strict=False))
        if not name.startswith(_RESERVED) and name != _ALSO_RESERVED
    ]


async def _state_of(wled: WLED) -> _State:
    return _STATE.validate_python(await ask(wled.get_whole_state()))


def _shown(effects: list[WledEffect], state: _State) -> WledEffects:
    segments = [
        WledSegment(
            id=segment["id"],
            name=segment.get("n") or None,
            is_on=segment["on"],
            wled_effect_id=segment["fx"],
            is_matrix=_is_matrix(segment),
        )
        for segment in state["seg"]
    ]
    has_matrix = any(segment.is_matrix for segment in segments)
    return WledEffects(
        is_on=state["on"],
        runs_playlist=state["pl"] >= 0,
        effects=[each for each in effects if has_matrix or not each.needs_matrix],
        segments=segments,
    )


def _is_matrix(segment: _Segment) -> bool:
    """As WLED's Segment::is2D."""
    height = segment.get("stopY", 1) - segment.get("startY", 0)
    return segment["stop"] - segment["start"] > 1 and height > 1


def _flags(data: str) -> str:
    """Of "Rate of fall,Sensitivity;!,!;!;12v;ix=128" the fourth part: 1 for strips, 2
    for matrices, v for the volume, f for the frequencies."""
    parts = data.split(";")
    return (parts[3] if len(parts) > 3 else "") or _FOR_STRIPS


def _follows(flags: str) -> list[Literal["volume", "frequencies"]]:
    follows: list[Literal["volume", "frequencies"]] = []
    if "v" in flags:
        follows.append("volume")
    if "f" in flags:
        follows.append("frequencies")
    return follows
