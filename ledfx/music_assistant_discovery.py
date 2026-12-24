"""Finding Music Assistant servers by mDNS. A search adds nothing."""

import re
from dataclasses import dataclass
from typing import Literal

from zeroconf.asyncio import AsyncServiceInfo

from ledfx.mdns import Mdns, address_of_service, name_of_service

MUSIC_ASSISTANT_SERVICE = "_mass._tcp.local."
# How long v2 listens.
MUSIC_ASSISTANT_SEARCH_S = 3.0
# What a server uses that does not say otherwise.
DEFAULT_PORT = 8095
NAME = "Music Assistant"
# With the host name of its computer, which is an id in a container.
_NAME_OF_ITS_OWN = re.compile(r"Music Assistant \([\w-]+\)")


@dataclass(frozen=True)
class FoundMusicAssistant:
    """A Music Assistant server on the network. To use it, create an integration of
    type music_assistant with this address as its ip_address, this port, and an access
    token."""

    found: Literal["music_assistant"]
    # The one that people gave it, or else "Music Assistant".
    name: str
    # Its IP address, or its host name when it gave no address.
    address: str
    port: int


def _name_of(info: AsyncServiceInfo) -> str:
    """The name that people gave it, or else what it is."""
    name = name_of_service(info, MUSIC_ASSISTANT_SERVICE, "name")
    its_id = info.name.removesuffix(f".{MUSIC_ASSISTANT_SERVICE}")
    return NAME if name == its_id or _NAME_OF_ITS_OWN.fullmatch(name) else name


async def find_music_assistant(
    mdns: Mdns, found: list[FoundMusicAssistant], seconds: float
) -> None:
    """Search for this many seconds, and append each server to found as soon as it has
    answered. Raises Unavailable when the network can't be searched."""

    async def report(info: AsyncServiceInfo) -> None:
        found.append(
            FoundMusicAssistant(
                found="music_assistant",
                name=_name_of(info),
                address=address_of_service(info),
                port=info.port or DEFAULT_PORT,
            )
        )

    await mdns.search(MUSIC_ASSISTANT_SERVICE, seconds, report)
