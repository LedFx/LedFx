"""Finding what an MQTT integration can connect to, by mDNS: MQTT brokers, and
Home Assistant, which usually has one. A search adds nothing."""

import asyncio
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from zeroconf.asyncio import AsyncServiceInfo

from ledfx.mdns_manager import address_of_service, name_of_service, search_network

BROKER_SERVICE = "_mqtt._tcp.local."
HOME_ASSISTANT_SERVICE = "_home-assistant._tcp.local."
# How long v2 listens.
MQTT_SEARCH_S = 3.0
# What a broker uses that does not say otherwise.
DEFAULT_BROKER_PORT = 1883


@dataclass(frozen=True)
class FoundBroker:
    """An MQTT broker on the network. To use it, create an integration with
    this address as its ip_address, and this port."""

    found: Literal["broker"]
    name: str
    # Its IP address, or its host name when it gave no address.
    address: str
    port: int


@dataclass(frozen=True)
class FoundHomeAssistant:
    """A Home Assistant on the network. It does not say which MQTT broker it
    uses: that is often one on the same address, at port 1883."""

    found: Literal["home_assistant"]
    # The name of the home, as set in Home Assistant.
    name: str
    # Its IP address, or its host name when it gave no address.
    address: str
    # Where a browser at home opens it, or None when it does not say.
    url: str | None


async def find_mqtt(
    found: list[FoundBroker | FoundHomeAssistant], seconds: float
) -> None:
    """Search for this many seconds, and append each broker and each Home
    Assistant to found as soon as it has answered. Raises Unavailable when the
    network can't be searched."""

    async def report_broker(info: AsyncServiceInfo) -> None:
        found.append(
            FoundBroker(
                found="broker",
                name=name_of_service(info, BROKER_SERVICE, "name"),
                address=address_of_service(info),
                port=info.port or DEFAULT_BROKER_PORT,
            )
        )

    async def report_home_assistant(info: AsyncServiceInfo) -> None:
        found.append(
            FoundHomeAssistant(
                found="home_assistant",
                name=name_of_service(info, HOME_ASSISTANT_SERVICE, "location_name"),
                address=address_of_service(info),
                url=_web_address(info.decoded_properties.get("internal_url")),
            )
        )

    # return_exceptions: both have ended, and closed their sockets, when this
    # does, also when one of them fails or this is cancelled.
    for error in await asyncio.gather(
        search_network(BROKER_SERVICE, seconds, report_broker),
        search_network(HOME_ASSISTANT_SERVICE, seconds, report_home_assistant),
        return_exceptions=True,
    ):
        if error is not None:
            raise error


def _web_address(url: str | None) -> str | None:
    """url, or None when a client should not offer it as a link: anything on
    the network can announce one. Not one with a login, which can look like the
    name of another site: http://home.example@192.0.2.9/."""
    if not url or not url.isprintable():
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    return None if "@" in parts.netloc else url
