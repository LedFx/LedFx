"""Finding LIFX devices, by broadcast and by mDNS. A search adds nothing itself:
v1's find_lifx adds each device that it is told of, v2 only lists them."""

import asyncio
import logging
import random
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from ipaddress import IPv4Address, ip_address
from typing import TYPE_CHECKING, Generic, Literal, TypeVar

from typing_extensions import TypedDict
from zeroconf.asyncio import AsyncServiceInfo

from ledfx.configuration.fields import DeviceId
from ledfx.devices.addresses import Host
from ledfx.errors import Unavailable
from ledfx.finding import (
    NETWORK_NOT_SEARCHED,
    Announcement,
    Finder,
    Seen,
    announced_address,
    announced_addresses,
)
from ledfx.lifx_library import load_lifx
from ledfx.mdns import Mdns, address_of_service
from ledfx.names import is_blank, reported_name
from ledfx.udp_search import Question, ask_the_network

if TYPE_CHECKING:
    from lifx import Device as LifxApiDevice
    from lifx.devices.base import DeviceState

    from ledfx.core import LedFxCore
    from ledfx.devices import Device, DeviceManager

_LOGGER = logging.getLogger(__name__)


async def find_by_ip(ip: str, port: int) -> "LifxApiDevice[DeviceState] | None":
    """The LIFX device at ip, as lifx-async finds it, loading the
    library first. A test puts its own network here instead."""
    library = await load_lifx()
    return await library.find_by_ip(ip=ip, port=port)


# The question is broadcast again after these pauses: large networks lose
# packets. All at the start: a device that has answered stays quiet for a while,
# so asking again later finds no more.
PAUSES_S = (0.3, 0.3)
LIFX_UDP_PORT = 56700
LIFX_SERVICE = "_lifx._udp.local."
# How long a search listens for mDNS at most: devices answer within a second or
# so, and those that are slower still answer the broadcast.
LIFX_MDNS_SEARCH_S = 5.0
# How long a search listens for answers to a broadcast. v1's find_lifx listens for
# as long as it is told.
BROADCAST_SEARCH_S = 5.0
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
    find it by an IPv4 one. With tells_twins, on_seen hears of a serial number again
    when it answers from another address too. Without logs_unavailable, only the scan
    says that the network can't be searched, not the log. Use it for one search."""

    def __init__(
        self,
        mdns: Mdns,
        on_seen: Callable[[SeenLifx], Awaitable[FoundT]],
        ipv4_only: bool = False,
        tells_twins: bool = False,
        logs_unavailable: bool = True,
    ) -> None:
        self._mdns = mdns
        self._tells_twins = tells_twins
        self._on_seen = on_seen
        self._ipv4_only = ipv4_only
        self._logs_unavailable = logs_unavailable
        # By _key().
        self._seen: set[tuple[str, str | None]] = set()
        # They answered the broadcast, and then not the question who they are.
        # mDNS still asks them.
        self._silent: set[tuple[str, str | None]] = set()

    def _key(self, serial: str, ip: str) -> tuple[str, str | None]:
        """What on_seen hears of once."""
        return serial, ip if self._tells_twins else None

    async def run(
        self, methods: tuple[Method, ...], timeout: float, broadcast_address: str
    ) -> list[Scan[FoundT]]:
        """Search by all the methods at once, never for much longer than
        timeout seconds. One that fails does not end the others."""
        library = await load_lifx()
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
            if isinstance(error, (library.LifxError, OSError, Unavailable)):
                if self._logs_unavailable or not isinstance(error, Unavailable):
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
        """Ask every device to answer, and listen for timeout seconds. Each that
        answered is then asked who it is, also when that takes longer."""
        # Loaded by run(); imported here so that loading this module
        # does not load the library.
        from lifx.network import create_message, parse_message
        from lifx.protocol import packets

        library = await load_lifx()
        message = create_message(
            packets.Device.GetService(),
            source=random.randint(2, 0xFFFFFFFF),
            target=bytes(8),  # every device
            res_required=True,
        )
        question = Question(
            message, LIFX_UDP_PORT, IPv4Address(broadcast_address), PAUSES_S
        )

        # Their serials and addresses, and None after the last one.
        answered = asyncio.Queue[tuple[str, str] | None]()

        async def note(answer: bytes, ip: str) -> bool:
            try:
                header, _ = parse_message(answer)
            except library.LifxError:
                return False
            # The target is 8 bytes, and a serial its first 6.
            answered.put_nowait((header.target[:6].hex(), ip))
            return True

        async def ask_each() -> None:
            while (device := await answered.get()) is not None:
                key = self._key(*device)
                if key not in self._silent and not await self._ask_who(
                    *device, LIFX_UDP_PORT, "udp", found
                ):
                    self._silent.add(key)

        asking = asyncio.create_task(ask_each())
        try:
            await ask_the_network(question, timeout, note)
            answered.put_nowait(None)
            await asking
        finally:
            asking.cancel()
            await asyncio.wait([asking])  # until it has closed its device

    async def _scan_mdns(self, found: list[FoundT], timeout: float) -> None:
        async def ask(info: AsyncServiceInfo) -> None:
            serial = (info.decoded_properties.get("id") or "").lower()
            ip = address_of_service(info)
            if not _can_be_asked(ip):
                _LOGGER.info("LIFX %s has no address LedFx can use", info.name)
                return
            await self._ask_who(serial, ip, info.port or LIFX_UDP_PORT, "mdns", found)

        await self._mdns.search(LIFX_SERVICE, min(timeout, LIFX_MDNS_SEARCH_S), ask)

    async def _ask_who(
        self, serial: str, ip: str, port: int, method: Method, found: list[FoundT]
    ) -> bool:
        """Get the device that answered from ip, and report it, unless that was
        done. False when it doesn't say who it is."""
        if self._key(serial, ip) in self._seen:
            return True
        _LOGGER.debug("LIFX %s response from %s (serial=%s)", method, ip, serial)
        library = await load_lifx()
        try:
            device = await find_by_ip(ip=ip, port=port)
            if device is not None:
                await self._report(device, method, found)
        except (library.LifxError, OSError) as error:
            _LOGGER.debug(
                "LIFX %s: couldn't get device info for %s: %s", method, ip, error
            )
            return False
        return True

    async def _report(
        self,
        device: "LifxApiDevice[DeviceState]",
        method: Method,
        found: list[FoundT],
    ) -> None:
        """Tell on_seen of the device, unless another method already did, and
        close it: also when the scan is cancelled meanwhile."""
        try:
            key = self._key(device.serial, device.ip)
            if key in self._seen:
                return
            if self._ipv4_only and not _is_ipv4(device.ip):
                _LOGGER.info("LIFX %s has no IPv4 address", device.serial)
                return
            self._seen.add(key)
            library = await load_lifx()
            try:
                label = await device.get_label()
            except (library.LifxError, OSError):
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


