"""Opening a port that others send to, and why it can't be opened."""

import asyncio
import errno
import socket
from contextlib import suppress

from ledfx.devices.utils.shared_udp_socket import SharedUdpSocket
from ledfx.messages import Message, Told
from ledfx.trouble import TroubleCode

# An address family, and an address of it with a port.
_BindTo = tuple[int, tuple[object, ...]]


async def open_udp_port(bind: str, port: int) -> socket.socket:
    """A socket on the port, for read_packet: it doesn't block. bind is an address of
    this computer, or a name of one. Raises OSError, see why_not_listening."""
    found = await asyncio.get_running_loop().getaddrinfo(
        bind, port, type=socket.SOCK_DGRAM
    )
    # LedFx may search from it. Nothing may come between that and the opening: a
    # search that starts then has the port.
    await SharedUdpSocket.wait_for_turn(port)
    return _first_that_opens([(family, address) for family, _, _, _, address in found])


def _first_that_opens(addresses: list[_BindTo]) -> socket.socket:
    """Raises OSError."""
    # A name such as localhost can have an IPv6 address that can't be used.
    *others, last = addresses
    for family, address in others:
        with suppress(OSError):
            return _socket_on(family, address)
    return _socket_on(*last)


def _socket_on(family: int, address: tuple[object, ...]) -> socket.socket:
    sock = socket.socket(family, socket.SOCK_DGRAM)
    try:
        sock.setblocking(False)
        sock.bind(address)
    except OSError:
        sock.close()
        raise
    return sock


def why_not_listening(error: OSError, bind: str, port: int) -> tuple[TroubleCode, Told]:
    """What to tell people when the port could not be opened."""
    if error.errno == errno.EADDRINUSE:
        return TroubleCode.IN_USE, Message(
            "port_in_use", "Another program is using port {port}.", port=port
        )
    if error.errno == errno.EADDRNOTAVAIL or isinstance(error, socket.gaierror):
        return TroubleCode.SETTINGS, Message(
            "address_not_of_this_computer",
            "{address} isn't one of this computer's addresses.",
            address=bind,
        )
    return TroubleCode.LOCAL, Message(
        "port_not_opened", "LedFx could not listen on port {port}.", port=port
    )
