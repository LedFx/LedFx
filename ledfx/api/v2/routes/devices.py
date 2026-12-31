"""v2 devices: list, add, read, change, delete, activate and ping."""

from collections.abc import Mapping

from icmplib import SocketPermissionError
from pydantic import ValidationError

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.problem import (
    ProblemDetailError,
    validation_errors,
    validation_problem,
)
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.devices import (
    Device,
    DeviceCreate,
    DeviceNotLoaded,
    DevicePattern,
    DeviceUpdate,
    Ping,
    shown_device,
)
from ledfx.api.v2.models.ids import DeviceIdParam
from ledfx.api.v2.models.plugins import (
    checked_change,
    checked_config,
    partial_variant,
    plugin_checks_config,
    refuse_settings_of_hub,
    registered_variant,
    settings_of_hub,
)
from ledfx.api.v2.models.removal import Removal
from ledfx.configuration.models import DeviceEntry, HubEntry, PatternPart
from ledfx.core import LedFxCore
from ledfx.devices import Device as DeviceObject
from ledfx.errors import (
    Invalid,
    NeedsPairing,
    NotFound,
    NotReady,
    Unavailable,
    ensure_writable,
)
from ledfx.events import Resource
from ledfx.messages import Message

router = Router(tag="devices")
_HUB_IN_BODY = ("body", "hub_id")


def _shown(ledfx: LedFxCore, device: DeviceObject) -> Device:
    ledfx.derived_changes.look_at(Resource.DEVICE)  # it shows its virtuals
    return _with_its_virtuals(ledfx, device)


def _with_its_virtuals(ledfx: LedFxCore, device: DeviceObject) -> Device:
    hub_id = ledfx.hubs.id_for_device(device.id)
    of_hub = None if hub_id is None else ledfx.hubs.trouble_for_devices(hub_id)
    return shown_device(
        device,
        ledfx.virtuals.on_device(device.id),
        ledfx.virtuals.own_virtual(device.id),
        hub_id=hub_id,
        trouble=device.trouble if of_hub is None else of_hub,
    )


def _hub_to_add_behind(ledfx: LedFxCore, body: DeviceCreate) -> HubEntry | None:
    if not settings_of_hub("device", body.type):
        if body.hub_id is not None:
            raise Invalid(
                Message(
                    "device_type_without_hub",
                    "This type of device isn't behind a bridge or server",
                ),
                loc=_HUB_IN_BODY,
            )
        return None
    if body.hub_id is None:
        raise Invalid(
            Message(
                "hub_id_missing", "Name the bridge or server that the device is behind"
            ),
            loc=_HUB_IN_BODY,
        )
    for hub in ledfx.hubs.all():
        if (hub.id, hub.type) == (body.hub_id, body.type):
            return hub
    raise _no_such_hub(body)


def _no_such_hub(body: DeviceCreate) -> Invalid:
    return Invalid(
        Message(
            "hub_id_unknown",
            "No bridge or server for this type of device has the id '{id}'",
            id=str(body.hub_id),
        ),
        loc=_HUB_IN_BODY,
    )


def _not_loaded(ledfx: LedFxCore, entry: DeviceEntry) -> Device:
    return DeviceNotLoaded.because(
        entry,
        ledfx.devices.why_not_loaded(entry),
        mac_address=ledfx.devices.mac_address_of_stored(entry),
    )


def _refuse_what_is_not_filled_in(
    device_type: type[DeviceObject], config: Mapping[str, object]
) -> None:
    """A device that is added without what it can't tell would get a default that
    is hardly ever right. The answer names what else is wrong too."""
    errors = [
        ProblemDetailError(
            loc=["body", "config", name],
            msg="Field required: the device doesn't tell it",
            type="missing",
        )
        for name in device_type.NOT_TOLD
        if name not in config
    ]
    if not errors:
        return
    try:
        device_type.config_model().model_validate(config)
    except ValidationError as err:
        errors += validation_errors(err, prefix=("body", "config"))
    raise validation_problem(errors)


@router.get("/devices")
async def list_devices(ledfx: LedFxDep) -> list[Device]:
    """List the devices.

    Those that LedFx could not load come last, with available: false.
    """
    ledfx.derived_changes.look_at(Resource.DEVICE)  # they show their virtuals
    return [
        *(_with_its_virtuals(ledfx, device) for device in ledfx.devices.values()),
        *(_not_loaded(ledfx, entry) for entry in ledfx.devices.not_loaded()),
    ]


