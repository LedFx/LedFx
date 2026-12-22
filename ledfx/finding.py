"""How LedFx finds the devices of a type by itself. A device class says so in
FINDER; the found list (ledfx.found), the schemas and the searches read it."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Literal

from zeroconf.asyncio import AsyncServiceInfo

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

# What comes next for something that was found: add it as it is, pair with it by
# its button, or choose among the devices behind it.
NextStep = Literal["add", "pair", "choose"]
FoundKind = Literal["device", "hub"]


@dataclass(frozen=True)
class Seen:
    """One thing that answered, or that announced itself. What it says of itself
    is anybody's text: the found list shortens it."""

    # What tells it from the others of its type, also at another address.
    id: str
    name: str
    # Its IP address, or None for one without: a Launchpad.
    address: str | None
    # What adding it takes: a device's config, or a hub's address and port. With
    # a name, the found list puts one there that isn't in use.
    to_add: Mapping[str, str | int]
    # Whether it was asked for its name. An announcement may tell only a worse one.
    said_its_name: bool = False
    # Of a hub that says it: how many devices it has.
    device_count: int | None = None


@dataclass(frozen=True)
class Announcement:
    """How devices of a type announce themselves by mDNS."""

    service_type: str
    # Reads one, without contacting the device: anybody can announce anything.
    # None for one that LedFx can't use.
    read: Callable[[AsyncServiceInfo], Awaitable[Seen | None]]


@dataclass(frozen=True)
class Finder:
    """How LedFx finds the devices of a type, and what people do then."""

    kind: FoundKind
    next_step: NextStep
    # Whether LedFx has it already, also at another address.
    is_in_use: Callable[["LedFxCore", Seen], bool]
    announcement: Announcement | None = None
    # A search that asks, for what mDNS doesn't tell. It notes all it finds in
    # the found list (FoundList.note). Raises Unavailable when it can't ask.
    search: Callable[["LedFxCore"], Awaitable[None]] | None = None
    # What people have to turn on before LedFx can find it.
    has_to_be_on: str | None = None


def has_device(ledfx: "LedFxCore", type_id: str, seen: Seen) -> bool:
    """Whether LedFx has that very device (DeviceEntry.hardware_id), or else one
    where it is."""
    return any(
        device.type == type_id and device.hardware_id == seen.id
        for device in ledfx.devices.values()
    ) or has_device_at(ledfx, seen)


def has_device_at(ledfx: "LedFxCore", seen: Seen) -> bool:
    """Whether LedFx has a device at its address, or under its host name."""
    if seen.address is None:
        return False
    hosts = {seen.address, seen.to_add.get("ip_address")}
    try:
        address = IPv4Address(seen.address)
    except ValueError:  # its host name
        return any(ledfx.devices.registered_device_at(host) for host in hosts)
    return any(ledfx.devices.registered_device_at(host, address) for host in hosts)
