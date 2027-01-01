"""Finding the devices of an OpenRGB server. A search adds nothing."""

import asyncio
import logging
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from openrgb.orgb import Device as ServerDevice
from typing_extensions import TypedDict

from ledfx.configuration.fields import DeviceId
from ledfx.devices.addresses import Host, address_text
from ledfx.devices.addresses import look_up as look_up_host
from ledfx.devices.openrgb import (
    OPENRGB_PORT,
    PROTOCOL_VERSION,
    OpenRGB,
    has_direct_mode,
)
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.errors import Unavailable
from ledfx.finding import Seen
from ledfx.log_records import Named
from ledfx.messages import Sentence
from ledfx.names import reported_name
from ledfx.openrgb_client import EndingOpenRGBClient

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)


def devices_of_server(
    address: str, port: int, stop: threading.Event | None = None
) -> list[ServerDevice]:
    """Ask the OpenRGB server at address for its devices, then disconnect.
    Blocking, for as long as EndingOpenRGBClient takes at most, or until stop is
    set."""
    # The library's own default version also asks for the server's plugins, and
    # OpenRGB 1.0 in server mode leaves that unanswered for 10 s.
    client = EndingOpenRGBClient(
        address=address, port=port, protocol_version=PROTOCOL_VERSION, stop=stop
    )
    try:
        return [device for device in client.devices if device is not None]
    finally:
        client.disconnect()


async def ask_for_devices(address: str, port: int) -> list[ServerDevice]:
    """devices_of_server, in a thread. When this is cancelled, it ends once the
    thread has disconnected and ended."""
    stop = threading.Event()
    asking = asyncio.create_task(
        asyncio.to_thread(devices_of_server, address, port, stop)
    )
    try:
        await asyncio.wait([asking])  # which a cancel does not pass on to it
    except asyncio.CancelledError:
        stop.set()
        await asyncio.gather(asking, return_exceptions=True)
        raise
    return asking.result()


def can_be_driven(device: ServerDevice) -> bool:
    """Not without LEDs, and not without a direct mode."""
    if not device.leds:
        _LOGGER.debug("OpenRGB device %s has no LEDs: left out", Named(device.name))
        return False
    if not has_direct_mode(device):
        _LOGGER.info(
            "OpenRGB device %s has no direct mode: left out", Named(device.name)
        )
        return False
    return True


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
    device_id: DeviceId | None


# Where OpenRGB listens on LedFx's own computer. LedFx looks nowhere else by
# itself: OpenRGB doesn't announce itself.
OWN_SERVER = "127.0.0.1"
NO_OPENRGB_SERVER = Sentence(
    "openrgb_server_not_answering", "No OpenRGB server is responding at {address}."
)


async def look_for_own_server(ledfx: "LedFxCore") -> None:
    """Note OpenRGB in the found list, if it runs on LedFx's own computer."""
    try:
        await find_openrgb_devices(ledfx, OWN_SERVER, OPENRGB_PORT, [])
    except Unavailable as error:
        _LOGGER.debug("No OpenRGB on this computer: %s", error)


async def find_openrgb_devices(
    ledfx: "LedFxCore", server: Host, port: int, found: list[FoundOpenRGB]
) -> None:
    """Append each device of the OpenRGB server to found, but not those that LedFx
    can't drive: without LEDs, or without a direct mode. Adds no device. Raises
    Unavailable when no OpenRGB server answers there."""
    try:
        address = await look_up_host(server)
        devices = await ask_for_devices(address_text(address), port)
    except (OutputNotReady, OSError) as error:
        reason = str(error) or "it did not answer as one"
        raise Unavailable(
            f"The OpenRGB server at {server}:{port}",
            reason,
            told=NO_OPENRGB_SERVER(address=server),
        ) from error

    at_server = {
        (device.config.port, device.config.openrgb_id): device
        for device in ledfx.devices.devices_at(server, address)
        if isinstance(device, OpenRGB) and ledfx.devices.get(device.id) is device
    }
    for device in devices:
        if not can_be_driven(device):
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
    if found and address.is_loopback:
        ledfx.found.note(
            "openrgb",
            Seen(
                id=f"{address}_{port}",
                name="OpenRGB",
                address=str(address),
                to_add={"address": str(address), "port": port},
                device_count=len(found),
            ),
        )
