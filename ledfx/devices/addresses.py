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
from concurrent.futures import Executor
from ipaddress import IPv4Address, IPv6Address
from typing import Annotated

from pydantic import AfterValidator, BeforeValidator

from ledfx.configuration.fields import X_V2, JsonExtra
from ledfx.devices.output_supervisor import OutputNotReady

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
        raise ValueError(
            f"{text!r} is an IPv6 address: LedFx sends to IPv4 addresses only"
        )
    name = text.removesuffix(".").lower()
    labels = name.split(".")
    if len(name) > _MAX_HOST_NAME_LENGTH or not all(
        _HOST_LABEL.fullmatch(label) for label in labels
    ):
        raise ValueError(f"{text!r} is not an IP address or a host name")
    if labels[-1].isdigit():
        # All digits at the end: a malformed IP address, not a name.
        raise ValueError(f"{text!r} is not a valid IP address")
    return name


def is_ipv6_address(text: str) -> bool:
    try:
        IPv6Address(text)
    except ValueError:
        return False
    return True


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


async def look_up(
    host: Host, executor: Executor | None, timeout: float = LOOKUP_TIMEOUT_S
) -> IPv4Address:
    """The address host names: host itself if it is an IPv4 address, or
    else the first IPv4 address it resolves to, looked up in executor
    (the core's thread_executor). Raises OutputNotReady if it does not
    resolve within timeout seconds. Loop only.

    A lookup that times out stops waiting, but its call keeps one of the
    executor's threads until the system resolver gives up by itself (its
    own timeouts and retries: tens of seconds at worst). The executor's
    fixed number of threads bounds how many such calls can run at once;
    work after them waits for a free thread."""
    try:
        return IPv4Address(host)
    except ValueError:
        pass
    loop = asyncio.get_running_loop()
    try:
        async with asyncio.timeout(timeout):
            answers = await loop.run_in_executor(
                executor,
                socket.getaddrinfo,
                host,
                None,
                socket.AF_INET,
                socket.SOCK_DGRAM,
            )
    except TimeoutError as error:
        raise OutputNotReady(
            f"{host} did not resolve within {timeout} s",
            told="Its address could not be found",
        ) from error
    except OSError as error:
        raise OutputNotReady(
            f"{host} did not resolve: {error}", told="Its address could not be found"
        ) from error
    first_address = answers[0][4][0]
    return IPv4Address(first_address)


def address_text(address: IPv4Address) -> str:
    """address as the text a library takes it as."""
    return str(address)
