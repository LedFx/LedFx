"""Temporary (fallback) effects: an effect that runs on a virtual for a
number of seconds, after which the effect it replaced comes back.

TemporaryEffects owns which temporary effect runs on which virtual, and
the timer that ends it. It is loop only, as docs/developer/threading_model.md
describes: its state is read and written on the event loop alone, so the
end (the timer, an effect's finished cycle, the API's early end)
can never race a start, a pause change or a removal. Bringing the previous
effect back goes through the VirtualManager (restore_after_temporary).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import EffectEntry, EffectPart, copied_parts, effects_in
from ledfx.configuration.plugin import PluginConfig
from ledfx.effects import Effect, EffectRegistry
from ledfx.events import EffectCycleCompleteEvent, Event
from ledfx.loop_thread import assert_loop_thread

if TYPE_CHECKING:
    from ledfx.effect_builder.saved_type import EffectChange
    from ledfx.events import Events
    from ledfx.virtuals import OffBecause, Virtual, VirtualManager

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class PreviousEffect:
    """The effect a temporary effect replaced: what its end brings back."""

    type: str
    config: PluginConfig
    runs_unstored: bool
    parts: Mapping[str, EffectPart] = field(default_factory=dict[str, EffectPart])

    def to_store(self) -> EffectEntry:
        return EffectEntry(
            type=self.type,
            config=self.config.as_dict(),
            parts=copied_parts(self.parts),
        )


def effect_to_bring_back(virtual: Virtual) -> PreviousEffect | None:
    """The effect running on virtual, as a temporary effect started now
    would bring it back. None when nothing runs, including the blank a
    clear leaves while it fades out."""
    effect = virtual.running_effect
    if effect is None:
        return None
    return PreviousEffect(
        type=effect.type,
        config=effect.stored_config,
        runs_unstored=effect.runs_unstored,
        parts=effect.to_store().parts,
    )


@dataclass
class TemporaryEffect:
    """A temporary effect running on a virtual, and what its end brings
    back. Only TemporaryEffects, on the event loop, creates or changes it."""

    virtual: Virtual
    effect: Effect
    previous: PreviousEffect | None
    # Whether the virtual runs or is paused once it ends: its state when
    # the first temporary effect started, or a pause change since.
    resume_active: bool
    # For which other virtual it was off before, if it was.
    off_because: OffBecause | None = None
    # Whether what it replaced comes back with the virtual's transition.
    transition: bool = False
    end_timer: asyncio.TimerHandle | None = None


class TemporaryEffects:
    """The temporary effects running on the virtuals, and the virtuals that
    are paused meanwhile, also for a draft (Virtual.show_draft). Loop only: each
    public method starts with assert_loop_thread."""

    def __init__(
        self,
        virtuals: VirtualManager,
        effects: EffectRegistry,
        loop: asyncio.AbstractEventLoop,
        events: Events,
    ) -> None:
        """virtuals brings back what a temporary effect replaced, effects knows the
        settings of each type; loop runs the end timers; events delivers
        EffectCycleCompleteEvent."""
        self._virtuals = virtuals
        self._effects = effects
        self._loop = loop
        self._events = events
        self._running: dict[VirtualId, TemporaryEffect] = {}
        # By the virtual that has their pixels for a while, those it paused to
        # get them: they run again when its temporary effect or its draft ends.
        self._displaced: dict[VirtualId, dict[VirtualId, Virtual]] = {}
        events.add_listener(self._on_effect_cycle_complete, Event.EFFECT_CYCLE_COMPLETE)

    # ---- reads ---------------------------------------------------------

    def running_on(self, virtual: Virtual) -> TemporaryEffect | None:
        """The temporary effect running on virtual, if any. Loop only."""
        assert_loop_thread(self._loop)
        return self._running_on(virtual)

    def is_running(self, virtual: Virtual) -> bool:
        """Whether a temporary effect runs on virtual: effects then change
        with no transition. Loop only."""
        assert_loop_thread(self._loop)
        return self._running_on(virtual) is not None

    def is_displaced(self, virtual: Virtual) -> bool:
        """Whether virtual is paused only because a temporary effect or a draft
        took its pixels. Loop only."""
        assert_loop_thread(self._loop)
        return any(virtual.id in displaced for displaced in self._displaced.values())

    def will_run(self, virtual: Virtual) -> bool:
        """Whether virtual runs once the temporary effects and the drafts are
        over. Loop only."""
        assert_loop_thread(self._loop)
        running = self._running_on(virtual)
        if running is not None:
            wanted = running.resume_active
        else:
            wanted = virtual.active or self.is_displaced(virtual)
        return wanted and self._only_temporary(
            self._virtuals.running_in_the_way_of(virtual)
        )

    def lasting_in_the_way_of(self, virtual: Virtual) -> Virtual | None:
        """One that has virtual's pixels for good, if any does. Loop only."""
        assert_loop_thread(self._loop)
        in_the_way = self._virtuals.running_in_the_way_of(virtual)
        return next(
            (other for other in in_the_way if not self._only_temporary([other])), None
        )

    # ---- changes -------------------------------------------------------

    def start(
        self,
        virtual: Virtual,
        effect: Effect,
        seconds: float,
        previous: PreviousEffect | None,
        resume_active: bool,
        displaced: Iterable[Virtual],
        off_because: OffBecause | None = None,
        transition: bool = False,
    ) -> None:
        """effect has just replaced what ran on virtual: run it as a
        temporary effect, ending after seconds. previous is the effect it
        replaced (see effect_to_bring_back), resume_active whether the
        virtual ran before, or was only displaced (is_displaced), off_because
        for which other one it was off, and displaced the virtuals paused to
        get their pixels; its end brings all of it back. A renewal, while
        another temporary effect runs, keeps what the first one brings back.
        transition is whether that comes back with the virtual's transition.

        Loop only."""
        assert_loop_thread(self._loop)
        running = self._running_on(virtual)
        if running is not None:
            previous = running.previous
            resume_active = running.resume_active
            off_because = running.off_because
            self._forget(running)
        temporary = TemporaryEffect(
            virtual=virtual,
            effect=effect,
            previous=previous,
            resume_active=resume_active,
            off_because=off_because,
            transition=transition,
        )
        temporary.end_timer = self._loop.call_later(
            seconds, self._time_is_up, temporary
        )
        self._running[virtual.id] = temporary
        self.add_displaced(virtual, displaced)

    def add_displaced(self, virtual: Virtual, displaced: Iterable[Virtual]) -> None:
        """displaced were paused because virtual took their pixels. Does
        nothing when virtual has them for good: it runs no temporary effect and
        shows no draft. Loop only."""
        assert_loop_thread(self._loop)
        if self._running_on(virtual) is None and virtual.draft is None:
            return
        of_virtual = self._displaced.setdefault(virtual.id, {})
        for other in displaced:
            of_virtual[other.id] = other

    def no_longer_displaced(self, virtual: Virtual) -> None:
        """virtual runs, was paused by the user or is gone: no end of a
        temporary effect or a draft runs it again. Loop only."""
        assert_loop_thread(self._loop)
        for displaced in self._displaced.values():
            displaced.pop(virtual.id, None)

    def put_back_displaced_by(self, virtual: Virtual) -> None:
        """virtual's temporary effect or draft has ended: run what it displaced
        again. Loop only."""
        assert_loop_thread(self._loop)
        for displaced in self._displaced.pop(virtual.id, {}).values():
            self._put_back(displaced)

    def restarted(self, virtual: Virtual, effect: Effect) -> None:
        """effect has just replaced virtual's temporary effect: the same one
        with other settings. It ends when the first would have, and brings
        back the same. Does nothing when none runs. Loop only."""
        assert_loop_thread(self._loop)
        running = self._running_on(virtual)
        if running is not None:
            running.effect = effect

    def drop(self, virtual: Virtual) -> None:
        """Forget virtual's temporary effect, bringing nothing back: a
        normal effect replaced it, it was cleared, or the virtual is being
        removed. Loop only."""
        assert_loop_thread(self._loop)
        running = self._running_on(virtual)
        if running is not None:
            self._forget(running)
            if virtual.draft is None:
                self._displaced.pop(virtual.id, None)

    def brings_back(self, virtual: Virtual) -> PreviousEffect | None:
        """What the end of virtual's temporary effect brings back. None when
        none runs, or it replaced nothing. Loop only."""
        assert_loop_thread(self._loop)
        running = self._running_on(virtual)
        return None if running is None else running.previous

    def forget_virtual(self, virtual_id: VirtualId) -> None:
        """virtual_id was deleted: the effects to bring back no longer name
        it in their settings, which take their defaults. Loop only."""
        assert_loop_thread(self._loop)

        def without_it(
            effect_type: str, settings: Mapping[str, object]
        ) -> dict[str, object]:
            changes = self._effects.stored_settings_without_virtual(
                effect_type, settings, virtual_id
            )
            return {**settings, **changes}

        self._change_previous(without_it)

    def follow_change(self, type_id: str, change: EffectChange) -> None:
        """A saved effect changed: where it is to come back, it does so as it is
        now. Loop only."""
        assert_loop_thread(self._loop)

        def settled(
            effect_type: str, settings: Mapping[str, object]
        ) -> dict[str, object]:
            return change.settled(settings) if effect_type == type_id else {**settings}

        self._change_previous(settled)

    def _change_previous(
        self, changed_settings: Callable[[str, Mapping[str, object]], dict[str, object]]
    ) -> None:
        """Change what is to come back: changed_settings makes the new settings of an
        effect of a type from those it has, and does so for each part too."""
        for temporary in self._running.values():
            previous = temporary.previous
            if previous is None:
                continue
            changed = previous.to_store()
            for effect_type, effect in effects_in(changed.type, changed):
                effect.config = changed_settings(effect_type, effect.config)
            if changed != previous.to_store():
                temporary.previous = replace(
                    previous,
                    config=self._effects.validate_config(changed.type, changed.config),
                    parts=changed.parts,
                )

    def set_resume_active(
        self, virtual: Virtual, active: bool, off_because: OffBecause | None = None
    ) -> None:
        """virtual was paused or resumed while its temporary effect runs:
        it ends in that state. off_because is for an undo: for which other
        virtual it was off. Does nothing when none runs. Loop only."""
        assert_loop_thread(self._loop)
        running = self._running_on(virtual)
        if running is not None:
            running.resume_active = active
            running.off_because = off_because

    def end(self, virtual: Virtual) -> None:
        """End virtual's temporary effect now, if one runs: the effect it
        replaced comes back (the API's early end). Loop only."""
        assert_loop_thread(self._loop)
        running = self._running_on(virtual)
        if running is not None:
            self._end(running)

    def forget_all(self) -> None:
        """Bring nothing back any more: LedFx stops, and blanks every virtual next.
        Nothing is lost: what a temporary effect replaced or displaced is still
        stored as it was. Loop only."""
        assert_loop_thread(self._loop)
        self._displaced.clear()
        for temporary in list(self._running.values()):
            self._forget(temporary)

    # ---- on the loop ---------------------------------------------------

    def _time_is_up(self, temporary: TemporaryEffect) -> None:
        """temporary's timer ran out. Ends it unless it no longer runs (it
        ended, or another temporary effect or virtual took its place)."""
        if self._running.get(temporary.virtual.id) is not temporary:
            return
        with self._events.automated():  # nobody did it: a silence goes on
            self._end(temporary)

    def _on_effect_cycle_complete(self, event: EffectCycleCompleteEvent) -> None:
        """An effect finished a cycle (texter2d: its text scrolled past). If
        it is the temporary effect running on that virtual, that ends now;
        a normal effect, or one that no longer runs, changes nothing. The
        effect is matched by its instance number, not its id: a newer
        effect can take the id of the one that sent a late event."""
        temporary = self._running.get(event.virtual_id)
        if temporary is None:
            return
        if temporary.effect.instance_number != event.effect_instance:
            return
        with self._events.automated():
            if temporary.transition:
                # Its next cycle has begun, and would show while it leaves.
                temporary.virtual.go_black()
            self._end(temporary)

    def _end(self, temporary: TemporaryEffect) -> None:
        self._forget(temporary)
        if not temporary.resume_active:
            self.no_longer_displaced(temporary.virtual)
        with self._virtuals.turning_devices_off_afterwards():
            self._virtuals.restore_after_temporary(
                temporary.virtual,
                temporary.previous,
                temporary.resume_active,
                temporary.off_because,
                transition=temporary.transition,
            )
            self.put_back_displaced_by(temporary.virtual)

    def _put_back(self, displaced: Virtual) -> None:
        """Run displaced again if its pixels are free. If only temporary
        effects and drafts are in its way, one of them puts it back at its end;
        a lasting effect has them for good."""
        in_the_way = self._virtuals.running_in_the_way_of(displaced)
        if not in_the_way:
            self._virtuals.run_again(displaced)
            return
        has_its_pixels = self.lasting_in_the_way_of(displaced)
        if has_its_pixels is None:
            has_its_pixels = in_the_way[0]
            self.add_displaced(has_its_pixels, [displaced])
        self._virtuals.stays_off(displaced, has_its_pixels)

    def _only_temporary(self, virtuals: Iterable[Virtual]) -> bool:
        """Whether each of them, all running, does so for a temporary effect or
        only for its draft."""
        return all(
            self._running_on(virtual) is not None or not virtual.active
            for virtual in virtuals
        )

    def _forget(self, temporary: TemporaryEffect) -> None:
        if temporary.end_timer is not None:
            temporary.end_timer.cancel()
        virtual_id = temporary.virtual.id
        if self._running.get(virtual_id) is temporary:
            del self._running[virtual_id]

    def _running_on(self, virtual: Virtual) -> TemporaryEffect | None:
        temporary = self._running.get(virtual.id)
        if temporary is None or temporary.virtual is not virtual:
            return None
        return temporary
