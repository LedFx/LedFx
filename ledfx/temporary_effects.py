"""Temporary (fallback) effects: an effect that runs on a virtual for a
number of seconds, after which the effect it replaced comes back.

TemporaryEffects owns which temporary effect runs on which virtual, and
the timer that ends it. It is loop only, as docs/developer/threading_model.md
describes: its state is read and written on the event loop alone, so the
end (the timer, an effect's finished cycle, the API's early end, shutdown)
can never race a start, a pause change or a removal. Bringing the previous
effect back goes through the VirtualManager (restore_after_temporary).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.plugin import PluginConfig
from ledfx.effects import Effect, settings_without_virtual
from ledfx.events import EffectCycleCompleteEvent, Event
from ledfx.loop_thread import assert_loop_thread, call_on_loop, on_loop_thread

if TYPE_CHECKING:
    from ledfx.events import Events
    from ledfx.virtuals import Virtual, VirtualManager

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class PreviousEffect:
    """The effect a temporary effect replaced: what its end brings back."""

    type: str
    config: PluginConfig
    runs_unstored: bool


def effect_to_bring_back(virtual: Virtual) -> PreviousEffect | None:
    """The effect running on virtual, as a temporary effect started now
    would bring it back. None when nothing runs, including the blank a
    clear leaves while it fades out (a DummyEffect, which is no Effect)."""
    effect = virtual.active_effect
    if not isinstance(effect, Effect):
        return None
    return PreviousEffect(
        type=effect.type,
        config=effect.stored_config,
        runs_unstored=effect.runs_unstored,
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
    end_timer: asyncio.TimerHandle | None = None


class TemporaryEffects:
    """The temporary effects running on the virtuals. Loop only: each
    public method raises RuntimeError when called from another thread
    while the loop runs (assert_loop_thread), except where it says so."""

    def __init__(
        self, virtuals: VirtualManager, loop: asyncio.AbstractEventLoop, events: Events
    ) -> None:
        """virtuals brings back what a temporary effect replaced; loop runs
        the end timers; events delivers EffectCycleCompleteEvent."""
        self._virtuals = virtuals
        self._loop = loop
        self._running: dict[VirtualIdStr, TemporaryEffect] = {}
        events.add_listener(self._on_effect_cycle_complete, Event.EFFECT_CYCLE_COMPLETE)

    # ---- reads ---------------------------------------------------------

    def running_on(self, virtual: Virtual) -> TemporaryEffect | None:
        """The temporary effect running on virtual, if any. Loop only."""
        assert_loop_thread(self._loop)
        return self._running_on(virtual)

    def is_running(self, virtual: Virtual) -> bool:
        """Whether a temporary effect runs on virtual: effects then change
        with no transition. Loop only, except the call from another thread
        described at _called_from_another_thread, which reads the answer
        as it stands."""
        if not self._called_from_another_thread():
            assert_loop_thread(self._loop)
        return self._running_on(virtual) is not None

    # ---- changes -------------------------------------------------------

    def start(
        self,
        virtual: Virtual,
        effect: Effect,
        seconds: float,
        previous: PreviousEffect | None,
        resume_active: bool,
    ) -> None:
        """effect has just replaced what ran on virtual: run it as a
        temporary effect, ending after seconds. previous is the effect it
        replaced (see effect_to_bring_back) and resume_active whether the
        virtual ran or was paused before; its end brings both back. A
        renewal, while another temporary effect runs, keeps what the first
        one brings back.

        Loop only, except the call from another thread described at
        _called_from_another_thread, which is handed to the loop."""
        if self._called_from_another_thread():
            call_on_loop(
                self._loop,
                self.start,
                virtual,
                effect,
                seconds,
                previous,
                resume_active,
            )
            return
        assert_loop_thread(self._loop)
        if virtual.active_effect is not effect:
            return  # replaced again before a handed-over start ran
        running = self._running_on(virtual)
        if running is not None:
            previous = running.previous
            resume_active = running.resume_active
            self._forget(running)
        temporary = TemporaryEffect(
            virtual=virtual,
            effect=effect,
            previous=previous,
            resume_active=resume_active,
        )
        temporary.end_timer = self._loop.call_later(
            seconds, self._time_is_up, temporary
        )
        self._running[VirtualIdStr(virtual.id)] = temporary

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
        removed.

        Loop only, except the call from another thread described at
        _called_from_another_thread, which is handed to the loop."""
        if self._called_from_another_thread():
            call_on_loop(
                self._loop, self._drop_if_still_running, virtual, virtual.active_effect
            )
            return
        assert_loop_thread(self._loop)
        running = self._running_on(virtual)
        if running is not None:
            self._forget(running)

    def forget_virtual(self, virtual_id: VirtualIdStr) -> None:
        """virtual_id was deleted: the effects to bring back no longer name
        it in their settings, which take their defaults. Loop only."""
        assert_loop_thread(self._loop)
        for temporary in self._running.values():
            previous = temporary.previous
            if previous is None:
                continue
            changes = settings_without_virtual(
                type(previous.config), previous.config.as_dict(), virtual_id
            )
            if changes:
                temporary.previous = replace(
                    previous, config=previous.config.with_values(**changes)
                )

    def set_resume_active(self, virtual: Virtual, active: bool) -> None:
        """virtual was paused or resumed while its temporary effect runs:
        it ends in that state. Does nothing when none runs. Loop only."""
        assert_loop_thread(self._loop)
        running = self._running_on(virtual)
        if running is not None:
            running.resume_active = active

    def end(self, virtual: Virtual) -> None:
        """End virtual's temporary effect now, if one runs: the effect it
        replaced comes back (the API's early end). Loop only."""
        assert_loop_thread(self._loop)
        running = self._running_on(virtual)
        if running is not None:
            self._end(running)

    def end_all(self) -> None:
        """End every temporary effect now (shutdown). Loop only."""
        assert_loop_thread(self._loop)
        for temporary in list(self._running.values()):
            self._end(temporary)

    # ---- on the loop ---------------------------------------------------

    def _time_is_up(self, temporary: TemporaryEffect) -> None:
        """temporary's timer ran out. Ends it unless it no longer runs (it
        ended, or another temporary effect or virtual took its place)."""
        if self._running.get(VirtualIdStr(temporary.virtual.id)) is not temporary:
            return
        self._end(temporary)

    def _on_effect_cycle_complete(self, event: EffectCycleCompleteEvent) -> None:
        """An effect finished a cycle (texter2d: its text scrolled past). If
        it is the temporary effect running on that virtual, that ends now;
        a normal effect, or one that no longer runs, changes nothing. The
        effect is matched by its instance number, not its id: a newer
        effect can take the id of the one that sent a late event."""
        temporary = self._running.get(VirtualIdStr(event.virtual_id))
        if temporary is None:
            return
        if temporary.effect.instance_number != event.effect_instance:
            return
        self._end(temporary)

    def _drop_if_still_running(self, virtual: Virtual, effect: Effect | None) -> None:
        """A drop handed over from another thread: effect replaced the
        temporary one there. Drop only if it still runs, so a temporary
        effect started since is kept."""
        if virtual.active_effect is effect:
            self.drop(virtual)

    def _end(self, temporary: TemporaryEffect) -> None:
        self._forget(temporary)
        self._virtuals.restore_after_temporary(
            temporary.virtual, temporary.previous, temporary.resume_active
        )

    def _forget(self, temporary: TemporaryEffect) -> None:
        if temporary.end_timer is not None:
            temporary.end_timer.cancel()
        virtual_id = VirtualIdStr(temporary.virtual.id)
        if self._running.get(virtual_id) is temporary:
            del self._running[virtual_id]

    def _running_on(self, virtual: Virtual) -> TemporaryEffect | None:
        temporary = self._running.get(VirtualIdStr(virtual.id))
        if temporary is None or temporary.virtual is not virtual:
            return None
        return temporary

    def _called_from_another_thread(self) -> bool:
        """Whether the caller is off the running loop, which only one caller
        may be: until #2183, NowPlayingService starts effects from Sendspin's
        own thread and loop when Sendspin reports a new track, so the
        VirtualManager calls is_running, start and drop from there. They
        accept that call (start and drop by handing it to the loop); every
        other call off the loop raises. Remove this once #2183 moves the
        Sendspin provider onto the loop."""
        return self._loop.is_running() and not on_loop_thread(self._loop)
