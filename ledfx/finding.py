"""How LedFx finds the devices of a type by itself. A device class says so in
FINDER; the found list (ledfx.found), the schemas and the searches read it."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Literal

from zeroconf import IPVersion
from zeroconf.asyncio import AsyncServiceInfo

from ledfx.messages import Message
from ledfx.utils import is_this_computer, own_networks

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.devices import Device

# What comes next for something that was found: add it as it is, pair with it by
# its button, choose among the devices behind it, or give the device that LedFx has
# for it its new address.
NextStep = Literal["add", "pair", "choose", "change_address"]
FoundKind = Literal["device", "hub"]
NETWORK_NOT_SEARCHED = Message(
    "network_not_searched",
    "LedFx can't search the network right now. See the log for details.",
)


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
    # All the addresses it announced. A light can have one by cable and one by Wi-Fi.
    addresses: tuple[str, ...] = ()
    # The host name it announced: LedFx may have it by that.
    host_name: str | None = None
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
    # Gets each one, at every search again, also of what LedFx has. Loop only.
    heard: Callable[["LedFxCore", AsyncServiceInfo], None] | None = None


@dataclass(frozen=True)
class Finder:
    """How LedFx finds the devices of a type, and what people do then."""

    kind: FoundKind
    next_step: NextStep
    # Whether LedFx has it already, also at another address.
    is_in_use: Callable[["LedFxCore", Seen], bool]
    announcement: Announcement | None = None
    # Whether it runs on LedFx's own computer, as OpenRGB does. All else that has
    # this computer's address is LedFx itself, or not there.
    is_on_this_computer: bool = False
    # Not so for that, and for what is attached.
    needs_the_network: bool = True
    # A search that asks, for what mDNS doesn't tell. It notes all it finds in
    # the found list (FoundList.note). Raises Unavailable when it can't ask.
    search: Callable[["LedFxCore"], Awaitable[None]] | None = None
    # Asks one address what identifies the light there (Seen.id). None when nobody
    # answers. For a type without it, LedFx searches once more instead.
    who_is_at: Callable[["LedFxCore", str], Awaitable[str | None]] | None = None
    # Whether LedFx itself gives a device the new address of its light (Seen.id).
    # Not for a type that LedFx sends a login to, as anybody can claim to be that
    # light, and not where two lights can have one id.
    is_followed: bool = False
    # Whether a search waits while a device of this type that LedFx has is connecting:
    # it could take the answer that the device waits for, or keep it waiting.
    lets_devices_connect_first: bool = False
    # What people have to turn on before LedFx can find it.
    has_to_be_on: str | None = None

    @property
    def only_a_search_tells(self) -> bool:
        """Whether LedFx doesn't notice which light it is connected to, so that only
        the answers to a search tell."""
        return self.is_followed and self.announcement is None


def can_be_a_device(address: str) -> bool:
    """Whether something else in this network can have this address, whatever an
    announcement says. Not one on the internet, this computer's own, or one that
    stands for nobody or everybody. An address of 169.254.x.x, which a device
    takes when it gets none, only where this computer has one too."""
    try:
        ip = IPv4Address(address)
    except ValueError:
        return False
    if ip.is_unspecified or ip.is_multicast or ip.is_reserved or is_this_computer(ip):
        return False  # 255.255.255.255 is a reserved one
    networks = own_networks()
    # The first and the last stand for the network and for everybody in it.
    if any(
        ip in (own.network.network_address, own.network.broadcast_address)
        for own in networks
    ):
        return False
    if any(ip in own.network for own in networks):
        return True
    return not ip.is_global and not ip.is_link_local


def announced_addresses(info: AsyncServiceInfo) -> tuple[str, ...]:
    """The addresses in an announcement that a device can have."""
    return tuple(filter(can_be_a_device, info.parsed_addresses(IPVersion.V4Only)))


def announced_address(info: AsyncServiceInfo) -> str | None:
    """The first of them, if any."""
    return next(iter(announced_addresses(info)), None)


def _hardware_id_of(device: "Device") -> str | None:
    # A LIFX device has it in its config, where v1 shows it.
    return device.hardware_id or getattr(device.config, "serial", None)


def devices_for(ledfx: "LedFxCore", type_id: str, hardware_id: str) -> "list[Device]":
    """The devices LedFx has for that very light, wherever it is. More than one when
    somebody added it twice."""
    return [
        device
        for device in ledfx.devices.values()
        if device.type == type_id and _hardware_id_of(device) == hardware_id
    ]


def is_at(device: "Device", seen: Seen) -> bool:
    """Whether LedFx has the device at one of these addresses, or by that name."""
    places = {seen.address, seen.host_name, *seen.addresses} - {None}
    destination = getattr(device, "destination", None)
    return (
        getattr(device.config, "ip_address", None) in places
        or str(destination) in places
    )


def has_device(ledfx: "LedFxCore", type_id: str, seen: Seen) -> bool:
    """Whether LedFx has that very device, or else one where it is."""
    return bool(devices_for(ledfx, type_id, seen.id)) or has_device_at(ledfx, seen)


def moved_devices(ledfx: "LedFxCore", type_id: str, seen: Seen) -> "list[Device]":
    """The devices LedFx has for that very light, all at one other address. The light
    may still answer there too. None of them when they have different addresses: LedFx
    can't tell which of them moved."""
    if seen.address is None:
        return []
    devices = devices_for(ledfx, type_id, seen.id)
    addresses = {getattr(device.config, "ip_address", None) for device in devices}
    if len(addresses) != 1 or any(is_at(device, seen) for device in devices):
        return []
    # Two lights can swap their addresses. Else what LedFx has there is this light,
    # added as another type.
    if any(
        is_at(other, seen) and _hardware_id_of(other) is None
        for other in ledfx.devices.values()
    ):
        return []
    return devices


def learn_hardware_id(ledfx: "LedFxCore", type_id: str, seen: Seen) -> None:
    """For a type that doesn't say who it is when LedFx connects to it, only when
    it is searched for: the device LedFx has at its address is this one, and so is
    a second one there. Not when LedFx has it elsewhere, and it only got the address of
    another one."""
    if seen.address is None:
        return
    if any(not is_at(device, seen) for device in devices_for(ledfx, type_id, seen.id)):
        return
    for device in ledfx.devices.devices_at(seen.address, IPv4Address(seen.address)):
        if device.type == type_id and device.hardware_id is None:
            device.store_hardware_id(seen.id)


def has_device_at(ledfx: "LedFxCore", seen: Seen) -> bool:
    """Whether LedFx has a device at one of its addresses, or under its host name."""
    if seen.address is None:
        return False
    return any(
        ledfx.devices.registered_device_at(host, IPv4Address(address))
        for address in {seen.address, *seen.addresses}
        for host in (address, seen.host_name)
    )
