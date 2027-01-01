"""Records what a running LedFx does, for a support package: for a few seconds, or for as
long as somebody needs to make a problem happen.

Nothing is measured before and after it, whatever the settings of the lights say."""

import asyncio
import datetime
import logging
import time
from collections import Counter, deque
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import replace
from typing import TYPE_CHECKING

from ledfx.drawing import EndedThread
from ledfx.effects import Effect
from ledfx.events import Event
from ledfx.frame_times import FrameTimes
from ledfx.log_records import Named, RecordedLines
from ledfx.preview import PreviewClient, PreviewKind, SentPreview
from ledfx.support_package.cleaning import Plain
from ledfx.support_package.computer import Used, load_between, used_until_now
from ledfx.support_package.kept_draws import KeptDraws
from ledfx.support_package.recording import (
    Happened,
    RecordedLight,
    RecordedPreview,
    Recording,
    Stretch,
)
from ledfx.support_package.shipped import is_shipped

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.virtuals import Virtual

_LOGGER = logging.getLogger(__name__)

RECORD_FOR_S = 10.0
_LOOK_EVERY_S = 1.0
_LOOKS_FOR_A_LOAD = 5  # asking the computer takes some ms
_MOST_HAPPENINGS = 2000

_KINDS = {
    PreviewKind.VIRTUAL: Plain("a light"),
    PreviewKind.DEVICE: Plain("a device"),
    PreviewKind.DRAFT: Plain("an effect that is being made"),
    PreviewKind.PART: Plain("a part of a light's effect"),
}


# What can make a light stand still for a moment.
_HAPPENINGS = {
    Event.EFFECT_SET: Plain("an effect was started"),
    Event.EFFECT_CLEARED: Plain("an effect was stopped"),
    Event.EFFECT_UPDATED: Plain("the settings of an effect were changed"),
    Event.VIRTUAL_CONFIG_UPDATE: Plain("the settings of a light were changed"),
    Event.DEVICE_GEOMETRY_CHANGED: Plain("the settings of a device were changed"),
    Event.BASE_CONFIG_UPDATE: Plain("the settings of LedFx were changed"),
    Event.SCENE_ACTIVATED: Plain("a scene was started"),
    Event.AUDIO_INPUT_DEVICE_CHANGED: Plain("another sound was chosen"),
    Event.NOW_PLAYING_TRACK_CHANGED: Plain("another song began"),
    Event.CLIENT_CONNECTED: Plain("a page or a program connected"),
    Event.CLIENT_DISCONNECTED: Plain("a page or a program left"),
}


async def record_for_a_while(ledfx: "LedFxCore") -> Recording:
    """Loop only. It takes RECORD_FOR_S."""
    recorder = Recorder(ledfx)
    try:
        await asyncio.sleep(RECORD_FOR_S)
    finally:
        recorder.stop()
    return await recorder.recording()


