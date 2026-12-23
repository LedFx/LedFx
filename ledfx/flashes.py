"""Flashes that a client can hold: a colour over what the lights show.

They live in memory only. Each ends by itself, unless its client renews it, so
none stays on when that client is gone. A light draws its flashes one over
another, in the order they started: the latest shows, and what is below it comes
back if it still runs.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import OneshotParams
from ledfx.effects.oneshots.oneshot import Flash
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
    # A light's own, as v1 can end the flashes of one light.
    on_lights: Mapping[VirtualIdStr, Flash]

    @property
    def ends_in(self) -> float:
        """In how many seconds it has gone from every light."""
        return max(flash.ends_in for flash in self.on_lights.values())

    def is_over(self) -> bool:
        for flash in self.on_lights.values():
            flash.update()  # a light that is off or paused doesn't
        return not any(flash.active for flash in self.on_lights.values())

    def hold_from_now(self, hold_ms: float) -> bool:
        """False if it is over."""
        held = [flash.hold_from_now(hold_ms) for flash in self.on_lights.values()]
        return any(held)

    def end(self) -> None:
        for flash in self.on_lights.values():
            flash.end()


class Flashes:
    """The flashes that run. Loop only."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        self._running: dict[str, RunningFlash] = {}

    def start(
        self, params: OneshotParams, virtual_ids: Sequence[VirtualIdStr] | None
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
        on_lights: dict[VirtualIdStr, Flash] = {}
        for virtual in chosen:
            flash = new_flash(params)
            if virtual.add_oneshot(flash):
                on_lights[virtual.id] = flash
        if not on_lights:
            if any(virtual.active for virtual in chosen):
                raise Conflict(
                    Message(
                        "no_light_free_for_flash", "No light has room for another flash"
                    )
                )
            raise Conflict(
                Message("no_light_on_to_flash", "No light is on that could flash")
            )
        started = RunningFlash(new_id(IdKind.FLASH, self._running), params, on_lights)
        self._running[started.id] = started
        virtuals.ask_for_light()
        return started

    def hold(self, flash_id: str, hold_ms: float) -> RunningFlash:
        """Let a flash go on for hold_ms from now, and then fade out."""
        assert_loop_thread(self._ledfx.loop)
        flash = self._running.get(flash_id)
        if flash is None or not flash.hold_from_now(hold_ms):
            raise NotFound("Flash", flash_id)
        self._ledfx.virtuals.ask_for_light()
        return flash

    def end(self, flash_id: str) -> None:
        """End a flash at once, if it still runs."""
        assert_loop_thread(self._ledfx.loop)
        flash = self._running.pop(flash_id, None)
        if flash is not None:
            flash.end()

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
