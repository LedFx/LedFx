"""recording.txt: what a person reads first. It says at once why a light is slow, and when
that was worst.

It is made of texts of LedFx's own with values in them, as a line of the log is, and goes
through the same cleaning. The values are those of recording.json."""

import datetime
from collections.abc import Iterator

from ledfx.log_records import Said
from ledfx.support_package.cleaning import Plain
from ledfx.support_package.figures import Figures, Kept, LightFigures, Moment

_MOST_PREVIEWS = 50
_MOST_MOMENTS = 10
# LedFx looks once a second which lights are on.
_A_LOOK_S = 1.5


def summary(figures: Figures) -> Iterator[Said]:
    """Line by line."""
    began = datetime.datetime.fromisoformat(figures["started_at"])
    yield Said(
        "LedFx recorded this for %.1f seconds, from %s.",
        figures["duration_s"],
        Plain(f"{began:%Y-%m-%d %H:%M:%S}"),
    )
    yield Said("")
    yield from _of_the_computer(figures)
    yield Said("")
    yield Said("THE LIGHTS THAT WERE ON, first those with too few frames")
    for light in figures["lights"]:
        yield from _of_a_light(light, began, figures["duration_s"])
    if not figures["lights"]:
        yield Said("  none")
    yield Said("")
    yield Said("WHEN IT WAS WORST, by the clock of the computer")
    moments = figures["moments"]
    for moment in moments[:_MOST_MOMENTS]:
        yield from _of_a_moment(moment, began)
    if not moments:
        yield Said("  no light stood still")
    if len(moments) > _MOST_MOMENTS:
        yield Said("  %d more are in recording.json", len(moments) - _MOST_MOMENTS)
    yield Said("")
    yield from _of_the_previews(figures)
    yield Said("")
    log, frames = figures["log_lines"], figures["frames"]
    yield Said("%d lines are in recording.log", log["kept"])
    if log["left_out"]:
        yield Said(
            "  %s more are left out: the same again and again, or too old",
            _left_out(log),
        )
    yield Said("%d rows are in frames.csv", frames["kept"])
    if frames["left_out"]:
        yield Said(
            "  %s older ones are left out, but not those of the worst seconds",
            _left_out(frames),
        )


def _left_out(counted: Kept) -> Plain:
    """It can be some millions. As a number it would look like somebody's phone's."""
    return Plain(counted["left_out"])


def _of_the_computer(figures: Figures) -> Iterator[Said]:
    computer = figures["computer"]
    yield Said("THE COMPUTER (its processor is in about.json)")
    if computer["all_programs_percent"] is not None:
        yield Said(
            "  All programs together kept it %.0f %% busy",
            computer["all_programs_percent"],
        )
    yield Said(
        "  LedFx used %.2f of its %d processors",
        computer["ledfx_processors"],
        computer["processors"],
    )
    threads = computer["threads_percent"]
    for name, percent in sorted(threads.items(), key=lambda one: -one[1]):
        if percent >= 1:
            yield Said("    %s: %.0f %% of one", Plain(name), percent)


def _of_a_light(
    light: LightFigures, began: datetime.datetime, duration_s: float
) -> Iterator[Said]:
    yield Said("  %s: %d LEDs, %s", light["light"], light["leds"], light["effect"])
    yield Said(
        "    %.1f frames a second, and it should have %d",
        light["fps"],
        light["wanted_fps"],
    )
    if light["came_on_s"] > _A_LOOK_S:
        yield Said("    it came on at %s", _clock(began, light["came_on_s"]))
    if light["went_off_s"] is not None:
        went_off = _clock(began, light["went_off_s"])
        if light["was_deleted"]:
            yield Said("    it was deleted at %s", went_off)
        else:
            yield Said("    it was switched off at %s", went_off)
    if light["on_s"] < duration_s - _A_LOOK_S:
        yield Said("    it was on for %.1f seconds, and only they count", light["on_s"])
    if not light["sends_frames"]:
        yield Said("    its frames were not sent to a device")
    if light["took_ms_average"] is not None:
        yield Said(
            "    a frame took %.1f ms on average, %.1f at most",
            light["took_ms_average"],
            light["took_ms_longest"],
        )
    if light["computing_ms_average"] is not None:
        yield Said(
            "    %.1f ms of that were computing, %.1f waiting",
            light["computing_ms_average"],
            light["waiting_ms_average"],
        )
    if light["effect_ms_average"] is not None:
        yield Said("    %.1f ms of it were the effect", light["effect_ms_average"])
    if light["late_ms_average"] is not None:
        yield Said(
            "    it began %.1f ms late on average, %.1f at most",
            light["late_ms_average"],
            light["late_ms_longest"],
        )
    yield Said(
        "    the longest time from one frame to the next: %.0f ms",
        light["longest_gap_ms"],
    )
    if light["drew_nothing"]:
        yield Said(
            "    %d times it drew nothing: its effect failed, or its settings were being"
            " changed",
            light["drew_nothing"],
        )
    if light["one_processor_percent"] is not None:
        yield Said(
            "    it kept one processor %.0f %% busy", light["one_processor_percent"]
        )


def _of_a_moment(moment: Moment, began: datetime.datetime) -> Iterator[Said]:
    yield Said(
        "  %s, %.1f seconds after the beginning",
        _clock(began, moment["began_s"]),
        moment["began_s"],
    )
    yield Said("    %s stood still for %.0f ms", moment["light"], moment["gap_ms"])
    yield Said(
        "    in that second a frame took %.0f ms at most, and began %.0f ms late at most",
        moment["longest_draw_ms"],
        moment["latest_ms"],
    )
    if moment["other_lights"]:
        yield Said("    %d other lights stood still too", moment["other_lights"])
    if moment["all_programs_percent"] is not None:
        yield Said("    the computer was %.0f %% busy", moment["all_programs_percent"])
    if moment["ledfx_processors"] is not None:
        yield Said("    LedFx used %.2f processors", moment["ledfx_processors"])
        yield Said("    %d pages or programs watched", moment["watching"])
    for what, times in moment["just_before"].items():
        yield Said("    just before or meanwhile: %s (%d times)", Plain(what), times)


def _clock(began: datetime.datetime, seconds: float) -> Plain:
    return Plain(f"{began + datetime.timedelta(seconds=seconds):%H:%M:%S}")


def _of_the_previews(figures: Figures) -> Iterator[Said]:
    watched, previews = figures["watched"], figures["previews"]
    yield Said("THE PREVIEWS THAT SOMEBODY WATCHED")
    yield Said(
        "  %d pages or programs, and %d browser sources of OBS",
        watched["pages"],
        watched["obs_sources"],
    )
    if watched["listeners_of_v1"]:
        yield Said("  %d that use the old API", watched["listeners_of_v1"])
    if previews:
        yield Said(
            "  %d previews, and %.2f MB a second for them",
            len(previews),
            watched["mb_a_second"],
        )
    for one in previews[:_MOST_PREVIEWS]:
        yield Said(
            "  %s, %s: %d rows and %d columns",
            one["source"],
            one["kind"],
            one["rows"],
            one["columns"],
        )
        yield Said(
            "    %.1f frames a second, at most %d", one["fps"], one["wanted_fps"]
        )
        if one["watchers"] is None:
            yield Said("    for the old API")
        else:
            yield Said("    watched by %d", one["watchers"])
