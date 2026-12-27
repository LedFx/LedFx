"""v2 virtuals: list, create, read, change and delete."""

from typing import TYPE_CHECKING

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import VirtualIdParam
from ledfx.api.v2.models.removal import Removal
from ledfx.api.v2.models.virtuals import (
    Virtual,
    VirtualCreate,
    VirtualDuplicate,
    VirtualSegment,
    VirtualUpdate,
    VirtualUpdated,
    VirtualUpdateView,
)
from ledfx.configuration.models import Segment, VirtualConfig
from ledfx.errors import ensure_writable
from ledfx.events import Resource
from ledfx.integrations.dmx_input import compute_dmx_mapped
from ledfx.virtuals import VirtualChanges

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.virtuals import Virtual as VirtualObject

router = Router(tag="virtuals")


def _shown(ledfx: "LedFxCore", virtual: "VirtualObject") -> Virtual:
    ledfx.derived_changes.look_at(Resource.VIRTUAL)  # it shows blender_helper
    return _with_helpers_known(ledfx, virtual, ledfx.virtuals.blender_helpers())


def _with_helpers_known(
    ledfx: "LedFxCore", virtual: "VirtualObject", blender_helpers: set[str]
) -> Virtual:
    mapped_virtuals, _ = compute_dmx_mapped(ledfx)
    preset = ledfx.presets.matching_running_effect(virtual.id)
    return Virtual.of(
        virtual,
        ledfx.effects,
        blender_helper=virtual.id in blender_helpers,
        matching_preset_id=preset.id if preset else None,
        matching_part_preset_ids={
            name: preset.id if preset else None
            for name, preset in ledfx.presets.matching_parts(virtual.id).items()
        },
        dmx_mapped=virtual.id in mapped_virtuals,
        draft=ledfx.drafts.on_light(virtual.id),
    )


def _to_store(segments: list[VirtualSegment]) -> list[Segment]:
    """A request's segments as the manager takes them."""
    return [Segment(s.device_id, s.start, s.end, s.invert) for s in segments]


@router.get("/virtuals")
async def list_virtuals(ledfx: LedFxDep) -> list[Virtual]:
    """List the virtuals."""
    ledfx.derived_changes.look_at(Resource.VIRTUAL)  # they show blender_helper
    blender_helpers = ledfx.virtuals.blender_helpers()
    return [
        _with_helpers_known(ledfx, virtual, blender_helpers)
        for virtual in ledfx.virtuals.values()
    ]


@router.post("/virtuals", status=201)
async def create_virtual(body: VirtualCreate, ledfx: LedFxDep) -> Virtual:
    """Create a virtual.

    LedFx makes its id, which says nothing about the name and never changes. A
    name another virtual has, ignoring case and surrounding spaces, is a 409.

    Without segments it has no pixels until a PATCH gives it some. Segments
    are checked as a PATCH checks them. All or nothing: a 4xx means that no
    virtual was made. The new virtual is inactive until an effect starts.
    """
    config = VirtualConfig.model_validate(body.config.model_dump())
    return _shown(ledfx, ledfx.virtuals.add(config, _to_store(body.segments)))


@router.get("/virtuals/{virtual_id}")
async def get_virtual(virtual_id: VirtualIdParam, ledfx: LedFxDep) -> Virtual:
    """Get a virtual."""
    return _shown(ledfx, ledfx.virtuals.get_or_raise(virtual_id))


@router.patch("/virtuals/{virtual_id}")
async def update_virtual(
    virtual_id: VirtualIdParam, body: Partial[VirtualUpdate], ledfx: LedFxDep
) -> VirtualUpdated:
    """Change a virtual's settings, segments or active state, or pause DMX for it.

    Only the fields sent change; a config object merges into the current one,
    and segments replace the list. All or nothing: a 4xx means nothing
    changed. Values are never adjusted: a segment must name a known device
    and pixels inside it (start not after end), frequency_min must be below
    frequency_max, and rotate needs more than one row; anything else is 422.
    Those bounds apply to what the change sets: a stored setting it leaves
    alone is kept even if it lies outside them. A new name another virtual
    has, ignoring case and surrounding spaces, is a 409.

    dmx_paused keeps the DMX input off the virtual, which goes on with its
    effect.

    switched_off has the lights that make room: for one that goes on, or for the
    new segments of one that is on.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    virtual = ledfx.virtuals.get_or_raise(virtual_id)
    update = body.apply(VirtualUpdateView.of(virtual), view=VirtualUpdateView)
    changed = {path[0] for path in body.changed}
    # Over the stored settings, which have some that v2 doesn't show.
    config = {**virtual.config.model_dump(), **update.config.model_dump()}
    changes = VirtualChanges(
        segments=_to_store(update.segments) if "segments" in changed else None,
        config=VirtualConfig.model_validate(config) if "config" in changed else None,
        active=update.active if "active" in changed else None,
        dmx_paused=update.dmx_paused if "dmx_paused" in changed else None,
    )
    with ledfx.virtuals.noting_switched_off() as switched_off:
        virtual = ledfx.virtuals.patch(virtual_id, changes)
    return VirtualUpdated.after(_shown(ledfx, virtual), switched_off)


@router.post("/virtuals/{virtual_id}/duplicate", status=201)
async def duplicate_virtual(
    virtual_id: VirtualIdParam, body: VirtualDuplicate, ledfx: LedFxDep
) -> Virtual:
    """Make a copy of a virtual under a new name.

    The copy has the settings, the segments and the stored effect of the
    original, and what it remembers for other effects. It is off, so the lights
    don't change until it is switched on. A temporary effect is not copied, but
    the one it replaced. The copy is a virtual of its own, also when the
    original is a device's; it is in no scene and no set of pads, and a DMX pause is
    not copied.

    A name another virtual or a device has, ignoring case and surrounding
    spaces, is a 409.
    """
    return _shown(ledfx, ledfx.virtuals.duplicate(virtual_id, body.name))


@router.delete("/virtuals/{virtual_id}", status=204)
async def delete_virtual(virtual_id: VirtualIdParam, ledfx: LedFxDep) -> None:
    """Delete a virtual.

    A device's own virtual takes its device with it. Scenes and pads forget it;
    see GET /virtuals/{virtual_id}/removal.
    """
    ledfx.virtuals.remove(virtual_id)


@router.get("/virtuals/{virtual_id}/removal")
async def get_virtual_removal(virtual_id: VirtualIdParam, ledfx: LedFxDep) -> Removal:
    """Get what deleting the virtual would take with it, and what it would change.

    It changes nothing, and is worked out as the delete itself does. A device's
    own virtual takes its device with it, so it answers as the device does.
    """
    removal = ledfx.virtuals.plan_removal(virtual_id)
    return Removal.of(removal, ledfx.virtuals.references_to(removal))
