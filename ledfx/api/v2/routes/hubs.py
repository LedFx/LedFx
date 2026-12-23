"""v2 hubs: list, add, read, change and remove."""

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.hubs import (
    AvailableDevice,
    Hub,
    HubCreate,
    HubUpdate,
    HubUpdateView,
)
from ledfx.api.v2.models.ids import HubIdParam
from ledfx.api.v2.models.removal import Removal
from ledfx.behind_hubs import what_is_behind
from ledfx.configuration.fields import DeviceIdStr
from ledfx.configuration.models import HubEntry
from ledfx.core import LedFxCore
from ledfx.devices.addresses import normalise_host
from ledfx.errors import Conflict, NeedsPairing, NotReady, ensure_writable
from ledfx.events import Resource

router = Router(tag="hubs")


def _shown(ledfx: LedFxCore, hub: HubEntry) -> Hub:
    return Hub.of(
        hub,
        online=ledfx.hubs.is_online(hub.id),
        trouble=ledfx.hubs.trouble_of(hub.id),
        device_ids=ledfx.hubs.device_ids_behind(hub.id),
    )


@router.get("/hubs")
async def list_hubs(ledfx: LedFxDep) -> list[Hub]:
    """List the bridges and servers that devices are behind.

    No answer has the login of a bridge.
    """
    ledfx.derived_changes.look_at(Resource.HUB)
    return [_shown(ledfx, hub) for hub in ledfx.hubs.all()]


@router.post("/hubs", status=201)
async def create_hub(body: HubCreate, ledfx: LedFxDep) -> Hub:
    """Add an OpenRGB server.

    One that does not answer is added too: it is offline, and trouble says why.
    The answer can take some seconds then. A server at the same address and port,
    or with the same name, is a 409 that names it.
    """
    ensure_writable(ledfx)
    hub = await ledfx.hubs.add_server(body.address, body.port, body.name)
    ledfx.derived_changes.look_at(Resource.HUB)
    return _shown(ledfx, hub)


@router.get("/hubs/{hub_id}")
async def get_hub(hub_id: HubIdParam, ledfx: LedFxDep) -> Hub:
    """Get a bridge or a server."""
    ledfx.derived_changes.look_at(Resource.HUB)
    return _shown(ledfx, ledfx.hubs.get_or_raise(hub_id))


@router.get(
    "/hubs/{hub_id}/available-devices", errors=(NotReady, NeedsPairing, Conflict)
)
async def list_available_devices(
    hub_id: HubIdParam, ledfx: LedFxDep
) -> list[AvailableDevice]:
    """List what is behind a bridge or a server, and could be a device.

    The entertainment areas of a Hue bridge, which people make in the Hue app, or
    the devices of an OpenRGB server that LedFx can drive. It is asked each time,
    which can take some seconds: a 503 when it does not answer, and a 409 of the
    type needs-pairing when a bridge does not accept LedFx. When the list is
    empty, nothing_behind in GET /schemas/hub says what people can do.
    """
    return [AvailableDevice.of(known) for known in await what_is_behind(ledfx, hub_id)]


@router.patch("/hubs/{hub_id}", errors=(NotReady, NeedsPairing))
async def update_hub(
    hub_id: HubIdParam, body: Partial[HubUpdate], ledfx: LedFxDep
) -> Hub:
    """Change a hub's name, address or port, for all devices behind it.

    Only the fields sent change, all of them or none. LedFx looks for a Hue
    bridge at its new address first: another bridge there is a 409 of the type
    needs-pairing, as LedFx has no login for it, and no answer is a 503. An
    OpenRGB server need not answer. The port of a Hue bridge can't change.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    hub = ledfx.hubs.get_or_raise(hub_id)
    update = body.apply(
        HubUpdateView(name=hub.name, address=hub.address, port=hub.port),
        view=HubUpdateView,
    )
    changed = {path[0] for path in body.changed}
    hub = await ledfx.hubs.change(
        hub_id,
        name=update.name if "name" in changed else None,
        # A hub whose stored name breaks the rules gets it as it was sent.
        address=normalise_host(update.address) if "address" in changed else hub.address,
        port=update.port,
    )
    ledfx.derived_changes.look_at(Resource.HUB)
    return _shown(ledfx, hub)


@router.get("/hubs/{hub_id}/removal")
async def get_hub_removal(hub_id: HubIdParam, ledfx: LedFxDep) -> Removal:
    """Get what removing a hub with its devices would take with it, and change.

    As GET /devices/{device_id}/removal, for all devices behind it. It changes
    nothing. A hub without devices takes nothing with it.
    """
    ledfx.hubs.get_or_raise(hub_id)
    behind = map(DeviceIdStr, ledfx.hubs.device_ids_behind(hub_id))
    removal = ledfx.virtuals.plan_removal_of_devices(behind)
    return Removal.of(removal, ledfx.virtuals.references_to(removal))


@router.delete("/hubs/{hub_id}", status=204)
async def delete_hub(
    hub_id: HubIdParam, ledfx: LedFxDep, with_devices: bool = False
) -> None:
    """Remove a bridge or a server, and its login.

    While devices are behind it that is a 409 that names one, unless with_devices
    is true: they go first then, as DELETE /devices/{device_id} removes them. See
    GET /hubs/{hub_id}/removal.
    """
    ensure_writable(ledfx)
    ledfx.hubs.remove(hub_id, with_devices=with_devices)
