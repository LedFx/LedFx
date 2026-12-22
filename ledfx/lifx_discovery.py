"""Finding LIFX devices, by broadcast and by mDNS. A search adds nothing itself:
v1's find_lifx adds each device that it is told of, v2 only lists them."""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass, field
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Generic, Literal, TypeVar

from lifx import Device as LifxApiDevice
from lifx import LifxError, discover_mdns, find_by_ip
from lifx.devices.base import DeviceState
from lifx.network import UdpTransport, create_message, parse_message
from lifx.protocol import packets
from typing_extensions import TypedDict

from ledfx.configuration.fields import DeviceIdStr
from ledfx.devices.addresses import Host
from ledfx.errors import Unavailable
from ledfx.names import is_blank, reported_name

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.devices import Device, DeviceManager

_LOGGER = logging.getLogger(__name__)

# Number of broadcast packets to send (handles packet loss on large networks)
UDP_BROADCAST_COUNT = 3
# Delay between broadcast packets (seconds)
UDP_BROADCAST_DELAY = 0.3
LIFX_UDP_PORT = 56700
# Extra seconds a scan may run past its timeout (questions to the devices, and
# what on_seen does, after the last reply) before it is cancelled.
SCAN_GRACE = 5

Method = Literal["udp", "mdns"]
FoundT = TypeVar("FoundT")


@dataclass(frozen=True)
class SeenLifx:
    """A LIFX device that answered a search."""

    serial: str
    label: str
    ip: str
    lifx_class: str  # lifx-async's class for it, such as "MatrixLight"
    method: Method


@dataclass
class Scan(Generic[FoundT]):
    """One method of a search: what on_seen made of each device, in the order
    they answered, and why the scan failed if it did."""

    method: Method
    found: list[FoundT] = field(default_factory=list)
    error: Exception | None = None


class LifxSearch(Generic[FoundT]):
    """Calls on_seen once with each LIFX device that answers. With ipv4_only, a
    device that a method finds by an IPv6 address waits for the other method to
    find it by an IPv4 one. Use it for one search."""

    def __init__(
        self,
        on_seen: Callable[[SeenLifx], Awaitable[FoundT]],
        ipv4_only: bool = False,
    ) -> None:
        self._on_seen = on_seen
        self._ipv4_only = ipv4_only
        self._seen_serials: set[str] = set()
        # They answered the broadcast, and then not the question who they are.
        self._silent_serials: set[str] = set()

    async def run(
        self, methods: tuple[Method, ...], timeout: float, broadcast_address: str
    ) -> list[Scan[FoundT]]:
        """Search by all the methods at once, never for much longer than
        timeout seconds. One that fails does not end the others."""
        scans = [Scan[FoundT](method) for method in methods]
        tasks = [
            asyncio.create_task(
                self._scan_mdns(scan.found, timeout)
                if scan.method == "mdns"
                else self._scan_udp(scan.found, timeout, broadcast_address)
            )
            for scan in scans
        ]
        try:
            _, overran = await asyncio.wait(tasks, timeout=timeout + SCAN_GRACE)
        finally:
            for task in tasks:
                task.cancel()  # no-op once finished
            # Until each has closed its sockets, also when this is cancelled.
            await asyncio.gather(*tasks, return_exceptions=True)

        for scan, task in zip(scans, tasks, strict=True):
            if task in overran:
                _LOGGER.warning("LIFX %s discovery was too slow: stopped", scan.method)
                scan.found = []
                scan.error = TimeoutError(f"{scan.method} took too long")
                continue
            error = task.exception()
            if isinstance(error, (LifxError, OSError)):
                _LOGGER.warning("LIFX %s discovery error: %s", scan.method, error)
                scan.error = error
            elif isinstance(error, Exception):
                _LOGGER.error("LIFX %s discovery failed", scan.method, exc_info=error)
                scan.error = error
                scan.found = []
            _LOGGER.info(
                "LIFX %s discovery found %d devices", scan.method, len(scan.found)
            )
        return scans

    async def _scan_udp(
        self, found: list[FoundT], timeout: float, broadcast_address: str
    ) -> None:
        """Ask every device to answer, then listen for timeout seconds.

        All the packets go out at the start: a device that has answered stays
        quiet for a while, so asking again later finds no more."""
        message = create_message(
            packets.Device.GetService(),
            source=random.randint(2, 0xFFFFFFFF),
            target=bytes(8),  # every device
            res_required=True,
        )
        async with UdpTransport(broadcast=True) as transport:
            for i in range(UDP_BROADCAST_COUNT):
                if i > 0:
                    await asyncio.sleep(UDP_BROADCAST_DELAY)
                await transport.send(message, (broadcast_address, LIFX_UDP_PORT))
                _LOGGER.info(
                    "LIFX UDP broadcast %d/%d sent to %s:%d",
                    i + 1,
                    UDP_BROADCAST_COUNT,
                    broadcast_address,
                    LIFX_UDP_PORT,
                )
            loop = asyncio.get_running_loop()
            end = loop.time() + timeout
            while (remaining := end - loop.time()) > 0:
                try:
                    data, address = await transport.receive(timeout=min(remaining, 1.0))
                    header, _ = parse_message(data)
                    # The target is 8 bytes, and a serial its first 6.
                    await self._ask_who(header.target[:6].hex(), address[0], found)
                except LifxError:
                    pass  # no reply within the second, or not a LIFX one

    async def _ask_who(self, serial: str, ip: str, found: list[FoundT]) -> None:
        """Get the device that answered from ip, and report it."""
        if serial in self._seen_serials or serial in self._silent_serials:
            return
        _LOGGER.debug("LIFX UDP response from %s (serial=%s)", ip, serial)
        try:
            device = await find_by_ip(ip=ip)
            if device is not None:
                await self._report(device, "udp", found)
        except (LifxError, OSError) as error:
            self._silent_serials.add(serial)
            _LOGGER.debug("LIFX UDP: couldn't get device info for %s: %s", ip, error)

    async def _scan_mdns(self, found: list[FoundT], timeout: float) -> None:
        try:
            async with aclosing(discover_mdns(timeout=timeout)) as devices:
                async for device in devices:
                    await self._report(device, "mdns", found)
        except TimeoutError:
            pass  # the time is up

    async def _report(
        self, device: LifxApiDevice[DeviceState], method: Method, found: list[FoundT]
    ) -> None:
        """Tell on_seen of the device, unless another method already did, and
        close it: also when the scan is cancelled meanwhile."""
        try:
            if device.serial in self._seen_serials:
                return
            if self._ipv4_only and not _is_ipv4(device.ip):
                _LOGGER.info("LIFX %s has no IPv4 address", device.serial)
                return
            self._seen_serials.add(device.serial)
            try:
                label = await device.get_label()
            except (LifxError, OSError):
                label = ""
            if is_blank(label):
                label = f"LIFX {device.serial[-6:]}"
            lifx_class = type(device).__name__
            _LOGGER.info(
                "LIFX discovered: %s (%s) at %s -> %s",
                label,
                device.serial,
                device.ip,
                lifx_class,
            )
            seen = SeenLifx(device.serial, label, device.ip, lifx_class, method)
            found.append(await self._on_seen(seen))
        finally:
            await device.close()


