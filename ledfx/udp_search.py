"""Asking the network something by UDP, and taking the answers: for each kind of
search that doesn't use mDNS (ledfx.mdns)."""

import asyncio
import errno
import logging
import socket
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Generator,
)
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from functools import partial
from ipaddress import IPv4Address

from ledfx.devices.utils.shared_udp_socket import SharedUdpSocket
from ledfx.errors import Unavailable
from ledfx.finding import NETWORK_NOT_SEARCHED
from ledfx.messages import Message
from ledfx.udp_reading import read_packet
from ledfx.utils import own_networks

_LOGGER = logging.getLogger(__name__)

# How many answers a search takes at most: anybody on the network can send some.
MOST_ANSWERS = 500


@dataclass(frozen=True)
class Question:
    """What a search sends, and where to."""

    packet: bytes
    port: int
    # A multicast group, which is asked on each network this computer is on; a
    # broadcast address or a host; or None, for the broadcast address of each
    # of those networks.
    to: IPv4Address | None = None
    # It is sent once more after each of these: Wi-Fi loses packets.
    pauses_s: tuple[float, ...] = (1.0,)


# Gets a packet and the IP address of who sent it. False: it answers something
# else, and doesn't count.
OnAnswer = Callable[[bytes, str], Awaitable[bool]]
NextPacket = Callable[[], Awaitable[tuple[bytes, str]]]


async def ask_the_network(
    question: Question,
    seconds: float,
    on_answer: OnAnswer,
    from_port: int | None = None,
) -> None:
    """Send the question, and call on_answer with each packet that comes within
    this many seconds, one at a time. Loop only.

    from_port is for devices that answer to one port only. LedFx's own devices
    may use it meanwhile, through a SharedUdpSocket, but wait to read from it.
    Raises Unavailable when the question can't be sent, or that port is taken."""
    async with _socket_on(from_port) as sock:
        await ask_through(
            sock, partial(read_packet, sock), question, seconds, on_answer
        )


async def ask_through(
    sock: socket.socket,
    next_packet: NextPacket,
    question: Question,
    seconds: float,
    on_answer: OnAnswer,
) -> None:
    """As ask_the_network, through a socket that somebody has open, who says how
    to get the packets that come to it."""
    end = asyncio.get_running_loop().time() + seconds
    with _said_as_unavailable():
        _send(sock, question)
    asking_again = asyncio.create_task(_send_again(sock, question))
    try:
        await _take_answers(next_packet, end, on_answer)
    finally:
        asking_again.cancel()
        await asyncio.wait([asking_again])  # the socket may close next


async def _take_answers(
    next_packet: NextPacket, end: float, on_answer: OnAnswer
) -> None:
    taken = 0
    while taken < MOST_ANSWERS:
        try:
            async with asyncio.timeout_at(end):
                with _said_as_unavailable():
                    data, sender = await next_packet()
        except TimeoutError:
            return
        if await on_answer(data, sender):
            taken += 1
    _LOGGER.info("A search stopped after %d answers", taken)


async def _send_again(sock: socket.socket, question: Question) -> None:
    for pause in question.pauses_s:
        await asyncio.sleep(pause)
        try:
            _send(sock, question)
        except OSError as error:
            _LOGGER.debug("Could not ask the network again: %s", error)


def _send(sock: socket.socket, question: Question) -> None:
    """Raises OSError when it can't be sent to any network."""
    failure: OSError | None = None
    sent = False
    for own_address, to in destinations(question):
        try:
            if own_address is not None:
                sock.setsockopt(
                    socket.IPPROTO_IP, socket.IP_MULTICAST_IF, own_address.packed
                )
            sock.sendto(question.packet, (str(to), question.port))
            sent = True
        except OSError as error:  # a network that is down, say
            failure = error
    if not sent:
        raise failure or OSError("this computer is on no network")


def destinations(
    question: Question,
) -> list[tuple[IPv4Address | None, IPv4Address]]:
    """Where the question goes: for a multicast group, with this computer's
    address on the network it goes out to, else with None."""
    if question.to is None:
        return [(None, network.network.broadcast_address) for network in own_networks()]
    if question.to.is_multicast:
        return [(network.ip, question.to) for network in own_networks()]
    return [(None, question.to)]


@asynccontextmanager
async def _socket_on(port: int | None) -> AsyncGenerator[socket.socket, None]:
    if port is None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setblocking(False)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            with _said_as_unavailable():
                # Whoever is asked answers to this port, on any network.
                sock.bind(("", 0))
            yield sock
        return
    with _said_as_unavailable():
        lease = SharedUdpSocket.acquire(port)
    try:
        async with lease.turn:
            sock = lease.shared.socket
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            yield sock
    finally:
        lease.release()


class AnswersGoElsewhere(Unavailable):
    """Another program has the port that the answers to a search come to."""


@contextmanager
def _said_as_unavailable() -> Generator[None, None, None]:
    try:
        yield
    except OSError as error:
        if error.errno == errno.EADDRINUSE:
            raise AnswersGoElsewhere(
                "Searching the network",
                "another program uses the port that the answers come to",
                told=Message(
                    "search_port_in_use",
                    "Another program is using the port that replies arrive on.",
                ),
            ) from error
        raise Unavailable(
            "Searching the network", str(error), told=NETWORK_NOT_SEARCHED
        ) from error
