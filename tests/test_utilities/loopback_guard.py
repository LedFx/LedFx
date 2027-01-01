"""Keeps the tests' network traffic on this machine.

On a developer's network a search for devices finds real lights, and LedFx
would add them and send to them. So a process under the guard is refused
anything that would leave it: a packet or a connection to an address that is
not loopback, a multicast group joined on another interface, and a DNS lookup.
It does not hear the network's multicast either: LedFx would look up a light
that announces itself. LedFx survives most refusals, as it survives a missing
network, so each one is also recorded, and tests/conftest.py fails the test
that was running.

It sees what goes through Python's socket module and asyncio. Extension
modules that open their own sockets (led_protocols) are not covered.
"""

import ctypes
import errno
import socket
import struct
import sys
from collections.abc import Callable, Iterable
from ipaddress import IPv4Address, IPv6Address, ip_address

from typing_extensions import Buffer

from tests.test_utilities import refusals

_INTERNET = (socket.AF_INET, socket.AF_INET6)
_LOOKUPS = ("socket.getaddrinfo", "socket.gethostbyname")
_REVERSE_LOOKUPS = ("socket.gethostbyaddr", "socket.getnameinfo")
_LOCAL_NAMES = ("", "localhost", "ip6-localhost")
_IP_MULTICAST_ALL = 49  # Linux's; the socket module does not name it

# What a socket takes as an address.
Address = Buffer | str | tuple[object, ...]


class LeavesThisMachine(PermissionError):
    """The guard refused traffic to another machine."""


def install() -> None:
    """Guard this process from now on. It cannot be undone."""
    sys.addaudithook(_check_event)
    # No audit event tells of these.
    _replace("send", _checked_send)
    _replace("sendall", _checked_sendall)
    _replace("setsockopt", _checked_setsockopt)
    # These look a name up before their audit event.
    _replace("bind", _checked_bind)
    _replace("connect", _checked_connect)
    _replace("connect_ex", _checked_connect_ex)
    _replace("sendto", _checked_sendto)
    # LedFx asks for its own machine's name and address, which can take a DNS
    # lookup.
    socket.getfqdn = _own_name_or
    socket.gethostbyname = _gethostbyname_without_own_lookup
    if sys.platform == "win32":
        _check_the_proactor()
    else:
        _replace("sendmsg", _checked_sendmsg)


def _replace(method: str, checked: Callable[..., object]) -> None:
    setattr(socket.socket, method, checked)


def _refuse(what: str) -> None:
    refusals.record(what)
    raise LeavesThisMachine(errno.EPERM, f"tests may not reach other machines: {what}")


def _ip_address(host: object) -> IPv4Address | IPv6Address | None:
    """The IP address that host is, or None for a name."""
    text = str(host).partition("%")[0]  # without a zone
    try:
        address = ip_address(text)
    except ValueError:
        try:
            # The short and numeric forms, such as 127.1.
            return IPv4Address(socket.inet_aton(text))
        except OSError:
            return None
    if isinstance(address, IPv6Address) and address.ipv4_mapped:
        return address.ipv4_mapped
    return address


def _is_here(host: object) -> bool:
    """Whether host is this machine (0.0.0.0 as a destination is, too)."""
    if isinstance(host, bytes):
        host = host.decode()
    if host is None or host in _LOCAL_NAMES:
        return True
    address = _ip_address(host)
    return address is not None and (address.is_loopback or address.is_unspecified)


def _multicasts_on_loopback(sock: socket.socket) -> bool:
    """Whether the multicast packets sock sends go out on loopback. That can
    only be set for IPv4 here: see _checked_setsockopt."""
    if sock.family != socket.AF_INET:
        return False
    interface = sock.getsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, 4)
    return ip_address(interface).is_loopback


def _check_destination(sock: socket.socket, destination: object) -> None:
    if sock.family not in _INTERNET or not isinstance(destination, tuple):
        return
    host = destination[0]
    if _is_here(host):
        return
    address = _ip_address(host)
    if address is not None and address.is_multicast and _multicasts_on_loopback(sock):
        return
    _refuse(f"traffic to {host} port {destination[1]}")


def _check_peer(sock: socket.socket) -> None:
    """Check what a connected datagram socket is about to send to. Connecting
    one sends nothing, and LedFx does so to learn its own address."""
    if sock.family in _INTERNET and sock.type == socket.SOCK_DGRAM:
        _check_destination(sock, sock.getpeername())


def _check_event(event: str, args: tuple[object, ...]) -> None:
    if not event.startswith("socket."):
        return
    if event in _LOOKUPS:
        host = args[0]
        if not _is_here(host) and _ip_address(host) is None:
            _refuse(f"a DNS lookup of {host}")
        return
    if event in _REVERSE_LOOKUPS:
        # Of a loopback address too: a hosts file need not name it.
        _refuse(f"a reverse DNS lookup of {args[0]}")
    if event not in ("socket.connect", "socket.sendto", "socket.sendmsg"):
        return
    sock, address = args
    if not isinstance(sock, socket.socket):
        return
    if address is None:
        _check_peer(sock)
    elif event != "socket.connect" or sock.type != socket.SOCK_DGRAM:
        _check_destination(sock, address)


_send = socket.socket.send
_sendall = socket.socket.sendall
_setsockopt = socket.socket.setsockopt
_bind = socket.socket.bind
_connect = socket.socket.connect
_connect_ex = socket.socket.connect_ex
_sendto = socket.socket.sendto
_gethostbyname = socket.gethostbyname


