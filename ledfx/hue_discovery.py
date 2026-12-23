"""Finding Hue bridges on the network, by mDNS."""

import re
from ipaddress import IPv4Address
from typing import TYPE_CHECKING

from zeroconf import IPVersion
from zeroconf.asyncio import AsyncServiceInfo

from ledfx.finding import (
    Announcement,
    Finder,
    Seen,
    announced_address,
    can_be_a_device,
    has_device_at,
)

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

HUE_SERVICE = "_hue._tcp.local."
HTTPS_PORT = 443
# The round bridge of 2012, which has no entertainment areas.
FIRST_BRIDGE_MODEL = "BSB001"


def bridge_id_of(info: AsyncServiceInfo) -> str | None:
    """The bridge id that an announcement gives, as 16 lower-case hexadecimal
    digits. Anybody can announce any id: only the bridge's certificate proves
    it. None when it gives none."""
    bridge_id = (info.decoded_properties.get("bridgeid") or "").lower()
    if re.fullmatch("[0-9a-f]{12}", bridge_id):  # as the MAC address it is made of
        bridge_id = f"{bridge_id[:6]}fffe{bridge_id[6:]}"
    return bridge_id if re.fullmatch("[0-9a-f]{16}", bridge_id) else None


async def _read_announcement(info: AsyncServiceInfo) -> Seen | None:
    bridge_id = bridge_id_of(info)
    address = announced_address(info)
    if bridge_id is None or address is None:
        return None
    if info.decoded_properties.get("modelid") == FIRST_BRIDGE_MODEL:
        return None
    return Seen(
        id=bridge_id,
        name=info.name.removesuffix(f".{HUE_SERVICE}"),
        address=address,
        to_add={"address": address, "port": info.port or HTTPS_PORT},
    )


def _has_bridge(ledfx: "LedFxCore", seen: Seen) -> bool:
    """One that LedFx has at another address is offered: LedFx follows it there, but
    if it can't tell that it is the same one, people have to pair again."""
    if seen.address is None:
        return False
    hubs = ledfx.hubs.at("hue", IPv4Address(seen.address), HTTPS_PORT)
    if not hubs:
        return has_device_at(ledfx, seen)
    # None before LedFx has reached the bridge of a hub, which may be this one.
    return any(hub.bridge_id in (None, seen.id) for hub in hubs)


def _tell_hubs(ledfx: "LedFxCore", info: AsyncServiceInfo) -> None:
    """A bridge that LedFx has may have another address by now."""
    bridge_id = bridge_id_of(info)
    if bridge_id is not None:
        announced = info.parsed_addresses(IPVersion.V4Only)
        addresses = [IPv4Address(each) for each in announced if can_be_a_device(each)]
        ledfx.hubs.bridge_announced(bridge_id, addresses)


HUE_FINDER = Finder(
    kind="hub",
    next_step="pair",
    is_in_use=_has_bridge,
    announcement=Announcement(HUE_SERVICE, _read_announcement, heard=_tell_hubs),
)
