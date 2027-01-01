"""What a recording says, in numbers: recording.json. ledfx.support_package.recording_text
writes recording.txt from the same ones.

docs/developer/support_package.md explains the fields. A program can read them: give FORMAT
another number if one of them goes or means something else."""

import json
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import NamedTuple, TypedDict

from ledfx.log_records import Named
from ledfx.support_package.cleaning import Plain
from ledfx.support_package.kept_draws import DrawnLight, Second
from ledfx.support_package.pause import pause
from ledfx.support_package.recording import RecordedLight, Recording, Stretch

FORMAT = 1
# Of all lights together: those of 100 lights and ten minutes, about 1 MB.
MOST_SECONDS = 60_000
# Nobody sees a light stand still for less.
_STANDS_STILL_S = 0.05
_STANDS_STILL_FRAMES = 3
# What happened so long before can be why.
_JUST_BEFORE_S = 2.0


class Computer(TypedDict):
    processors: int
    all_programs_percent: float | None
    ledfx_processors: float  # 1.0 is all the time of one
    threads_percent: Mapping[Plain, float]  # of one processor


class LoadOfSomeSeconds(TypedDict):
    began_s: float
    ended_s: float
    all_programs_percent: float | None
    ledfx_processors: float
    watching: int


class SecondsOfALight(TypedDict):
    """A list for each value, all of them as long."""

    second: Sequence[int]
    frames: Sequence[int]
    longest_gap_ms: Sequence[float]
    longest_draw_ms: Sequence[float]
    latest_ms: Sequence[float]


class LightFigures(TypedDict):
    light: Named
    leds: int
    effect: str
    wanted_fps: int
    fps: float
    on_s: float
    came_on_s: float
    went_off_s: float | None
    was_deleted: bool
    sends_frames: bool
    frames: int
    drew_nothing: int
    took_ms_average: float | None
    took_ms_longest: float
    computing_ms_average: float | None
    waiting_ms_average: float | None
    effect_ms_average: float | None
    late_ms_average: float | None
    late_ms_longest: float
    longest_gap_ms: float
    one_processor_percent: float | None
    seconds: SecondsOfALight | None


class Moment(TypedDict):
    """A light stood still."""

    began_s: float
    light: Named
    gap_ms: float
    longest_draw_ms: float
    latest_ms: float
    other_lights: int
    all_programs_percent: float | None
    ledfx_processors: float | None
    watching: int | None
    just_before: Mapping[Plain, int]


class Event(TypedDict):
    at_s: float
    what: Plain


class PreviewFigures(TypedDict):
    source: Named
    kind: Plain
    rows: int
    columns: int
    fps: float
    wanted_fps: int
    watchers: int | None  # the old API doesn't tell
    is_of_v1: bool


class Watched(TypedDict):
    pages: int
    obs_sources: int
    listeners_of_v1: int
    mb_a_second: float


class Kept(TypedDict):
    kept: int
    left_out: int


class Figures(TypedDict):
    format: int
    why_none: None
    started_at: Plain
    duration_s: float
    computer: Computer
    watched: Watched
    log_lines: Kept
    frames: Kept
    stretches: list[LoadOfSomeSeconds]
    happened: list[Event]
    moments: list[Moment]
    lights: list[LightFigures]
    previews: list[PreviewFigures]


class NoFigures(TypedDict):
    format: int
    why_none: Plain


def no_figures(why: Plain) -> NoFigures:
    return NoFigures(format=FORMAT, why_none=why)