class Recorder:
    """Records from when it is made until it is stopped. Loop only."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        self.began_at = datetime.datetime.now().astimezone()
        self._began = time.perf_counter()
        self._ended: float | None = None
        self._lines = RecordedLines()
        self._draws = KeptDraws(self._began)
        self._sent: Counter[SentPreview] = Counter()
        self._clients: set[PreviewClient] = set(ledfx.preview_sampler.clients())
        # As they were when they were last seen: one can be deleted meanwhile.
        self._lights: dict[str, RecordedLight] = {}
        self._effects_took: dict[str, tuple[float, int]] = {}
        self._happened: deque[Happened] = deque(maxlen=_MOST_HAPPENINGS)
        self._first: Used | None = None
        self._last: Used | None = None
        self._stretches: list[Stretch] = []
        self._ended_threads: list[EndedThread] = []
        root = logging.getLogger()
        with ExitStack() as stops:  # if one of them fails, the others go again
            root.addHandler(self._lines)
            stops.callback(root.removeHandler, self._lines)
            stops.callback(
                ledfx.drawing.record(
                    self._draws.keep, on_thread_end=self._note_ended_thread
                )
            )
            stops.callback(ledfx.preview_sampler.record(self._count_preview))
            for event_type, what in _HAPPENINGS.items():
                note = self._noting(what)
                stops.callback(ledfx.events.add_listener(note, event_type))
            self._stops = stops.pop_all()
        try:
            self._look_at_lights()
        except BaseException:
            self._stops.close()
            raise
        self._looking = asyncio.create_task(self._look())
        self._last_question: asyncio.Task[None] | None = None

    @property
    def seconds(self) -> float:
        return (self._ended or time.perf_counter()) - self._began

    def stop(self) -> None:
        """Measure nothing more. A second time it does nothing."""
        if self._ended is not None:
            return
        try:
            self._look_at_lights()
        except Exception:  # it ends all the same
            _LOGGER.exception("A part of the recording is missing")
        self._ended = time.perf_counter()
        self._stops.close()
        self._looking.cancel()
        self._last_question = asyncio.create_task(self._ask_computer(each_thread=True))

    async def recording(self) -> Recording:
        """What there is until now, or until it was stopped."""
        if self._last_question is None:
            await self._ask_computer(each_thread=True)
        else:
            await asyncio.shield(self._last_question)
        assert self._first is not None and self._last is not None
        ledfx, ended = self._ledfx, self._began + self.seconds
        drawn, clients = self._draws.until(ended), self._clients
        obs_sources = sum(client.is_obs for client in clients)
        lines = self._lines.lines
        return Recording(
            began_at=self.began_at,
            began=self._began,
            seconds=ended - self._began,
            load=load_between(self._first, self._last, self._ended_threads),
            stretches=list(self._stretches),
            happened=list(self._happened),
            lights=[self._measured(one) for one in self._lights.values()],
            drawn=drawn,
            previews=_previews(self._sent),
            pages=len(clients) - obs_sources,
            obs_sources=obs_sources,
            listeners_of_v1=ledfx.events.count_listeners(Event.VISUALISATION_UPDATE),
            log=lines,
            lines_left_out=self._lines.left_out,
        )

    async def _look(self) -> None:
        looks = 0
        while True:
            try:
                if looks % _LOOKS_FOR_A_LOAD == 0:
                    await self._ask_computer(each_thread=looks == 0)
                self._look_at_lights()
            except Exception:
                _LOGGER.exception("A part of the recording is missing")
            looks += 1
            await asyncio.sleep(_LOOK_EVERY_S)

    def _look_at_lights(self) -> None:
        there = {one.id: one for one in self._ledfx.virtuals.values()}
        on = [one for one in there.values() if one.active]
        self._draws.are_on({one.id for one in on}, time.perf_counter())
        # One that was only on between two looks is among these.
        have_drawn = self._draws.have_drawn() - self._lights.keys()
        for virtual in there.values():
            if not virtual.active and virtual.id not in have_drawn:
                continue
            if virtual.id not in self._lights:
                keep = self._noting_effect(virtual.id)
                self._stops.callback(self._ledfx.frame_timer.watch(virtual.id, keep))
            self._lights[virtual.id] = _light(virtual)
        for light_id in self._lights.keys() - there.keys():
            gone = self._lights[light_id]
            self._lights[light_id] = replace(gone, is_there=False)

    async def _ask_computer(self, *, each_thread: bool) -> None:
        now = await asyncio.to_thread(used_until_now, each_thread=each_thread)
        before, self._last = self._last, now
        if before is None:
            self._first = now
            return
        clients = self._ledfx.preview_sampler.clients()
        self._clients.update(clients)
        self._stretches.append(
            Stretch(
                before.at - self._began,
                now.at - self._began,
                load_between(before, now),
                len(clients),
            )
        )

    def _note_ended_thread(self, ended: EndedThread) -> None:
        # Until the computer was asked, nobody knows what it had used before.
        if self._first is not None:
            self._ended_threads.append(ended)

    def note(self, what: Plain) -> None:
        """Something that can make a light stand still for a moment."""
        if self._ended is None:
            self._happened.append(Happened(time.perf_counter() - self._began, what))

    def _count_preview(self, preview: SentPreview) -> None:
        self._clients.update(preview.clients)
        self._sent[preview._replace(clients=())] += 1

    def _noting(self, what: Plain) -> Callable[[Event], None]:
        return lambda _event: self.note(what)

    def _noting_effect(self, light_id: str) -> Callable[[FrameTimes], None]:
        def note(times: FrameTimes) -> None:
            took, seconds = self._effects_took.get(light_id, (0.0, 0))
            self._effects_took[light_id] = took + times.draw_s_average, seconds + 1

        return note

    def _measured(self, light: RecordedLight) -> RecordedLight:
        took, seconds = self._effects_took.get(light.light_id, (0.0, 0))
        return replace(light, effect_s=took / seconds) if seconds else light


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
