"""What LedFx did for some seconds or minutes, as ledfx.api.v2.recording records it, and
the table of the frames that were kept. Others make what it says of them:
ledfx.support_package.figures."""

import datetime
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from typing import NamedTuple

from ledfx.crash_reports import what_a_thread_does
from ledfx.log_records import Named
from ledfx.support_package.cleaning import LEFT_OUT, Cleaner, Plain
from ledfx.support_package.computer import Load
from ledfx.support_package.kept_draws import RecordedDraws
from ledfx.support_package.pause import pause

# Windows counts processor time in steps of 16 ms, and most draws begin just after one: a
# light that drew for 1.0 ms each time had computed for 0.
COUNTS_IN_STEPS = sys.platform == "win32"
_ROWS_AT_ONCE = 1000


@dataclass(frozen=True)
class RecordedLight:
    """A light that was on, and what isn't in its frames."""

    light_id: str
    leds: int
    effect: str  # Plain, if it is one of LedFx's
    wanted_fps: int
    sends_frames: bool
    is_there: bool = True  # at the end: else it was deleted
    effect_s: float | None = None  # of a frame, what the effect took, on average


@dataclass(frozen=True)
class RecordedPreview:
    """The previews of one source at one size and rate that somebody watched."""

    source: Named
    kind: Plain
    watchers: int
    is_of_v1: bool  # then watchers is 0
    wanted_fps: int
    frames: int
    rows: int
    columns: int


class Stretch(NamedTuple):
    """How busy the computer was for some seconds. Times are in seconds since the
    recording began."""

    began: float
    ended: float
    load: Load
    watching: int  # pages and programs that showed a preview at its end


class Happened(NamedTuple):
    """Something that can make a light stand still for a moment."""

    at: float
    what: Plain


@dataclass(frozen=True)
class Recording:
    began_at: datetime.datetime  # with its time zone
    began: float  # by the clock of the draws
    seconds: float
    load: Load
    stretches: Sequence[Stretch]
    happened: Sequence[Happened]
    lights: Sequence[RecordedLight]
    drawn: RecordedDraws
    previews: Sequence[RecordedPreview]
    pages: int  # that watched a preview
    obs_sources: int
    listeners_of_v1: int
    log: Sequence[bytes]  # as in ledfx.log.json
    lines_left_out: int
    counts_in_steps: bool = COUNTS_IN_STEPS


def _words(light_ids: set[str | None], cleaner: Cleaner) -> dict[str | None, str]:
    """What stands for each light in a table. A draft on no light has none."""
    return {
        light_id: "" if light_id is None else cleaner.word(light_id) or LEFT_OUT
        for light_id in light_ids
    }


def frames_csv(recording: Recording, cleaner: Cleaner) -> str:
    """Each frame that was kept, and each step of an effect, in the order they were
    drawn."""
    words = _words({one.light_id for one in recording.drawn.draws}, cleaner)
    rows = ["light,what,began_ms,late_ms,took_ms,computing_ms,thread"]
    draws = sorted(recording.drawn.draws, key=lambda one: one.began)
    for number, draw in enumerate(draws, 1):
        if number % _ROWS_AT_ONCE == 0:
            pause()
        drew = "step" if draw.is_step else "frame"
        what = drew if draw.drew else "nothing"
        worked = "" if recording.counts_in_steps else f"{1000 * draw.worked:.2f}"
        rows.append(
            f"{words[draw.light_id]},{what},"
            f"{1000 * (draw.began - recording.began):.1f},"
            f"{1000 * draw.late:.2f},{1000 * draw.took:.2f},{worked},"
            f"{what_a_thread_does(draw.thread)}"
        )
    return "\n".join(rows) + "\n"
