"""Finding Sendspin servers on the network, by mDNS. A search adds none."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from zeroconf.asyncio import AsyncServiceInfo

from ledfx.mdns import Mdns, address_of_service, name_of_service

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
    mdns: Mdns,
    servers: "SendspinServers",
    found: list[FoundSendspinServer],
    seconds: float,
) -> None:
    """Search for this many seconds, and append each server to found as soon as
    it has answered. Raises Unavailable when the network can't be searched."""

    async def report(info: AsyncServiceInfo) -> None:
        address = address_of_service(info)
        port = info.port or DEFAULT_PORT
        path = info.decoded_properties.get("path") or DEFAULT_PATH
        host = f"[{address}]" if ":" in address else address  # an IPv6 address
        server_url = f"ws://{host}:{port}/{path.removeprefix('/')}"
        found.append(
            FoundSendspinServer(
                # The instance name of newer servers is a key.
                name=name_of_service(info, SENDSPIN_SERVICE, "name"),
                address=address,
                port=port,
                server_url=server_url,
                server_id=servers.id_of_url(server_url),
            )
        )

    await mdns.search(SENDSPIN_SERVICE, seconds, report)