def figures_of(recording: Recording, processors: int) -> Figures:
    load, drawn = recording.load, recording.drawn
    lights = [
        (light, drawn.lights.get(light.light_id, _NOT_DRAWN))
        for light in recording.lights
    ]
    return Figures(
        format=FORMAT,
        why_none=None,
        # Without its time zone, which would tell where somebody lives.
        started_at=Plain(
            recording.began_at.replace(tzinfo=None).isoformat(timespec="milliseconds")
        ),
        duration_s=_s(recording.seconds),
        computer=Computer(
            processors=processors,
            all_programs_percent=_rounded(load.all_percent),
            ledfx_processors=round(load.processors_for_ledfx, 3),
            threads_percent={
                Plain(name): round(percent, 1) for name, percent in load.threads.items()
            },
        ),
        watched=Watched(
            pages=recording.pages,
            obs_sources=recording.obs_sources,
            listeners_of_v1=recording.listeners_of_v1,
            mb_a_second=_mb_a_second(recording),
        ),
        log_lines=Kept(kept=len(recording.log), left_out=recording.lines_left_out),
        frames=Kept(kept=len(drawn.draws), left_out=drawn.left_out),
        stretches=[
            LoadOfSomeSeconds(
                began_s=_s(one.began),
                ended_s=_s(one.ended),
                all_programs_percent=_rounded(one.load.all_percent),
                ledfx_processors=round(one.load.processors_for_ledfx, 3),
                watching=one.watching,
            )
            for one in recording.stretches
        ],
        happened=[Event(at_s=_s(at), what=what) for at, what in recording.happened],
        moments=_moments(recording, lights),
        lights=_lights(recording, lights),
        previews=_previews(recording),
    )


_NOT_DRAWN = DrawnLight(seconds=(), on_s=0.0)
_Light = tuple[RecordedLight, DrawnLight]


def _s(seconds: float) -> float:
    return round(seconds, 3)


def _ms(seconds: float, digits: int = 2) -> float:
    return round(1000 * seconds, digits)


def _rounded(percent: float | None) -> float | None:
    return None if percent is None else round(percent, 1)


# ---- the lights ----


def _lights(recording: Recording, lights: Sequence[_Light]) -> list[LightFigures]:
    """First those that lack the most frames."""
    room, with_seconds = MOST_SECONDS, set[str]()
    for light, did in sorted(lights, key=lambda one: -one[1].longest_gap):
        room -= len(did.seconds)
        if room < 0:
            break
        with_seconds.add(light.light_id)
    found: list[LightFigures] = []
    for light, did in lights:
        pause()
        seconds = _seconds(did.seconds) if light.light_id in with_seconds else None
        found.append(_light(recording, light, did, seconds))
    return sorted(
        found,
        key=lambda one: one["fps"] / one["wanted_fps"] if one["wanted_fps"] else 1.0,
    )


def _seconds(seconds: Sequence[Second]) -> SecondsOfALight:
    return SecondsOfALight(
        second=[one.number for one in seconds],
        frames=[one.frames for one in seconds],
        longest_gap_ms=[_ms(one.longest_gap, 1) for one in seconds],
        longest_draw_ms=[_ms(one.longest_draw, 1) for one in seconds],
        latest_ms=[_ms(one.latest, 1) for one in seconds],
    )


def _light(
    recording: Recording,
    light: RecordedLight,
    did: DrawnLight,
    seconds: SecondsOfALight | None,
) -> LightFigures:
    # What counts in steps of 16 ms misses most draws that take less.
    knows_computing = not recording.counts_in_steps
    took = computing = late = None
    if did.frames:
        took = did.took / did.frames
        late = _ms(did.late / did.frames)
        if knows_computing:
            computing = min(did.worked_on_frames / did.frames, took)
    went_off = did.went_off
    if went_off is None and not light.is_there:
        went_off = recording.seconds
    return LightFigures(
        light=Named(light.light_id),
        leds=light.leds,
        effect=light.effect,
        wanted_fps=light.wanted_fps,
        fps=round(did.frames / did.on_s, 2) if did.on_s > 0 else 0.0,
        on_s=_s(did.on_s),
        came_on_s=_s(did.came_on),
        went_off_s=None if went_off is None else _s(went_off),
        was_deleted=not light.is_there,
        sends_frames=light.sends_frames,
        frames=did.frames,
        drew_nothing=did.given_up,
        took_ms_average=None if took is None else _ms(took),
        took_ms_longest=_ms(did.longest_draw),
        computing_ms_average=None if computing is None else _ms(computing),
        waiting_ms_average=None
        if took is None or computing is None
        else _ms(took - computing),
        effect_ms_average=None if light.effect_s is None else _ms(light.effect_s),
        late_ms_average=late,
        late_ms_longest=_ms(did.latest),
        longest_gap_ms=_ms(did.longest_gap),
        one_processor_percent=round(100 * did.worked / did.on_s, 1)
        if knows_computing and did.on_s > 0
        else None,
        seconds=seconds,
    )


