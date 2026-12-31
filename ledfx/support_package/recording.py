"""What LedFx did for a few seconds, as a support package shows it: a text that says at
once why a light is slow, and each frame. ledfx.api.v2.recording records it.

The text is made of texts of LedFx's own with values in them, as a line of the log is,
and goes through the same cleaning."""

import datetime
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import pairwise

from ledfx.crash_reports import what_a_thread_does
from ledfx.drawing import Draw
from ledfx.log_records import Named, Said
from ledfx.support_package.cleaning import LEFT_OUT, Cleaner, Plain
from ledfx.support_package.computer import Load
from ledfx.support_package.pause import pause

# Windows counts processor time in steps of 16 ms: right for all frames of some seconds
# together, and wrong for one.
COUNTS_IN_STEPS = sys.platform == "win32"
# About 1 MB, and a quarter of that in the zip.
MOST_ROWS = 25_000
_ROWS_AT_ONCE = 1000
_MOST_PREVIEWS = 50


@dataclass(frozen=True)
class RecordedLight:
    """A light that was on, and what isn't in its frames."""

    light_id: str
    leds: int
    effect: str  # Plain, if it is one of LedFx's
    wanted_fps: int
    sends_frames: bool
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


@dataclass(frozen=True)
class Recording:
    began_at: datetime.datetime
    began: float  # by the clock of the draws
    seconds: float
    load: Load
    lights: Sequence[RecordedLight]
    draws: Sequence[Draw]
    draws_left_out: int
    previews: Sequence[RecordedPreview]
    pages: int  # that watched a preview
    obs_sources: int
    listeners_of_v1: int
    log: Sequence[bytes]  # as in ledfx.log.json
    lines_left_out: int
    counts_in_steps: bool = COUNTS_IN_STEPS


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


@dataclass(frozen=True)
class _Drawn:
    """What the frames of one light and the steps of its effect say together."""

    light: RecordedLight
    frames: Sequence[Draw]
    given_up: int  # draws that drew nothing
    worked: float  # processor time in seconds, with the steps
    longest_gap: float
    seconds: float

    @property
    def fps(self) -> float:
        return len(self.frames) / self.seconds

    @property
    def share_of_wanted(self) -> float:
        return self.fps / self.light.wanted_fps if self.light.wanted_fps else 1.0


def _drawn(recording: Recording) -> list[_Drawn]:
    """Each light, and first those that lack the most frames."""
    draws: dict[str, list[Draw]] = {one.light_id: [] for one in recording.lights}
    for draw in recording.draws:
        if draw.drawn.light_id in draws:
            draws[draw.drawn.light_id].append(draw)
    found: list[_Drawn] = []
    for light in recording.lights:
        tried = [one for one in draws[light.light_id] if not one.drawn.is_step]
        frames = [one for one in tried if one.drew]
        # A light that stood still at the beginning or at the end did so too.
        ends = recording.began, recording.began + recording.seconds
        # One that hung is told of after those that began later.
        times = [ends[0], *sorted(one.began for one in frames), ends[1]]
        found.append(
            _Drawn(
                light,
                frames,
                len(tried) - len(frames),
                sum(one.worked for one in draws[light.light_id]),
                max(after - before for before, after in pairwise(times)),
                recording.seconds,
            )
        )
    return sorted(found, key=lambda one: one.share_of_wanted)


def summary(recording: Recording, processors: int) -> Iterator[Said]:
    """What a person reads first, line by line."""
    began = recording.began_at.isoformat(" ", "seconds")
    yield Said(
        "LedFx recorded this for %.1f seconds, from %s.",
        recording.seconds,
        Plain(began),
    )
    yield Said("")
    yield from _of_the_computer(recording, processors)
    yield Said("")
    yield Said("THE LIGHTS THAT WERE ON, first those with too few frames")
    lights = _drawn(recording)
    for drawn in lights:
        yield from _of_a_light(drawn, recording.counts_in_steps)
    if not lights:
        yield Said("  none")
    yield Said("")
    yield from _of_the_previews(recording)
    yield Said("")
    yield Said("%d lines are in recording.log", len(recording.log))
    if recording.lines_left_out:
        yield Said(
            "  %d more are left out, most of them the same again and again",
            recording.lines_left_out,
        )
    rows = min(len(recording.draws), MOST_ROWS)
    yield Said("%d rows are in frames.csv", rows)
    if left_out := len(recording.draws) - rows + recording.draws_left_out:
        yield Said("  %d later ones are left out, or the file would be large", left_out)