@router.post("/devices", status=201, errors=(NotReady, NeedsPairing))
async def create_device(body: DeviceCreate, ledfx: LedFxDep) -> Device:
    """Add a device, with a virtual for all its pixels.

    The virtual's id is own_virtual_id. A WLED needs only its ip_address:
    LedFx reads the rest from it, and names it after itself unless config has a
    name. rgbw_led, sync_mode and icon_name are always the ones LedFx finds for
    the WLED; change them once it is added. Its pixel_count can't be set. An add
    can take some seconds, as LedFx asks the device about itself.

    An address that another device uses is a 409 that names that device, and
    so is a name in use. A device that does not answer is a 503. A Nanoleaf
    without credentials is paired with LedFx first: until its button is pressed
    that is a 409 of the type needs-pairing, whose detail says what to do before
    trying again.

    Many devices can't tell how many pixels they have, such as one that takes
    Art-Net, DDP or E1.31. Their type's schema requires pixel_count, and without it
    the answer is a 422, not a device with one pixel. For a Govee it is the number of
    segments.

    A device behind a bridge or a server needs its hub_id, and has no address of
    its own: add in GET /hubs/{hub_id}/available-devices is the body to send. A Hue bridge
    has to be paired with LedFx first, see POST /pairing.
    """
    ensure_writable(ledfx)  # safe mode answers before a 422
    variant = partial_variant(registered_variant("device", body.type))
    refuse_settings_of_hub(body.type, body.config)
    hub = _hub_to_add_behind(ledfx, body)
    config = checked_config(variant, body.config, body.config)
    _refuse_what_is_not_filled_in(ledfx.devices.get_class(body.type), config)
    try:
        with plugin_checks_config():
            device = await ledfx.devices.add(body.type, config, hub)
    except NotFound as error:  # the hub was deleted meanwhile
        raise _no_such_hub(body) from error
    return _shown(ledfx, device)


@router.get("/devices/{device_id}")
async def get_device(device_id: DeviceIdParam, ledfx: LedFxDep) -> Device:
    """Get a device."""
    for entry in ledfx.devices.not_loaded():
        if entry.id == device_id:
            return _not_loaded(ledfx, entry)
    return _shown(ledfx, ledfx.devices.get_or_raise(device_id))


@router.patch("/devices/{device_id}")
async def update_device(
    device_id: DeviceIdParam, body: DeviceUpdate, ledfx: LedFxDep
) -> Device:
    """Change some of a device's settings.

    Only the settings sent change. They are checked against the device's
    type; one the change leaves alone is kept even if it lies outside the bounds
    v2 accepts in a request. A new name renames the device's own virtual too.
    A secret that is not sent keeps its value; null clears it.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    device = ledfx.devices.get_or_raise(device_id)
    variant = registered_variant("device", device.type)
    refuse_settings_of_hub(device.type, body.config)
    changes = checked_change(variant, device.config, body.config)
    with plugin_checks_config():
        ledfx.devices.update_device_config(device, changes)
    return _shown(ledfx, device)


@router.delete("/devices/{device_id}", status=204)
async def delete_device(device_id: DeviceIdParam, ledfx: LedFxDep) -> None:
    """Delete a device.

    Its own virtual goes with it, and so does each virtual it leaves without
    pixels; see GET /devices/{device_id}/removal. Scenes forget them.
    """
    ledfx.virtuals.remove_device(device_id)


@router.get("/devices/{device_id}/removal")
async def get_device_removal(device_id: DeviceIdParam, ledfx: LedFxDep) -> Removal:
    """Get what deleting the device would take with it, and what it would change.

    It changes nothing, and is worked out as the delete itself does.
    """
    removal = ledfx.virtuals.plan_device_removal(device_id)
    return Removal.of(removal, ledfx.virtuals.references_to(removal))


@router.post("/devices/{device_id}/activate")
async def activate_device(device_id: DeviceIdParam, ledfx: LedFxDep) -> Device:
    """Open the connection to a device.

    LedFx does so by itself when a virtual starts on the device. A WLED's
    address is looked up again first. The answer does not wait for the
    connection. Nothing is saved.
    """
    device = ledfx.devices.get_or_raise(device_id)
    await ledfx.devices.refresh_address(device)
    # It can have been deleted during the lookup.
    device = ledfx.devices.get_or_raise(device_id)
    device.activate()
    return _shown(ledfx, device)


@router.post("/devices/{device_id}/ping", errors=(NotReady,))
async def ping_device(device_id: DeviceIdParam, ledfx: LedFxDep) -> Ping:
    """Ping a device four times.

    A device without an IP address is a 409. A 503 means that its host name
    was not found, or that the system does not let LedFx ping.
    """
    device = ledfx.devices.get_or_raise(device_id)
    try:
        # At most 2 s, after a lookup of at most 3 s.
        result = await ledfx.devices.ping_device(
            device, count=4, interval=0.1, timeout=0.4
        )
    except SocketPermissionError as err:
        raise Unavailable(
            "Ping",
            told=Message(
                "ping_not_allowed", "This computer does not let LedFx ping devices."
            ),
        ) from err
    return Ping.of(result)


@router.put("/devices/{device_id}/test-pattern", errors=(NotReady,))
async def replace_test_pattern(
    device_id: DeviceIdParam, body: DevicePattern, ledfx: LedFxDep
) -> DevicePattern:
    """Light pixels of a device, in place of what runs on it.

    To find out where they are. They are numbered as in a virtual's segments,
    and the global brightness applies. It also shows while the lights are off, or
    the sending to them is paused.

    It ends by itself after duration_s seconds, and what runs on the device
    shows again. Send the request again before then to go on, with the same
    parts or others. Nothing is saved. A device that is offline is a 503, and a
    part past its last pixel a 422.
    """
    parts = [PatternPart(part.start, part.end, part.color) for part in body.parts]
    await ledfx.devices.show_pattern(device_id, parts, body.duration_s)
    return body


@router.delete("/devices/{device_id}/test-pattern", status=204)
async def delete_test_pattern(device_id: DeviceIdParam, ledfx: LedFxDep) -> None:
    """End the test pattern (204 whether or not the device shows one)."""
    ledfx.devices.end_pattern(device_id)
