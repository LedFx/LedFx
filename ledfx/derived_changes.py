"""Says when a value that LedFx works out from others has changed: whether a
scene is active, which presets the lights show, and which virtuals are on a
device.

They follow the virtuals, which can change many times a second while somebody
drags a slider. Most of those changes leave them as they are.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from functools import cache
from typing import TYPE_CHECKING

from ledfx.configuration.fields import VirtualIdStr
from ledfx.errors import Conflict
from ledfx.events import Event, Resource, ResourceChangedEvent
from ledfx.loop_thread import assert_loop_thread

if TYPE_CHECKING:
    import asyncio

    from ledfx.core import LedFxCore

# The least time from one look to the next, unless a client reads the values.
LOOK_EVERY_S = 0.25

# After these, something may be different.
_CAUSES = (
    Event.DEVICE_GEOMETRY_CHANGED,
    Event.EFFECT_CLEARED,
    Event.EFFECT_SET,
    Event.EFFECT_UPDATED,
    Event.RESOURCE_CHANGED,
    Event.VIRTUAL_CONFIG_UPDATE,
    Event.VIRTUAL_PAUSE,
    Event.VIRTUAL_REMOVED,
)
_CAUSING_RESOURCES = (
    Resource.COLOR,
    Resource.EFFECT_DEFINITION,
    Resource.GRADIENT,
    Resource.PRESET,
    Resource.SCENE,
    Resource.VIRTUAL,
)

# What is worked out for one resource, by its id.
_Values = Mapping[str, object]


class _DerivedChangedEvent(ResourceChangedEvent):
    """One that DerivedChanges fires, which is no cause to look again."""


class DerivedChanges:
    """Fires a ResourceChangedEvent when one of these values has changed, while
    someone watches. Loop only."""

    def __init__(self, ledfx: LedFxCore) -> None:
        self._ledfx = ledfx
        self._work_out: dict[Resource, Callable[[], _Values]] = {
            Resource.SCENE: self._scenes,
            Resource.PRESET: self._presets,
            Resource.DEVICE: self._devices,
        }
        self._watchers = dict.fromkeys(self._work_out, 0)
        # What the last look found, of what is watched.
        self._known: dict[Resource, _Values] = {}
        self._stop_listening: list[Callable[[], None]] = []
        self._timer: asyncio.TimerHandle | None = None
        self._looked_at = float("-inf")
        # The virtuals that changed since then.
        self._changed_virtuals: set[str] = set()

    def watch(self, resources: Collection[Resource]) -> Callable[[], None]:
        """Say when a value of these resources changes from what it is now,
        until the returned function is called. Others than scenes, presets and
        devices have none."""
        assert_loop_thread(self._ledfx.loop)
        watched = [r for r in self._work_out if r in resources]
        # All of them first: if one fails, nothing is watched.
        self._known |= {
            resource: self._work_out[resource]()
            for resource in watched
            if self._watchers[resource] == 0
        }
        for resource in watched:
            self._watchers[resource] += 1
        if self._known and not self._stop_listening:
            add_listener = self._ledfx.events.add_listener
            self._stop_listening = [
                add_listener(self._may_have_changed, cause) for cause in _CAUSES
            ]

        def stop() -> None:
            assert_loop_thread(self._ledfx.loop)
            while watched:
                self._unwatch(watched.pop())

        return stop

    def look_at(self, resource: Resource) -> None:
        """Compare the values of one resource with the last look now. For
        whoever is about to show them: a change back from what it shows is then
        a change too."""
        assert_loop_thread(self._ledfx.loop)
        if resource not in self._known:  # nobody watches it
            return
        before = self._known[resource]
        now = self._known[resource] = self._work_out[resource]()
        for id, value in now.items():
            # A new one was said by whoever made it.
            if id in before and before[id] != value:
                self._ledfx.events.fire_event(_DerivedChangedEvent(resource, id))

    def _look(self) -> None:
        self._timer = None
        self._looked_at = self._ledfx.loop.time()
        for resource in tuple(self._known):
            self.look_at(resource)
        self._changed_virtuals.clear()

    def _unwatch(self, resource: Resource) -> None:
        self._watchers[resource] -= 1
        if self._watchers[resource] == 0:
            del self._known[resource]
        if not self._known:
            for stop_listening in self._stop_listening:
                stop_listening()
            self._stop_listening = []
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None

    def _may_have_changed(self, event: Event) -> None:
        if isinstance(event, _DerivedChangedEvent):
            return
        if isinstance(event, ResourceChangedEvent):
            if event.resource not in _CAUSING_RESOURCES:
                return
            if event.resource is Resource.VIRTUAL and event.id is not None:
                self._changed_virtuals.add(event.id)
        elif virtual_id := getattr(event, "virtual_id", None):
            self._changed_virtuals.add(virtual_id)
        if self._timer is None:
            self._timer = self._ledfx.loop.call_at(
                self._looked_at + LOOK_EVERY_S, self._look
            )

    def _scenes(self) -> _Values:
        """Whether each is active."""
        active_ids = self._ledfx.scenes.active_ids(compare_first=self._changed_virtuals)
        return {id: id in active_ids for id in self._ledfx.scenes.ids()}

    def _presets(self) -> _Values:
        """Which presets of each effect type the lights show, and which light."""
        effects = self._ledfx.effects
        shown: dict[str, set[tuple[str, str]]] = {
            effect_type: set()
            for effect_type in (*effects.types(), *effects.saved_types())
        }
        presets_of = cache(self._ledfx.presets.presets_of)
        for virtual in self._ledfx.virtuals.values():
            try:
                effect_type, config = self._ledfx.virtuals.running_effect(
                    VirtualIdStr(virtual.id)
                )
            except Conflict:  # it runs none
                continue
            shown[effect_type].update(
                (virtual.id, preset.id)
                for preset in presets_of(effect_type)
                if self._ledfx.presets.is_shown_by(preset, config)
            )
        return shown

    def _devices(self) -> _Values:
        """The virtuals on each, and whether they are active."""
        virtuals_on: dict[str, dict[str, bool]] = {
            id: {} for id in self._ledfx.devices.ids()
        }
        for virtual in self._ledfx.virtuals.values():
            for device_id in {segment[0] for segment in virtual.segments}:
                if device_id in virtuals_on:
                    virtuals_on[device_id][virtual.id] = virtual.active
        return virtuals_on