"""A device's address: the host the user configures (Host), and the IP
address a lookup turns it into (IPv4Address).

LedFx sends to IPv4 addresses only: Host refuses an IPv6 address, and a
lookup asks for IPv4 answers. Devices carry IPv4Address values, and
ledfx-senders takes them as they are. A library that takes an address as
text (the WLED and Nanoleaf HTTP clients, xled, flux_led, lifxlan) gets it
through address_text, at the call into the library.
"""

import asyncio
import re
import socket
from ipaddress import IPv4Address, IPv6Address
from typing import Annotated

from pydantic import AfterValidator, BeforeValidator

from ledfx.configuration.fields import IP_ADDRESS_NOT_VALID, X_V2, JsonExtra
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.messages import BadValue, Message, Sentence
from ledfx.utilities.security_utils import host_for_people, url_for_log

# Seconds a lookup may take before the device counts as not ready.
LOOKUP_TIMEOUT_S = 3.0

# One label of a host name (RFC 1123), lower case: letters, digits and
# hyphens, not starting or ending with a hyphen. Underscores are allowed
# too, as resolvers and DHCP-assigned names use them.
_HOST_LABEL = re.compile(r"[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?")
_MAX_HOST_NAME_LENGTH = 253


def normalise_host(text: str) -> str:
    """text as a host: an IPv4 address in its standard form, or a host
    name in lower case without its trailing dot. Raises ValueError for
    anything else (an IPv6 address, a URL, a port, a malformed address)."""
    try:
        return str(IPv4Address(text))
    except ValueError:
        pass
    if is_ipv6_address(text):
        raise BadValue(
            Message(
                "address_is_ipv6",
                "'{address}' is an IPv6 address: LedFx sends to IPv4 addresses only",
                address=url_for_log(text),
            ),
            v1_text=f"{text!r} is an IPv6 address: LedFx sends to IPv4 addresses only",
        )
    name = text.removesuffix(".").lower()
    labels = name.split(".")
    if len(name) > _MAX_HOST_NAME_LENGTH or not all(
        _HOST_LABEL.fullmatch(label) for label in labels
    ):
        raise BadValue(
            Message(
                "address_not_valid",
                "'{address}' is not an IP address or a host name",
                address=url_for_log(text),
            ),
            v1_text=f"{text!r} is not an IP address or a host name",
        )
    if labels[-1].isdigit():
        # All digits at the end: a malformed IP address, not a name.
        raise BadValue(
            IP_ADDRESS_NOT_VALID(address=text),
            v1_text=f"{text!r} is not a valid IP address",
        )
    return name


def is_ipv6_address(text: str) -> bool:
    try:
        IPv6Address(text)
    except ValueError:
        return False
    return True


_BROWSER_SCHEME = re.compile("^https?://", re.IGNORECASE)


def host_as_typed(typed: object) -> object:
    """typed without what is copied along with an address: spaces around it, and the
    "http://" and "/" of a browser. One with a login stays as it is, for
    normalise_host to refuse without repeating the login."""
    if not isinstance(typed, str) or "@" in typed:
        return typed
    return _BROWSER_SCHEME.sub("", typed.strip(), count=1).removesuffix("/")


# A host as the user configures it, normalised by normalise_host. In the
# stored config and the JSON schema it is a plain string, which in v2's schema
# is not empty.
Host = Annotated[
    str, AfterValidator(normalise_host), JsonExtra({X_V2: {"minLength": 1}})
]


def empty_text_as_no_host(value: object) -> object:
    """value, or None for "": a form sends an empty address field as ""."""
    return None if value == "" else value


# A host that may be left out. An empty field means none.
OptionalHost = Annotated[
    Annotated[str, AfterValidator(normalise_host)] | None,
    BeforeValidator(empty_text_as_no_host),
]


ADDRESS_NOT_FOUND = Sentence(
    "address_not_found", "{address} was not found in the network."
)

ADDRESS_NOT_USABLE = Message("address_not_usable", "LedFx can't use this address.")


def address_not_found(host: str) -> Message:
    """That nothing in the network has this name. Not every caller has checked it, so
    it is named only as people may read it."""
    shown = host_for_people(host)
    if shown is None:
        return ADDRESS_NOT_USABLE
    return ADDRESS_NOT_FOUND(address=shown)


async def look_up(host: Host, timeout: float = LOOKUP_TIMEOUT_S) -> IPv4Address:
    """The address host names: host itself if it is an IPv4 address, or
    else the first IPv4 address it resolves to. Raises OutputNotReady if it
    does not resolve within timeout seconds. Loop only.

    A lookup that times out stops waiting, but it goes on until the system
    resolver gives up by itself (its own timeouts and retries: tens of
    seconds at worst). LedFx's loop (LedFxLoop) runs it on a thread that the
    exit doesn't wait for, and the next look_up of the same host joins it."""
    try:
        return IPv4Address(host)
    except ValueError:
        pass
    loop = asyncio.get_running_loop()
    try:
        async with asyncio.timeout(timeout):
            answers = await loop.getaddrinfo(
                host, None, family=socket.AF_INET, type=socket.SOCK_DGRAM
            )
    except TimeoutError as error:
        told = address_not_found(host)
        raise OutputNotReady(
            f"{url_for_log(host)} did not resolve within {timeout} s", told=told
        ) from error
    except OSError as error:
        told = address_not_found(host)
        raise OutputNotReady(
            f"{url_for_log(host)} did not resolve: {error}", told=told
        ) from error
    first_address = answers[0][4][0]
    return IPv4Address(first_address)


def address_text(address: IPv4Address) -> str:
    """address as the text a library takes it as."""
    return str(address)