def _own_name_or(name: str = "") -> str:
    """getfqdn, without a lookup."""
    return name or socket.gethostname()


def _gethostbyname_without_own_lookup(name: str) -> str:
    return "127.0.0.1" if name == socket.gethostname() else _gethostbyname(name)


def _check_for_a_name(sock: socket.socket, address: object) -> None:
    """Refuse an address whose host the socket module would look up."""
    if sock.family not in _INTERNET or not isinstance(address, tuple):
        return
    host = address[0]
    if not _is_here(host) and _ip_address(host) is None:
        _refuse(f"a DNS lookup of {host}")


def _checked_bind(sock: socket.socket, address: Address) -> None:
    _check_for_a_name(sock, address)
    if sys.platform == "linux" and sock.family == socket.AF_INET:
        # Hear only the multicast groups that sock joins itself, all on
        # loopback, and not those that other programs joined on the network.
        _setsockopt(sock, socket.IPPROTO_IP, _IP_MULTICAST_ALL, 0)
    _bind(sock, address)


def _checked_connect(sock: socket.socket, address: Address) -> None:
    _check_for_a_name(sock, address)
    _have_it_refused_at_once(sock, address)
    _connect(sock, address)


def _checked_connect_ex(sock: socket.socket, address: Address) -> int:
    _check_for_a_name(sock, address)
    _have_it_refused_at_once(sock, address)
    return _connect_ex(sock, address)


def _checked_sendto(
    sock: socket.socket,
    data: Buffer,
    flags_or_address: int | Address,
    address: Address | None = None,
) -> int:
    if address is None:
        assert not isinstance(flags_or_address, int)
        _check_for_a_name(sock, flags_or_address)
        return _sendto(sock, data, flags_or_address)
    assert isinstance(flags_or_address, int)
    _check_for_a_name(sock, address)
    return _sendto(sock, data, flags_or_address, address)


def _checked_send(sock: socket.socket, data: Buffer, flags: int = 0) -> int:
    _check_peer(sock)
    return _send(sock, data, flags)


def _checked_sendall(sock: socket.socket, data: Buffer, flags: int = 0) -> None:
    _check_peer(sock)
    _sendall(sock, data, flags)


def _checked_setsockopt(
    sock: socket.socket,
    level: int,
    option: int,
    value: Buffer | int | None,
    length: int = 0,
) -> None:
    """Joining a multicast group tells the network, so only loopback's may be
    joined."""
    if value is None:
        _setsockopt(sock, level, option, None, length)
        return
    if (level, option) == (socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP):
        assert not isinstance(value, int)
        interface = ip_address(bytes(value)[4:8])  # after the group's address
        if not interface.is_loopback:
            _refuse(f"joining a multicast group on interface {interface}")
    elif (level, option) == (socket.IPPROTO_IPV6, socket.IPV6_JOIN_GROUP):
        _refuse("joining an IPv6 multicast group")
    _setsockopt(sock, level, option, value)


if sys.platform == "win32":
    # Of mstcpip.h, for the option of a socket that libuv sets for the same reason.
    _SIO_TCP_INITIAL_RTO = 0x98000011
    _NO_SYN_RETRANSMISSIONS = struct.pack("<HBx", 0, 0xFE)

    def _have_it_refused_at_once(sock: socket.socket, address: object) -> None:
        """Where nothing listens on this machine, Windows tries again for two
        seconds before it says so. In some 50 tests nothing does."""
        if sock.family not in _INTERNET or sock.type != socket.SOCK_STREAM:
            return
        if not isinstance(address, tuple) or not _is_here(address[0]):
            return
        # If it fails, the test only takes longer.
        ctypes.windll.ws2_32.WSAIoctl(
            ctypes.c_size_t(sock.fileno()),
            ctypes.c_uint32(_SIO_TCP_INITIAL_RTO),
            _NO_SYN_RETRANSMISSIONS,
            ctypes.c_uint32(len(_NO_SYN_RETRANSMISSIONS)),
            None,
            ctypes.c_uint32(0),
            ctypes.byref(ctypes.c_uint32()),
            None,
            None,
        )

    def _check_the_proactor() -> None:
        """asyncio's loop on Windows sends and connects without the socket
        module's functions."""
        from asyncio.windows_events import IocpProactor

        connect, send, sendto = (
            IocpProactor.connect,
            IocpProactor.send,
            IocpProactor.sendto,
        )

        def checked_connect(proactor, sock, address):
            if sock.type != socket.SOCK_DGRAM:
                _check_destination(sock, address)
            _have_it_refused_at_once(sock, address)
            return connect(proactor, sock, address)

        def checked_send(proactor, sock, data, flags=0):
            if isinstance(sock, socket.socket):  # or a pipe, to a subprocess
                _check_peer(sock)
            return send(proactor, sock, data, flags)

        def checked_sendto(proactor, sock, data, flags=0, addr=None):
            _check_destination(sock, addr)
            return sendto(proactor, sock, data, flags, addr)

        IocpProactor.connect = checked_connect
        IocpProactor.send = checked_send
        IocpProactor.sendto = checked_sendto

else:

    def _have_it_refused_at_once(sock: socket.socket, address: object) -> None:
        """It is anyway."""

    _sendmsg = socket.socket.sendmsg

    def _checked_sendmsg(
        sock: socket.socket,
        buffers: Iterable[Buffer],
        ancillary: Iterable[tuple[int, int, Buffer]] = (),
        flags: int = 0,
        address: Address | None = None,
    ) -> int:
        _check_for_a_name(sock, address)
        return _sendmsg(sock, buffers, ancillary, flags, address)