def _of_the_computer(recording: Recording, processors: int) -> Iterator[Said]:
    load = recording.load
    yield Said("THE COMPUTER (its processor is in about.json)")
    if load.all_percent is not None:
        yield Said("  All programs together kept it %.0f %% busy", load.all_percent)
    yield Said(
        "  LedFx used %.2f of its %d processors", load.processors_for_ledfx, processors
    )
    for name, percent in sorted(load.threads.items(), key=lambda one: -one[1]):
        if percent >= 1:
            yield Said("    %s: %.0f %% of one", Plain(name), percent)


def _of_a_light(drawn: _Drawn, counts_in_steps: bool) -> Iterator[Said]:
    light, frames = drawn.light, drawn.frames
    yield Said("  %s: %d LEDs, %s", Named(light.light_id), light.leds, light.effect)
    yield Said(
        "    %.1f frames a second, and it should have %d", drawn.fps, light.wanted_fps
    )
    if not light.sends_frames:
        yield Said("    its frames were not sent to a device")
    if frames:
        took = [1000 * one.took for one in frames]
        mean = _mean(took)
        yield Said("    a frame took %.1f ms on average, %.1f at most", mean, max(took))
        computed = min(1000 * _mean([one.worked for one in frames]), mean)
        if counts_in_steps:
            yield Said(
                "    about %.0f ms of that were computing, %.0f waiting",
                computed,
                mean - computed,
            )
        else:
            yield Said(
                "    %.1f ms of that were computing, %.1f waiting",
                computed,
                mean - computed,
            )
        if light.effect_s is not None:
            yield Said("    %.1f ms of it were the effect", 1000 * light.effect_s)
        late = [1000 * one.late for one in frames]
        yield Said(
            "    it began %.1f ms late on average, %.1f at most", _mean(late), max(late)
        )
    yield Said(
        "    the longest time from one frame to the next: %.0f ms",
        1000 * drawn.longest_gap,
    )
    if drawn.given_up:
        yield Said(
            "    %d times it drew nothing: its effect failed, or its settings were being"
            " changed",
            drawn.given_up,
        )
    yield Said(
        "    it kept one processor %.0f %% busy", 100 * drawn.worked / drawn.seconds
    )


def _of_the_previews(recording: Recording) -> Iterator[Said]:
    yield Said("THE PREVIEWS THAT SOMEBODY WATCHED")
    yield Said(
        "  %d pages or programs, and %d browser sources of OBS",
        recording.pages,
        recording.obs_sources,
    )
    if recording.listeners_of_v1:
        yield Said("  %d that use the old API", recording.listeners_of_v1)
    by_size = sorted(
        recording.previews, key=lambda one: -one.frames * one.rows * one.columns
    )
    sent = sum(
        3 * one.frames * one.rows * one.columns * max(one.watchers, 1)
        for one in recording.previews
    )
    if by_size:
        yield Said(
            "  %d previews, and %.2f MB a second for them",
            len(by_size),
            sent / 1_000_000 / recording.seconds,
        )
    for one in by_size[:_MOST_PREVIEWS]:
        yield Said(
            "  %s, %s: %d rows and %d columns",
            one.source,
            one.kind,
            one.rows,
            one.columns,
        )
        fps = one.frames / recording.seconds
        yield Said("    %.1f frames a second, at most %d", fps, one.wanted_fps)
        if one.is_of_v1:
            yield Said("    for the old API")
        else:
            yield Said("    watched by %d", one.watchers)


def frames_csv(recording: Recording, cleaner: Cleaner) -> str:
    """Each frame of a light, and each step of an effect, in the order they were drawn."""
    words = {
        light_id: cleaner.word(light_id) or LEFT_OUT
        for light_id in {draw.drawn.light_id for draw in recording.draws}
        if light_id is not None
    }
    rows = ["light,what,began_ms,late_ms,took_ms,computing_ms,thread"]
    draws = sorted(recording.draws, key=lambda one: one.began)[:MOST_ROWS]
    for number, draw in enumerate(draws, 1):
        if number % _ROWS_AT_ONCE == 0:
            pause()
        light_id = draw.drawn.light_id
        # A draft on no light has none.
        word = "" if light_id is None else words[light_id]
        drew = "step" if draw.drawn.is_step else "frame"
        what = drew if draw.drew else "nothing"
        worked = "" if recording.counts_in_steps else f"{1000 * draw.worked:.2f}"
        rows.append(
            f"{word},{what},{1000 * (draw.began - recording.began):.1f},"
            f"{1000 * draw.late:.2f},{1000 * draw.took:.2f},{worked},"
            f"{what_a_thread_does(draw.thread)}"
        )
    return "\n".join(rows) + "\n"
