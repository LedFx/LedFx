"""v2: what LedFx found on the network by itself."""

from typing import Annotated

from pydantic import StringConstraints

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.found import FoundDevices, FoundDeviceUpdate
from ledfx.found import MOST_ID_LENGTH, FoundDevice

router = Router(tag="discovery")

FoundKey = Annotated[str, StringConstraints(min_length=1, max_length=MOST_ID_LENGTH)]


@router.get("/found-devices")
async def list_found_devices(ledfx: LedFxDep) -> FoundDevices:
    """List what LedFx found on the network and doesn't use yet.

    LedFx listens for devices and hubs (a Hue bridge, an OpenRGB server) while it
    runs, and searches every ten minutes. A search with POST /discovery/{type}
    adds what it finds here too. Nothing is added to LedFx by itself. next_step
    says what comes next: add, create a device with this type and add as its
    config; pair, its button has to be pressed; choose, pick from the devices
    behind the hub; change_address, LedFx has this light as the device device_id,
    but at an address where it doesn't answer: give that device this ip_address.
    What else LedFx has already isn't listed. What doesn't answer three searches in
    a row leaves the list. An ignored entry that LedFx doesn't hear now has no
    address and no add.

    Names come from the network: show them as text only. subscribe_changes tells
    when the list changes, as resource found_device.
    """
    return FoundDevices.of(ledfx.found)


@router.patch("/found-devices/{key}")
async def update_found_device(
    key: FoundKey, body: FoundDeviceUpdate, ledfx: LedFxDep
) -> FoundDevice:
    """Ignore something that LedFx found, or bring it back.

    An ignored one that isn't heard any more leaves the list when it is brought
    back; the answer is what it was.
    """
    return ledfx.found.ignore(key, body.ignored)
