"""Says when a value that LedFx works out from others has changed: whether a
scene is active, which presets the lights show, which virtuals are on a device,
which lights don't show the pad that is on, what LedFx knows of its bridges and
servers, which WLEDs that get LedFx's sound it also lights, and which virtuals are
only there for a Blender.

They follow the virtuals, which can change many times a second while somebody
drags a slider. Most of those changes leave them as they are.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from typing import TYPE_CHECKING

from ledfx.beat import frames_drawn
from ledfx.configuration.presets import look_of_running
from ledfx.events import Event, Resource, ResourceChangedEvent
from ledfx.integrations.wled_audio_sync import WledAudioSync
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
    Resource.DEVICE,
    Resource.EFFECT,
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
            Resource.HUB: self._hubs,
            Resource.INTEGRATION: self._integrations,
            Resource.PAD_SET: self._pad_sets,
            Resource.VIRTUAL: self._virtuals,
        }
        self._watchers = dict.fromkeys(self._work_out, 0)
        # What the last look found, of what is watched.
        self._known: dict[Resource, _Values] = {}
        self._stop_listening: list[Callable[[], None]] = []
        self._timer: asyncio.TimerHandle | None = None
        self._looked_at = float("-inf")

    def watch(self, resources: Collection[Resource]) -> Callable[[], None]:
        """Say when a value of these resources changes from what it is now,
        until the returned function is called. Others than scenes, presets,
        devices, hubs, integrations, sets of pads and virtuals have none."""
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
            # A new one was said by whoever made it. Not so a hub: v1 makes one
            # with a device, and says nothing of it.
            is_known = id in before or resource is Resource.HUB
            if is_known and before.get(id) != value:
                self._ledfx.events.fire_event(_DerivedChangedEvent(resource, id))
        if resource is Resource.HUB:
            for id in before.keys() - now.keys():
                self._ledfx.events.fire_event(
                    _DerivedChangedEvent(resource, id, "removed")
                )

    def _look(self) -> None:
        self._timer = None
        self._looked_at = self._ledfx.loop.time()
        for resource in tuple(self._known):
            self.look_at(resource)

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

    def look_soon(self) -> None:
        """Something may be different, and no event says so. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        if self._known and self._timer is None:
            self._timer = self._ledfx.loop.call_at(
                self._looked_at + LOOK_EVERY_S, self._look
            )

    def _may_have_changed(self, event: Event) -> None:
        if isinstance(event, _DerivedChangedEvent):
            return
        if (
            isinstance(event, ResourceChangedEvent)
            and event.resource not in _CAUSING_RESOURCES
        ):
            return
        self.look_soon()

    def _scenes(self) -> _Values:
        """Whether each is active."""
        active_ids = self._ledfx.scenes.active_ids()
        return {id: id in active_ids for id in self._ledfx.scenes.ids()}

    def _presets(self) -> _Values:
        """Which presets of each effect type the lights show, and which light or which
        part of its effect."""
        effects = self._ledfx.effects
        shown: dict[str, set[tuple[str, str | None, str]]] = {
            effect_type: set()
            for effect_type in (*effects.types(), *effects.saved_types())
        }
        for virtual in self._ledfx.virtuals.values():
            effect = virtual.running_effect
            if effect is None:
                continue
            for part, each in effect.with_parts():
                if each.type not in shown:  # only a part, which has no presets
                    continue
                presets = self._ledfx.presets.drawn(each.type)
                shown[each.type].update(
                    (virtual.id, part, preset.id)
                    for preset in presets.shown_by(look_of_running(each))
                )
        return shown

    def _devices(self) -> _Values:
        """The virtuals on each and whether they are active, its hub, whether that is in
        trouble, and how many frames it gets, which the light itself may limit."""
        hubs = self._ledfx.hubs
        virtuals_on: dict[str, dict[str, bool]] = {
            id: {} for id in self._ledfx.devices.ids()
        }
        for virtual in self._ledfx.virtuals.values():
            for device_id in {segment[0] for segment in virtual.segments}:
                if device_id in virtuals_on:
                    virtuals_on[device_id][virtual.id] = virtual.active
        return {
            device.id: (
                virtuals_on[device.id],
                hub_id := hubs.id_for_device(device.id),
                None if hub_id is None else hubs.trouble_for_devices(hub_id),
                frames_drawn(device.max_refresh_rate),
            )
            for device in self._ledfx.devices.values()
        }

    def _integrations(self) -> _Values:
        """Which light is on on each WLED that it sends the sound to."""
        return {
            integration.id: integration.lights_on()
            for integration in self._ledfx.integrations.values()
            if isinstance(integration, WledAudioSync)
        }

    def _hubs(self) -> _Values:
        """All that v2 shows of each."""
        hubs = self._ledfx.hubs
        return {
            hub.id: (
                hub.name,
                hub.address,
                hub.port,
                hubs.is_online(hub.id),
                hubs.trouble_of(hub.id),
                hubs.device_ids_behind(hub.id),
            )
            for hub in self._ledfx.config.hubs
        }

    def _pad_sets(self) -> _Values:
        """The lights that don't show the pad that is on, and why."""
        venues = self._ledfx.venues
        return {id: venues.pad_not_shown_on(id) for id in venues.list_venues()}

    def _virtuals(self) -> _Values:
        """Whether each is a helper of a Blender."""
        helpers = self._ledfx.virtuals.blender_helpers()
        return {id: id in helpers for id in self._ledfx.virtuals.ids()}