def _can_be_asked(address: str) -> bool:
    """Whether it is an IP address, and not an IPv6 one that needs the name of
    the network link too, which mDNS doesn't tell."""
    try:
        ip = ip_address(address)
    except ValueError:
        return False
    return ip.version == 4 or not ip.is_link_local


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


def _device_at_its_address(devices: "DeviceManager", ip: str) -> "Device | None":
    """The device LedFx has at the address of a LIFX device. Not another LIFX
    device, which had that address before."""
    device = devices.registered_device_at(ip, IPv4Address(ip))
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
    device_id: DeviceId | None


def _has_lifx(ledfx: "LedFxCore", seen: Seen) -> bool:
    return lifx_with_serial(ledfx.devices, seen.id) is not None or (
        seen.address is not None
        and _device_at_its_address(ledfx.devices, seen.address) is not None
    )


async def _read_announcement(info: AsyncServiceInfo) -> Seen | None:
    """What a LIFX device says of itself by mDNS, without asking it for more."""
    serial = (info.decoded_properties.get("id") or "").lower()
    address = announced_address(info)
    if not re.fullmatch("[0-9a-f]{12}", serial) or address is None:
        return None
    name = f"LIFX {serial[-6:]}"
    return Seen(
        id=serial,
        name=name,
        address=address,
        to_add={"name": name, "ip_address": address},
        addresses=announced_addresses(info),
    )


def _note(ledfx: "LedFxCore", lifx: SeenLifx) -> None:
    ledfx.found.note(
        "lifx",
        Seen(
            id=lifx.serial,
            name=lifx.label,
            address=lifx.ip,
            to_add={"name": lifx.label, "ip_address": lifx.ip},
            said_its_name=True,
        ),
    )


async def _search_by_broadcast(ledfx: "LedFxCore") -> None:
    async def note(lifx: SeenLifx) -> None:
        _note(ledfx, lifx)

    # The found list logs it once, and this search repeats.
    search = LifxSearch(
        ledfx.mdns, note, ipv4_only=True, tells_twins=True, logs_unavailable=False
    )
    [scan] = await search.run(
        ("udp",), BROADCAST_SEARCH_S, ledfx.config.lifx_broadcast_address
    )
    library = await load_lifx()
    if isinstance(scan.error, (library.LifxError, OSError)):
        raise Unavailable(
            "Searching the network", str(scan.error), told=NETWORK_NOT_SEARCHED
        ) from scan.error
    if scan.error is not None:
        raise scan.error


async def _who_is_at(ledfx: "LedFxCore", address: str) -> str | None:
    library = await load_lifx()
    try:
        device = await find_by_ip(ip=address, port=LIFX_UDP_PORT)
    except (library.LifxError, OSError):
        return None
    if device is None:
        return None
    await device.close()
    return device.serial


LIFX_FINDER = Finder(
    kind="device",
    next_step="add",
    is_in_use=_has_lifx,
    announcement=Announcement(LIFX_SERVICE, _read_announcement),
    search=_search_by_broadcast,
    who_is_at=_who_is_at,
    is_followed=True,
)


async def find_lifx_devices(ledfx: "LedFxCore", found: list[FoundLIFX]) -> None:
    """Search by broadcast and mDNS, and append each device to found as soon as it
    has answered. Adds no device. Raises Unavailable when neither can search the
    network."""

    async def report(seen: SeenLifx) -> None:
        existing = lifx_with_serial(ledfx.devices, seen.serial)
        if existing is None:
            existing = _device_at_its_address(ledfx.devices, seen.ip)
        _note(ledfx, seen)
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

    scans = await LifxSearch(ledfx.mdns, report, ipv4_only=True).run(
        ("mdns", "udp"),
        BROADCAST_SEARCH_S,
        ledfx.config.lifx_broadcast_address,
    )
    errors = [scan.error for scan in scans if scan.error is not None]
    if found or len(errors) < len(scans):
        return
    library = await load_lifx()
    for error in errors:
        if not isinstance(error, (library.LifxError, OSError, Unavailable)):
            raise error  # LedFx's own fault, not the network's
    reasons = "; ".join(
        str(error.reason if isinstance(error, Unavailable) else error)
        for error in errors
    )
    raise Unavailable(
        "Searching the network", reasons, told=NETWORK_NOT_SEARCHED
    ) from errors[0]