# ---- when lights stood still ----


class _StoodStill(NamedTuple):
    light: RecordedLight
    second: Second

    @property
    def began(self) -> float:
        return self.second.gap_ended - self.second.longest_gap


def _moments(recording: Recording, lights: Sequence[_Light]) -> list[Moment]:
    """The worst one first."""
    stood_still = [
        _StoodStill(light, second)
        for light, did in lights
        for second in did.seconds
        if second.longest_gap
        > max(_STANDS_STILL_S, _STANDS_STILL_FRAMES / max(light.wanted_fps, 1))
    ]
    stood_still.sort(key=lambda one: -one.second.longest_gap)
    # Often all lights stand still at once: that is one moment. By each second that is
    # part of one or beside it: who stood still with it.
    at: dict[int, set[str]] = {}
    found: list[tuple[_StoodStill, set[str]]] = []
    for one in stood_still:
        with_it = at.get(int(one.began))
        if with_it is None:
            with_it = set[str]()
            found.append((one, with_it))
            for second in range(int(one.began) - 1, int(one.second.gap_ended) + 2):
                at.setdefault(second, with_it)
        with_it.add(one.light.light_id)
    times = [one.at for one in recording.happened]
    return [_moment(recording, one, len(all_) - 1, times) for one, all_ in found]


def _moment(
    recording: Recording, one: _StoodStill, others: int, times: Sequence[float]
) -> Moment:
    began, second = one.began, one.second
    stretch = _stretch_at(recording.stretches, began)
    first = bisect_left(times, began - _JUST_BEFORE_S)
    just_before = Counter(
        happened.what
        for happened in recording.happened[
            first : bisect_right(times, second.gap_ended)
        ]
    )
    return Moment(
        began_s=_s(began),
        light=Named(one.light.light_id),
        gap_ms=_ms(second.longest_gap),
        longest_draw_ms=_ms(second.longest_draw),
        latest_ms=_ms(second.latest),
        other_lights=others,
        all_programs_percent=None
        if stretch is None
        else _rounded(stretch.load.all_percent),
        ledfx_processors=None
        if stretch is None
        else round(stretch.load.processors_for_ledfx, 3),
        watching=None if stretch is None else stretch.watching,
        just_before=just_before,
    )


def _stretch_at(stretches: Sequence[Stretch], at: float) -> Stretch | None:
    return next((one for one in stretches if one.began <= at < one.ended), None)


# ---- the previews ----


def _mb_a_second(recording: Recording) -> float:
    sent = sum(
        3 * one.frames * one.rows * one.columns * max(one.watchers, 1)
        for one in recording.previews
    )
    return round(sent / 1_000_000 / recording.seconds, 3)


def _previews(recording: Recording) -> list[PreviewFigures]:
    """The largest first."""
    by_size = sorted(
        recording.previews, key=lambda one: -one.frames * one.rows * one.columns
    )
    return [
        PreviewFigures(
            source=one.source,
            kind=one.kind,
            rows=one.rows,
            columns=one.columns,
            fps=round(one.frames / recording.seconds, 2),
            wanted_fps=one.wanted_fps,
            watchers=None if one.is_of_v1 else one.watchers,
            is_of_v1=one.is_of_v1,
        )
        for one in by_size
    ]


# ---- as JSON ----


def a_line_each(shown: object) -> str:
    """With one line for each light and each moment: indented as the other files, each
    number of the seconds would have a line of its own."""
    assert isinstance(shown, Mapping)
    parts: list[str] = []
    for name, value in shown.items():
        if isinstance(value, list) and value:
            lines: list[str] = []
            for one in value:
                pause()
                lines.append(f"    {_in_a_line(one)}")
            text = "[\n" + ",\n".join(lines) + "\n  ]"
        else:
            text = _in_a_line(value)
        parts.append(f"  {_in_a_line(name)}: {text}")
    return "{\n" + ",\n".join(parts) + "\n}\n"


def _in_a_line(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ": "))
