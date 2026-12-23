"""v2 pad sets: sets of colour pads, each with the virtuals that it recolours.

v1, the config and the VenueManager call a set of pads a venue."""

from typing import TYPE_CHECKING

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import PadSetIdParam
from ledfx.api.v2.models.pad_sets import (
    ActivePadPut,
    PadChange,
    PadSet,
    PadSetCreate,
    PadSetUpdate,
    PadSetUpdateView,
)
from ledfx.configuration.models import VenuePad
from ledfx.errors import Invalid, NotFound, ensure_writable
from ledfx.events import Resource
from ledfx.integrations.dmx_input import compute_dmx_mapped
from ledfx.messages import Message
from ledfx.venues import GridSize

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

router = Router(tag="pad-sets")


def _shown(ledfx: "LedFxCore", pad_set_id: str) -> PadSet:
    stored = ledfx.venues.get_or_raise(pad_set_id)
    _, mapped_venues = compute_dmx_mapped(ledfx)
    return PadSet.of(
        pad_set_id,
        stored,
        active_pad_index=ledfx.venues.active_pad(pad_set_id),
        pad_not_shown_on=ledfx.venues.pad_not_shown_on(pad_set_id),
        dmx_mapped=pad_set_id in mapped_venues,
    )


def _by_index(changes: list[PadChange]) -> dict[int, VenuePad]:
    """The pads that change, by their index. Raises Invalid for a pad that is in the
    list again."""
    pads: dict[int, VenuePad] = {}
    for place, change in enumerate(changes):
        if change.pad_index in pads:
            raise Invalid(
                Message("pad_changed_twice", "Each pad can be in this list only once"),
                loc=("body", "changed_pads", place, "pad_index"),
            )
        pads[change.pad_index] = change.stored()
    return pads


@router.get("/pad-sets")
async def list_pad_sets(ledfx: LedFxDep) -> list[PadSet]:
    """List the sets of colour pads."""
    ledfx.derived_changes.look_at(Resource.PAD_SET)  # they show pad_not_shown_on
    return [_shown(ledfx, pad_set_id) for pad_set_id in ledfx.venues.list_venues()]


@router.post("/pad-sets", status=201, errors=[NotFound])
async def create_pad_set(body: PadSetCreate, ledfx: LedFxDep) -> PadSet:
    """Create a set of colour pads.

    It has the virtuals sent, or none, and the hues of a rainbow on its pads.
    A name another set has, ignoring case and surrounding spaces, is a 409.
    A virtual in another set is a 409 that names that set; with move, it
    leaves that set. All or nothing: a 4xx means no set was made and no
    virtual moved.
    """
    ensure_writable(ledfx)  # safe mode answers before a name in use
    ledfx.venues.ensure_free_name(body.name)
    pad_set_id, _ = ledfx.venues.create(
        body.name,
        rows=body.rows,
        cols=body.columns,
        virtual_ids=body.virtual_ids,
        move=body.move,
    )
    return _shown(ledfx, pad_set_id)


@router.get("/pad-sets/{pad_set_id}")
async def get_pad_set(pad_set_id: PadSetIdParam, ledfx: LedFxDep) -> PadSet:
    """Get a set of colour pads."""
    ledfx.derived_changes.look_at(Resource.PAD_SET)  # it shows pad_not_shown_on
    return _shown(ledfx, pad_set_id)


@router.patch("/pad-sets/{pad_set_id}")
async def update_pad_set(
    pad_set_id: PadSetIdParam, body: Partial[PadSetUpdate], ledfx: LedFxDep
) -> PadSet:
    """Change the name, virtuals or pads of a set, or pause DMX for it.

    Only the fields sent change; virtual_ids and grid.pads replace their list. All
    or nothing: a 4xx means nothing changed. A name another set has, ignoring
    case and surrounding spaces, is a 409. A virtual in another set is a
    409 that names that set; with move, it leaves that set in the same
    step. While a pad is on, a virtual that joins gets its colour at once, and
    one that leaves loses it. Changed pads count from the next press.

    To change some pads, send them in changed_pads: two clients that change
    different pads then don't undo each other, as they do with all pads in grid. A
    pad_index the grid does not have is a 422, and so is changed_pads beside grid.

    With rows or columns and no pads, the pads that still fit stay at their row
    and column, and new cells get a colour of the rainbow. A pads list that does
    not have one pad for each cell is a 422. In a grid that only gets another
    size, the pad that is on stays on at its row and column, or goes off with them.

    dmx_paused keeps the DMX input off the set's virtuals. Pausing also clears
    the pad that is on.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    current = PadSetUpdateView.of(ledfx.venues.get_or_raise(pad_set_id))
    update = body.apply(current, view=PadSetUpdateView)
    changed = {path[0] for path in body.changed}
    if "grid" in body.data and "changed_pads" in body.data:
        raise Invalid(
            Message(
                "pads_changed_beside_grid",
                "Change the grid or some of its pads, not both at once",
            ),
            loc=("body", "changed_pads"),
        )
    changed_pads = _by_index(update.changed_pads)
    if "name" in changed:
        ledfx.venues.ensure_free_name(update.name, renamed_id=pad_set_id)
    new_pads = ("grid", "pads") in body.changed
    new_size = "grid" in changed and not new_pads
    grid = update.grid
    ledfx.venues.update(
        pad_set_id,
        name=update.name if "name" in changed else None,
        virtual_ids=update.virtual_ids if "virtual_ids" in changed else None,
        color_pads=grid.stored() if new_pads else None,
        resize_to=GridSize(grid.rows, grid.columns) if new_size else None,
        changed_pads=changed_pads,
        paused=update.dmx_paused if "dmx_paused" in changed else None,
        move=update.move,
    )
    return _shown(ledfx, pad_set_id)


@router.delete("/pad-sets/{pad_set_id}", status=204)
async def delete_pad_set(pad_set_id: PadSetIdParam, ledfx: LedFxDep) -> None:
    """Delete a set of colour pads.

    Its virtuals stay, and lose the colour of its pad.
    """
    ledfx.venues.delete(pad_set_id)


@router.put("/pad-sets/{pad_set_id}/active-pad")
async def press_pad(
    pad_set_id: PadSetIdParam, body: ActivePadPut, ledfx: LedFxDep
) -> PadSet:
    """Press a pad: show its colour or gradient on all the set's virtuals.

    Their effects keep running, in that colour. A virtual without an effect shows
    the plain colour, and is dark again after the pad, but takes no pixels from
    another that runs. One that is switched off stays off: pad_not_shown_on in the
    answer names each that doesn't show the pad. It stays until another pad is
    pressed or this one is released, and is not saved, so it works in safe
    mode too. A virtual that joins the set meanwhile gets it as well; a pad
    that is changed meanwhile shows its new colour when it is pressed again. A
    pad_index the grid does not have is a 422.
    """
    ledfx.venues.activate_override(pad_set_id, body.pad_index)
    return _shown(ledfx, pad_set_id)


@router.delete("/pad-sets/{pad_set_id}/active-pad", status=204)
async def release_pad(pad_set_id: PadSetIdParam, ledfx: LedFxDep) -> None:
    """Release the pad that is on: the set's virtuals show their own colours again.

    204 whether or not a pad is on.
    """
    ledfx.venues.clear_override(pad_set_id)
