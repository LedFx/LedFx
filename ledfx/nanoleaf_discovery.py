"""Finding Nanoleaf controllers on the network, by mDNS."""

from zeroconf.asyncio import AsyncServiceInfo

from ledfx.devices.addresses import normalise_host
from ledfx.finding import (
    Announcement,
    Finder,
    Seen,
    announced_addresses,
    has_device,
)

NANOLEAF_SERVICE = "_nanoleafapi._tcp.local."
API_PORT = 16021


def _host_name(info: AsyncServiceInfo) -> str | None:
    """None for one that LedFx can't use. Only compared: LedFx may have the
    controller by it."""
    try:
        return normalise_host(info.server) if info.server else None
    except ValueError:
        return None


async def _read_announcement(info: AsyncServiceInfo) -> Seen | None:
    """Its name, such as "Canvas ADF9", is printed on the controller, and people
    can't change it. The controller's own answers have it too
    (NanoleafInfo.name)."""
    addresses = announced_addresses(info)
    if not addresses:
        return None
    address = addresses[0]
    name = info.name.removesuffix(f".{NANOLEAF_SERVICE}")
    return Seen(
        id=name,
        name=name,
        address=address,
        to_add={
            "name": name,
            "ip_address": address,
            "port": info.port or API_PORT,
        },
        addresses=addresses,
        host_name=_host_name(info),
    )


NANOLEAF_FINDER = Finder(
    kind="device",
    next_step="pair",
    is_in_use=lambda ledfx, seen: has_device(ledfx, "nanoleaf", seen),
    announcement=Announcement(NANOLEAF_SERVICE, _read_announcement),
)
