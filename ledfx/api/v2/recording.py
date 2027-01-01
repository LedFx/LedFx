"""Records for a few seconds what a running LedFx does, for a support package.

Nothing is measured before and after it, whatever the settings of the lights say."""

import asyncio
import datetime
import logging
import time
from collections import Counter
from contextlib import ExitStack
from dataclasses import replace
from typing import TYPE_CHECKING

from ledfx.drawing import Draw
from ledfx.effects import Effect
from ledfx.events import Event
from ledfx.frame_times import FrameTimes
from ledfx.log_records import Named, RecordedLines
from ledfx.preview import PreviewKind, SentPreview
from ledfx.support_package.cleaning import Plain
from ledfx.support_package.computer import load_between, used_until_now
from ledfx.support_package.recording import (
    RecordedLight,
    RecordedPreview,
    Recording,
)
from ledfx.support_package.shipped import is_shipped

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.virtuals import Virtual

RECORD_FOR_S = 5.0
# 20 MB of memory at most.
MOST_DRAWS = 100_000

_KINDS = {
    PreviewKind.VIRTUAL: Plain("a light"),
    PreviewKind.DEVICE: Plain("a device"),
    PreviewKind.DRAFT: Plain("an effect that is being made"),
    PreviewKind.PART: Plain("a part of a light's effect"),
}


async def record(ledfx: "LedFxCore") -> Recording:
    """Loop only. It takes RECORD_FOR_S."""
    before = await asyncio.to_thread(used_until_now)
    lines, draws = RecordedLines(), _Draws()
    sent: Counter[SentPreview] = Counter()
    clients = set(ledfx.preview_sampler.clients())
    # As they were at the beginning: one can be deleted meanwhile.
    lights = {one.id: _light(one) for one in ledfx.virtuals.values() if one.active}
    times: dict[str, list[FrameTimes]] = {}
    root = logging.getLogger()

    def count(preview: SentPreview) -> None:
        clients.update(preview.clients)
        sent[preview._replace(clients=())] += 1

    began, began_at = time.perf_counter(), datetime.datetime.now()
    with ExitStack() as stops:
        root.addHandler(lines)
        stops.callback(root.removeHandler, lines)
        stops.callback(ledfx.drawing.record(draws.keep))
        stops.callback(ledfx.preview_sampler.record(count))
        for light_id in lights:
            keep = times.setdefault(light_id, []).append
            stops.callback(ledfx.frame_timer.watch(light_id, keep))
        await asyncio.sleep(RECORD_FOR_S)
    seconds = time.perf_counter() - began
    after = await asyncio.to_thread(used_until_now)
    # The effect of a light that is off can still have steps.
    drawn = {one.drawn.light_id for one in draws.kept if not one.drawn.is_step}
    lights |= {
        one.id: _light(one)
        for one in ledfx.virtuals.values()
        if one.active or one.id in drawn
    }
    clients.update(ledfx.preview_sampler.clients())
    obs_sources = sum(client.is_obs for client in clients)
    return Recording(
        began_at=began_at,
        began=began,
        seconds=seconds,
        load=load_between(before, after),
        lights=[_measured(one, times.get(one.light_id, [])) for one in lights.values()],
        # A draw that ends now may still be added to the list itself.
        draws=list(draws.kept),
        draws_left_out=draws.left_out,
        previews=_previews(sent),
        pages=len(clients) - obs_sources,
        obs_sources=obs_sources,
        listeners_of_v1=ledfx.events.count_listeners(Event.VISUALISATION_UPDATE),
        log=list(lines.lines),
        lines_left_out=lines.left_out,
    )


class _Draws:
    """The draws of the drawing threads, which only add to it."""

    def __init__(self) -> None:
        self.kept: list[Draw] = []
        self.left_out = 0

    def keep(self, draw: Draw) -> None:
        if len(self.kept) < MOST_DRAWS:
            self.kept.append(draw)
        else:
            self.left_out += 1


def _light(virtual: "Virtual") -> RecordedLight:
    effect, draft = virtual.running_effect, virtual.draft
    if draft is not None and not draft.is_dark:
        shown: str = _KINDS[PreviewKind.DRAFT]  # it draws in place of the effect
    elif effect is None:
        shown = Plain("without an effect")
    else:
        # The name of somebody's own effect is cleaned. So is the id of one that they
        # made in LedFx, which is in no registry.
        kind = Effect.registry().get(effect.type)
        is_ours = kind is not None and is_shipped(kind.__module__)
        shown = Plain(effect.type) if is_ours else effect.type
    return RecordedLight(
        light_id=virtual.id,
        leds=virtual.led_count,
        effect=shown,
        wanted_fps=virtual.refresh_rate,
        sends_frames=virtual.sends_frames,
    )


def _measured(light: RecordedLight, times: list[FrameTimes]) -> RecordedLight:
    if not times:
        return light
    effect_s = sum(one.draw_s_average for one in times) / len(times)
    return replace(light, effect_s=effect_s)


def _previews(sent: Counter[SentPreview]) -> list[RecordedPreview]:
    found: list[RecordedPreview] = []
    for preview, frames in sent.items():
        stream = preview.stream
        source = stream.source_id
        if stream.kind is PreviewKind.PART:
            source = source.partition("/")[0]  # see id_of_part
        found.append(
            RecordedPreview(
                source=Named(source),
                kind=_KINDS[stream.kind],
                watchers=preview.watchers,
                is_of_v1=preview.is_event,
                wanted_fps=stream.fps,
                frames=frames,
                rows=preview.rows,
                columns=preview.columns,
            )
        )
    return found
