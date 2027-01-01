"""Opening a port that others send to, and why it can't be opened."""

import asyncio
import errno
import socket
import sys
from contextlib import suppress

from ledfx.devices.utils.shared_udp_socket import SharedUdpSocket
from ledfx.messages import Message, Told
from ledfx.trouble import TroubleCode

# An address family, and an address of it with a port.
_BindTo = tuple[int, tuple[object, ...]]
# TCP connections that wait until LedFx takes them.
_WAITING_CONNECTIONS = 32
# What the system keeps of UDP until LedFx reads it, in bytes: what most Linux systems
# give. Others give less, and lose some of 200 small packets that come at once.
_UNREAD_UDP = 212_992


async def open_udp_port(bind: str, port: int) -> socket.socket:
    """A socket on the port, for read_packet: it doesn't block. bind is an address of
    this computer, or a name of one. Raises OSError, see why_not_listening."""
    found = await _addresses_of(bind, port, socket.SOCK_DGRAM)
    # LedFx may search from it. Nothing may come between that and the opening: a
    # search that starts then has the port.
    await SharedUdpSocket.wait_for_turn(port)
    return _first_that_opens(found, socket.SOCK_DGRAM)


async def open_tcp_port(bind: str, port: int) -> socket.socket:
    """As open_udp_port, for the connections of others: it listens already."""
    found = await _addresses_of(bind, port, socket.SOCK_STREAM)
    return _first_that_opens(found, socket.SOCK_STREAM)


async def _addresses_of(bind: str, port: int, kind: socket.SocketKind) -> list[_BindTo]:
    loop = asyncio.get_running_loop()
    found = await loop.getaddrinfo(bind, port, type=kind)
    return [(family, address) for family, _, _, _, address in found]


def _first_that_opens(
    addresses: list[_BindTo], kind: socket.SocketKind
) -> socket.socket:
    """Raises OSError."""
    # A name such as localhost can have an IPv6 address that can't be used.
    *others, last = addresses
    for family, address in others:
        with suppress(OSError):
            return _socket_on(family, kind, address)
    return _socket_on(last[0], kind, last[1])


def _socket_on(
    family: int, kind: socket.SocketKind, address: tuple[object, ...]
) -> socket.socket:
    sock = socket.socket(family, kind)
    try:
        sock.setblocking(False)
        if kind == socket.SOCK_STREAM and sys.platform != "win32":
            # Else the port stays taken for a minute after LedFx hung up on somebody.
            # On Windows it doesn't, and this would let two programs have it.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if kind == socket.SOCK_DGRAM:
            has = sock.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
            if has < _UNREAD_UDP:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, _UNREAD_UDP)
        sock.bind(address)
        if kind == socket.SOCK_STREAM:
            sock.listen(_WAITING_CONNECTIONS)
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