def _is_ipv4(address: str) -> bool:
    try:
        IPv4Address(address)
    except ValueError:
        return False
    return True


def lifx_with_serial(devices: "DeviceManager", serial: str) -> "Device | None":
    """The device LedFx has for the LIFX device with this serial."""
    for device in devices.values():
        if device.type == "lifx" and getattr(device.config, "serial", None) == serial:
            return device
    return None


def _device_at_its_address(devices: "DeviceManager", seen: SeenLifx) -> "Device | None":
    """The device LedFx has at the address of a LIFX device. Not another LIFX
    device, which had that address before."""
    device = devices.registered_device_at(seen.ip, IPv4Address(seen.ip))
    if device is None or getattr(device.config, "serial", None) is not None:
        return None
    return device


class LIFXConfigToAdd(TypedDict):
    """All that adding a LIFX device takes: LedFx asks it for the rest."""

    # Its label, numbered if that is in use: "Lamp (2)".
    name: str
    ip_address: Host


@dataclass(frozen=True)
class FoundLIFX:
    """A LIFX device on the network. To add it, create a device with this type
    and config."""

    type: Literal["lifx"]
    name: str
    address: Host
    config: LIFXConfigToAdd
    # The device LedFx had for it when it was found, also at another address.
    device_id: DeviceIdStr | None


async def find_lifx_devices(ledfx: "LedFxCore", found: list[FoundLIFX]) -> None:
    """Search by broadcast and mDNS for as long as the settings say, and append
    each device to found as soon as it has answered. Adds no device. Raises
    Unavailable when neither can search the network."""

    async def report(seen: SeenLifx) -> None:
        existing = lifx_with_serial(ledfx.devices, seen.serial)
        if existing is None:
            existing = _device_at_its_address(ledfx.devices, seen)
        name = name_to_add = reported_name(seen.label, otherwise=seen.serial)
        if existing is None:
            name_to_add = ledfx.devices.first_free_name(
                name, also_taken=[other.config["name"] for other in found]
            )
        found.append(
            FoundLIFX(
                type="lifx",
                name=name,
                address=seen.ip,
                config={"name": name_to_add, "ip_address": seen.ip},
                device_id=None if existing is None else existing.id,
            )
        )

    scans = await LifxSearch(report, ipv4_only=True).run(
        ("mdns", "udp"),
        ledfx.config.lifx_discovery_timeout,
        ledfx.config.lifx_broadcast_address,
    )
    errors = [scan.error for scan in scans if scan.error is not None]
    if found or len(errors) < len(scans):
        return
    for error in errors:
        if not isinstance(error, (LifxError, OSError)):
            raise error  # LedFx's own fault, not the network's
    reasons = "; ".join(str(error) for error in errors)
    raise Unavailable("Searching the network", reasons) from errors[0]
