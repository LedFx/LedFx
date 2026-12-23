"""v2 flashes: a colour over what the lights show, for as long as somebody holds it."""

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.flashes import Flash, FlashCreate, FlashUpdate
from ledfx.api.v2.models.ids import FlashIdParam
from ledfx.errors import Conflict, NotFound

router = Router(tag="flashes")


@router.post("/flashes", status=201, errors=[NotFound, Conflict])
async def create_flash(body: FlashCreate, ledfx: LedFxDep) -> Flash:
    """Flash these lights with a colour (default: all).

    It ends by itself. For one that lasts while a finger holds it, ask for 2 seconds
    and renew it each second with a PATCH: then no light stays on when the client is
    gone. Of several flashes on a light the latest shows, and the one before comes
    back if it still runs.

    A light that is off, or that runs 64 flashes already, is passed over: virtual_ids
    in the answer has those that took it. 409 if none did. 404 for an unknown light,
    and then none flashes.
    """
    return Flash.of(ledfx.flashes.start(body.params(), body.virtual_ids))


@router.patch("/flashes/{flash_id}")
async def update_flash(
    flash_id: FlashIdParam, body: FlashUpdate, ledfx: LedFxDep
) -> Flash:
    """Hold a flash for hold_ms from now.

    One that is fading out comes up again from where it is: as fast as its ramp, or as
    its fade if it has no ramp. With 0 it fades out now from where it is, also while it
    is still coming up. fade_ms is the time from full, so it is gone sooner then. 404
    when it has ended: start another one.
    """
    return Flash.of(ledfx.flashes.hold(flash_id, body.hold_ms))


@router.delete("/flashes/{flash_id}", status=204)
async def delete_flash(flash_id: FlashIdParam, ledfx: LedFxDep) -> None:
    """End a flash at once, without its fade. The same answer if it has ended."""
    ledfx.flashes.end(flash_id)


@router.delete("/flashes", status=204)
async def delete_flashes(ledfx: LedFxDep) -> None:
    """End every flash at once, also those of others."""
    ledfx.flashes.end_all()
