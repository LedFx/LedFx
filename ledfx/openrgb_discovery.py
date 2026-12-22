"""Finding the devices of an OpenRGB server. A search adds nothing."""

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from openrgb.orgb import Device as ServerDevice
from typing_extensions import TypedDict

from ledfx.configuration.fields import DeviceIdStr
from ledfx.devices.addresses import Host, address_text
from ledfx.devices.addresses import look_up as look_up_host
from ledfx.devices.openrgb import PROTOCOL_VERSION, OpenRGB, has_direct_mode
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.errors import Unavailable
from ledfx.names import reported_name
from ledfx.openrgb_client import EndingOpenRGBClient

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)


def devices_of_server(address: str, port: int) -> list[ServerDevice]:
    """Ask the OpenRGB server at address for its devices, then disconnect.
    Blocking, for as long as EndingOpenRGBClient takes at most."""
    # The library's own default version also asks for the server's plugins, and
    # OpenRGB 1.0 in server mode leaves that unanswered for 10 s.
    client = EndingOpenRGBClient(
        address=address, port=port, protocol_version=PROTOCOL_VERSION
    )
    try:
        return [device for device in client.devices if device is not None]
    finally:
        client.disconnect()


class OpenRGBConfigToAdd(TypedDict):
    """All that adding a device of an OpenRGB server takes."""

    # Its name there, numbered if that is in use: "Corsair RAM (2)".
    name: str
    ip_address: Host
    port: int
    openrgb_id: int
    pixel_count: int


@dataclass(frozen=True)
class FoundOpenRGB:
    """A device of an OpenRGB server. To add it, create a device with this
    type and config."""

    type: Literal["openrgb"]
    name: str
    # The OpenRGB server's.
    address: Host
    config: OpenRGBConfigToAdd
    # The device LedFx had for it when it was found.
    device_id: DeviceIdStr | None


async def find_openrgb_devices(
    ledfx: "LedFxCore", server: Host, port: int, found: list[FoundOpenRGB]
) -> None:
    """Append each device of the OpenRGB server to found, but not those that LedFx
    can't drive: without LEDs, or without a direct mode. Adds no device. Raises
    Unavailable when no OpenRGB server answers there."""
    try:
        address = await look_up_host(server, ledfx.thread_executor)
        devices = await asyncio.to_thread(
            devices_of_server, address_text(address), port
        )
    except (OutputNotReady, OSError) as error:
        reason = str(error) or "it did not answer as one"
        raise Unavailable(f"The OpenRGB server at {server}:{port}", reason) from error

    at_server = {
        (device.config.port, device.config.openrgb_id): device
        for device in ledfx.devices.devices_at(server, address)
        if isinstance(device, OpenRGB) and ledfx.devices.get(device.id) is device
    }
    for device in devices:
        if not device.leds:
            _LOGGER.debug("OpenRGB device %s has no LEDs: left out", device.name)
            continue
        if not has_direct_mode(device):
            _LOGGER.info("OpenRGB device %s has no direct mode: left out", device.name)
            continue
        name = reported_name(device.name, otherwise=f"OpenRGB device {device.id}")
        existing = at_server.get((port, device.id))
        name_to_add = name
        if existing is None:
            name_to_add = ledfx.devices.first_free_name(
                name, also_taken=[other.config["name"] for other in found]
            )
        found.append(
            FoundOpenRGB(
                type="openrgb",
                name=name,
                address=server,
                config={
                    "name": name_to_add,
                    "ip_address": server,
                    "port": port,
                    "openrgb_id": device.id,
                    "pixel_count": len(device.leds),
                },
                device_id=None if existing is None else existing.id,
            )
        )
