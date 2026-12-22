"""Finding Hue bridges on the network, by mDNS."""

import re

from zeroconf import IPVersion
from zeroconf.asyncio import AsyncServiceInfo

from ledfx.finding import Announcement, Finder, Seen, has_device_at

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
    addresses = info.parsed_addresses(IPVersion.V4Only)
    if bridge_id is None or not addresses:
        return None
    if info.decoded_properties.get("modelid") == FIRST_BRIDGE_MODEL:
        return None
    return Seen(
        id=bridge_id,
        name=info.name.removesuffix(f".{HUE_SERVICE}"),
        address=addresses[0],
        to_add={"address": addresses[0], "port": info.port or HTTPS_PORT},
    )


HUE_FINDER = Finder(
    kind="hub",
    next_step="pair",
    is_in_use=has_device_at,
    announcement=Announcement(HUE_SERVICE, _read_announcement),
)
