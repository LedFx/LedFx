"""The hubs that LedFx has: the bridges and servers that its devices are behind.
How config.json has them is in ledfx.configuration.hubs."""

import ipaddress
from ipaddress import IPv4Address
from typing import TYPE_CHECKING

from ledfx.configuration.models import HubEntry, HubType
from ledfx.loop_thread import assert_loop_thread
from ledfx.utils import is_own_address

if TYPE_CHECKING:
    from ledfx.core import LedFxCore


class HubManager:
    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx

    def at(self, hub_type: HubType, address: IPv4Address, port: int) -> list[HubEntry]:
        """The hubs of this type at an address and port, where a bridge or server
        was found, say. LedFx can have two logins at one bridge: those are two
        hubs. One that is stored by its host name is there when a device behind
        it has looked the name up. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        # Its addresses are all one place.
        is_here = _is_here(str(address))
        return [
            hub
            for hub in self._ledfx.config.hubs
            if hub.type == hub_type
            and hub.port == port
            and any(
                place == str(address) or (is_here and _is_here(place))
                for place in self._places(hub)
            )
        ]

    def _places(self, hub: HubEntry) -> set[str]:
        """What it is stored by, and what its devices looked that up as."""
        devices = self._ledfx.devices
        behind = [
            devices.get(entry.id)
            for entry in self._ledfx.config.devices
            if entry.hub_id == hub.id
        ]
        return {hub.address} | {
            str(address)
            for device in behind
            if device is not None
            for address in devices.destinations_of(device)
        }


def _is_here(host: str) -> bool:
    """Whether host is this computer: by localhost, a loopback address, or an address
    that it has in a network."""
    if host == "localhost":
        return True
    try:
        is_loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:  # a name
        return False
    return is_loopback or is_own_address(host)
