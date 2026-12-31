"""Flashes that a client can hold: a color over what the lights show.

They live in memory only. Each ends by itself, unless its client renews it, so
none stays on when that client is gone. A light draws its flashes one over
another, in the order they started: the latest shows, and what is below it comes
back if it still runs.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import OneshotParams
from ledfx.effects.oneshots.oneshot import Flash, FlashTimes
from ledfx.errors import Conflict, NotFound
from ledfx.ids import IdKind, new_id
from ledfx.loop_thread import assert_loop_thread
from ledfx.messages import Message
from ledfx.virtuals import new_flash

if TYPE_CHECKING:
    from ledfx.core import LedFxCore


@dataclass(frozen=True)
class RunningFlash:
    """One flash, on all of its lights."""

    id: str
    params: OneshotParams
    times: FlashTimes
    # A light's own, as v1 can end the flashes of one light.
    on_lights: Mapping[VirtualId, Flash]

    def is_over(self) -> bool:
        return self.times.weight() is None or not self._shows_anywhere()

    def hold_from_now(self, hold_ms: float) -> bool:
        """False if it is over."""
        return self._shows_anywhere() and self.times.hold_from_now(hold_ms)

    def _shows_anywhere(self) -> bool:
        return any(flash.active for flash in self.on_lights.values())


class Flashes:
    """The flashes that run. Loop only."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        self._running: dict[str, RunningFlash] = {}

    def start(
        self, params: OneshotParams, virtual_ids: Sequence[VirtualId] | None
    ) -> RunningFlash:
        """Flash these lights (None: all). Those that are off, or run too many
        flashes already, are passed over: Conflict if that is all of them."""
        assert_loop_thread(self._ledfx.loop)
        virtuals = self._ledfx.virtuals
        virtuals.ensure_known(virtual_ids)
        self._forget_ended()
        chosen = [
            virtual
            for virtual in virtuals.values()
            if virtual_ids is None or virtual.id in virtual_ids
        ]
        on_lights: dict[VirtualId, Flash] = {}
        first = new_flash(params)
        for virtual in chosen:
            flash = first.for_another_light()
            if virtual.add_oneshot(flash):
                on_lights[virtual.id] = flash
        if not on_lights:
            if any(virtual.active for virtual in chosen):
                raise Conflict(
                    Message(
                        "no_light_free_for_flash",
                        "None of the chosen lights has room for another flash.",
                    )
                )
            raise Conflict(
                Message(
                    "no_light_on_to_flash",
                    "None of the chosen lights is on, so nothing can flash.",
                )
            )
        started = RunningFlash(
            new_id(IdKind.FLASH, self._running), params, first.times, on_lights
        )
        self._running[started.id] = started
        virtuals.ask_for_light()
        return started

    def hold(self, flash_id: str, hold_ms: float) -> RunningFlash:
        """Let a flash go on for hold_ms from now, and then fade out."""
        assert_loop_thread(self._ledfx.loop)
        flash = self._running.get(flash_id)
        if flash is None or not flash.hold_from_now(hold_ms):
            raise NotFound("Flash", flash_id)
        if hold_ms > 0:
            self._ledfx.virtuals.ask_for_light()
        return flash

    def end(self, flash_id: str) -> None:
        """End a flash at once, if it still runs."""
        assert_loop_thread(self._ledfx.loop)
        flash = self._running.pop(flash_id, None)
        if flash is not None:
            flash.times.end()

    def end_all(self) -> None:
        """End every flash at once, also those that v1 started."""
        assert_loop_thread(self._ledfx.loop)
        self._running.clear()
        self._ledfx.virtuals.clear_oneshots(None)

    def _forget_ended(self) -> None:
        self._running = {
            flash_id: flash
            for flash_id, flash in self._running.items()
            if not flash.is_over()
        }
