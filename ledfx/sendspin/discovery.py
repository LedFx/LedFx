"""Finding Sendspin servers on the network, by mDNS. A search adds none."""

import unicodedata
from dataclasses import dataclass
from ipaddress import ip_address
from typing import TYPE_CHECKING

from zeroconf.asyncio import AsyncServiceInfo

from ledfx.mdns_manager import search_network

if TYPE_CHECKING:
    from ledfx.sendspin_servers import SendspinServers

# What servers announce, for clients to find them. "_sendspin._tcp.local." is
# what clients announce, for servers that connect to them.
SENDSPIN_SERVICE = "_sendspin-server._tcp.local."
# How long v2 listens, and v1 when the request does not say.
SENDSPIN_SEARCH_S = 3.0
# What a server uses that does not say otherwise.
DEFAULT_PORT = 8927
DEFAULT_PATH = "/sendspin"
# What v2 accepts as the name of a server to add.
MAX_NAME_LENGTH = 128


@dataclass(frozen=True)
class FoundSendspinServer:
    """A Sendspin server on the network. To add it, create a Sendspin server
    with this name and server_url."""

    name: str
    # Its IP address, or its host name when it gave no address.
    address: str
    port: int
    server_url: str
    # The server LedFx had with that server_url when this one was found.
    server_id: str | None


async def find_sendspin_servers(
    servers: "SendspinServers", found: list[FoundSendspinServer], seconds: float
) -> None:
    """Search for this many seconds, and append each server to found as soon as
    it has answered. Raises Unavailable when the network can't be searched."""

    async def report(info: AsyncServiceInfo) -> None:
        address = _address_of(info)
        port = info.port or DEFAULT_PORT
        path = info.decoded_properties.get("path") or DEFAULT_PATH
        host = f"[{address}]" if ":" in address else address  # an IPv6 address
        server_url = f"ws://{host}:{port}/{path.removeprefix('/')}"
        found.append(
            FoundSendspinServer(
                name=_name_to_show(info),
                address=address,
                port=port,
                server_url=server_url,
                server_id=servers.id_of_url(server_url),
            )
        )

    await search_network(SENDSPIN_SERVICE, seconds, report)


def _address_of(info: AsyncServiceInfo) -> str:
    """The first address that is good outside the server's own network link, or
    its first one, or its host name when it gave none."""
    addresses = info.parsed_addresses()
    for address in addresses:
        ip = ip_address(address)
        if not ip.is_link_local and not ip.is_unspecified:
            return address
    return addresses[0] if addresses else str(info.server).rstrip(".")


def _name_to_show(info: AsyncServiceInfo) -> str:
    """The name a server gives itself in its TXT record, or its mDNS instance
    name when it sends none that can be shown. The instance name of newer
    servers is a key. zeroconf puts "\ufffd" where the bytes sent aren't
    UTF-8."""
    name = (info.decoded_properties.get("name") or "").strip()
    unusable = "\ufffd" in name or any(unicodedata.category(c) == "Cc" for c in name)
    if not name or unusable:
        return info.name.removesuffix(f".{SENDSPIN_SERVICE}").strip(".")
    return name[:MAX_NAME_LENGTH].strip()
