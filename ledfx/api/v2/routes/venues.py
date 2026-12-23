"""v2 venues: groups of virtuals, and the pads that recolour them."""

from typing import TYPE_CHECKING

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import VenueIdParam
from ledfx.api.v2.models.venues import (
    Venue,
    VenueCreate,
    VenueOverride,
    VenueUpdate,
    VenueUpdateView,
)
from ledfx.errors import NotFound, ensure_writable
from ledfx.events import Resource
from ledfx.integrations.dmx_input import compute_dmx_mapped
from ledfx.venues import GridSize

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

router = Router(tag="venues")


def _shown(ledfx: "LedFxCore", venue_id: str) -> Venue:
    venue = ledfx.venues.get_or_raise(venue_id)
    _, mapped_venues = compute_dmx_mapped(ledfx)
    return Venue.of(
        venue_id,
        venue,
        active_pad=ledfx.venues.active_pad(venue_id),
        pad_not_shown_on=ledfx.venues.pad_not_shown_on(venue_id),
        dmx_mapped=venue_id in mapped_venues,
    )


@router.get("/venues")
async def list_venues(ledfx: LedFxDep) -> list[Venue]:
    """List the venues."""
    ledfx.derived_changes.look_at(Resource.VENUE)  # they show pad_not_shown_on
    return [_shown(ledfx, venue_id) for venue_id in ledfx.venues.list_venues()]


@router.post("/venues", status=201, errors=[NotFound])
async def create_venue(body: VenueCreate, ledfx: LedFxDep) -> Venue:
    """Create a venue.

    It has the virtuals sent, or none, and the hues of a rainbow on its pads.
    A name another venue has, ignoring case and surrounding spaces, is a 409.
    A virtual in another venue is a 409 that names that venue; with move, it
    leaves that venue. All or nothing: a 4xx means no venue was made and no
    virtual moved.
    """
    ensure_writable(ledfx)  # safe mode answers before a name in use
    ledfx.venues.ensure_free_name(body.name)
    venue_id, _ = ledfx.venues.create(
        body.name,
        rows=body.rows,
        cols=body.columns,
        virtual_ids=body.virtual_ids,
        move=body.move,
    )
    return _shown(ledfx, venue_id)


@router.get("/venues/{venue_id}")
async def get_venue(venue_id: VenueIdParam, ledfx: LedFxDep) -> Venue:
    """Get a venue."""
    ledfx.derived_changes.look_at(Resource.VENUE)  # it shows pad_not_shown_on
    return _shown(ledfx, venue_id)


@router.patch("/venues/{venue_id}")
async def update_venue(
    venue_id: VenueIdParam, body: Partial[VenueUpdate], ledfx: LedFxDep
) -> Venue:
    """Change a venue's name, virtuals or pads, or pause DMX for it.

    Only the fields sent change; virtual_ids and pads replace their list. All
    or nothing: a 4xx means nothing changed. A name another venue has, ignoring
    case and surrounding spaces, is a 409. A virtual in another venue is a
    409 that names that venue; with move, it leaves that venue in the same
    step. While a pad is on, a virtual that joins gets its colour at once, and
    one that leaves loses it. Changed pads count from the next press.

    With rows or columns and no pads, the pads that still fit stay at their row
    and column, and new cells get a colour of the rainbow. A pads list that does
    not have one pad for each cell is a 422. In a grid that only gets another
    size, the pad that is on stays on at its row and column, or goes off with them.

    dmx_paused keeps the DMX input off the venue's virtuals. Pausing also clears
    the pad that is on.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    current = VenueUpdateView.of(ledfx.venues.get_or_raise(venue_id))
    update = body.apply(current, view=VenueUpdateView)
    changed = {path[0] for path in body.changed}
    if "name" in changed:
        ledfx.venues.ensure_free_name(update.name, renamed_id=venue_id)
    new_pads = ("color_pads", "pads") in body.changed
    new_size = "color_pads" in changed and not new_pads
    grid = update.color_pads
    ledfx.venues.update(
        venue_id,
        name=update.name if "name" in changed else None,
        virtual_ids=update.virtual_ids if "virtual_ids" in changed else None,
        color_pads=grid.stored() if new_pads else None,
        resize_to=GridSize(grid.rows, grid.columns) if new_size else None,
        paused=update.dmx_paused if "dmx_paused" in changed else None,
        move=update.move,
    )
    return _shown(ledfx, venue_id)


@router.delete("/venues/{venue_id}", status=204)
async def delete_venue(venue_id: VenueIdParam, ledfx: LedFxDep) -> None:
    """Delete a venue.

    Its virtuals stay, and lose the colour of its pad.
    """
    ledfx.venues.delete(venue_id)


@router.put("/venues/{venue_id}/override")
async def set_venue_override(
    venue_id: VenueIdParam, body: VenueOverride, ledfx: LedFxDep
) -> Venue:
    """Press a pad: show its colour or gradient on all the venue's virtuals.

    Their effects keep running, in that colour. A virtual without an effect shows
    the plain colour, and is dark again after the pad, but takes no pixels from
    another that runs. One that is switched off stays off: pad_not_shown_on in the
    answer names each that doesn't show the pad. It stays until another pad is
    pressed or the override is cleared, and is not saved, so it works in safe
    mode too. A virtual that joins the venue meanwhile gets it as well; a pad
    that is changed meanwhile shows its new colour when it is pressed again. A
    pad_index the grid does not have is a 422.
    """
    ledfx.venues.activate_override(venue_id, body.pad_index)
    return _shown(ledfx, venue_id)


@router.delete("/venues/{venue_id}/override", status=204)
async def clear_venue_override(venue_id: VenueIdParam, ledfx: LedFxDep) -> None:
    """Clear the override: the venue's virtuals show their own colours again.

    204 whether or not a pad is on.
    """
    ledfx.venues.clear_override(venue_id)
