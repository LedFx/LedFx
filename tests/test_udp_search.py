"""Asking by UDP: who is asked, which answers count, and what ends a search."""

import asyncio
import errno
import socket
from collections.abc import AsyncIterator
from functools import partial
from ipaddress import IPv4Address, IPv4Interface
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from typing_extensions import override

from ledfx import udp_reading, udp_search
from ledfx.devices.utils.shared_udp_socket import SharedUdpSocket
from ledfx.errors import Unavailable
from ledfx.udp_reading import read_packet
from ledfx.udp_search import AnswersGoElsewhere, Question, ask_the_network
from ledfx.utils import own_networks
from tests.test_utilities.refusals import Refusals

LOOPBACK = IPv4Address("127.0.0.1")


class Lamp(asyncio.DatagramProtocol):
    """Answers each question with these packets."""

    def __init__(self, *answers: bytes) -> None:
        self.answers = answers
        self.questions: list[bytes] = []
        self.asked_from: set[int] = set()

    @override
    def connection_made(self, transport: asyncio.DatagramTransport) -> None:
        self.transport = transport

    @override
    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        self.questions.append(data)
        self.asked_from.add(addr[1])
        for answer in self.answers:
            self.transport.sendto(answer, addr)

    def question(self, *pauses_s: float) -> Question:
        port: int = self.transport.get_extra_info("sockname")[1]
        return Question(b"who?", port, LOOPBACK, pauses_s)


@pytest.fixture
async def lamp() -> AsyncIterator[Lamp]:
    lamp = Lamp(b"me", b"noise")
    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: lamp, local_addr=("127.0.0.1", 0)
    )
    yield lamp
    transport.close()


async def answers_to(
    question: Question, seconds: float = 0.1, from_port: int | None = None
) -> list[tuple[bytes, str]]:
    answers: list[tuple[bytes, str]] = []

    async def take(data: bytes, sender: str) -> bool:
        answers.append((data, sender))
        return data != b"noise"

    await ask_the_network(question, seconds, take, from_port)
    return answers


async def test_it_hands_over_each_packet_and_its_sender(lamp: Lamp) -> None:
    assert await answers_to(lamp.question()) == [
        (b"me", "127.0.0.1"),
        (b"noise", "127.0.0.1"),
    ]


async def test_it_asks_again_after_each_pause(lamp: Lamp) -> None:
    await answers_to(lamp.question(0.01, 0.01))
    assert lamp.questions == [b"who?"] * 3


async def test_it_takes_so_many_answers_and_noise_is_none(
    lamp: Lamp, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(udp_search, "MOST_ANSWERS", 2)
    lamp.answers = (b"noise", b"noise", b"noise", b"me", b"me", b"me")
    async with asyncio.timeout(5):
        answers = await answers_to(lamp.question(), seconds=60)
    assert [data for data, _ in answers] == [b"noise"] * 3 + [b"me"] * 2


async def test_it_asks_from_a_port_that_ledfx_uses_already(lamp: Lamp) -> None:
    """Once whoever waits for an answer there has it."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("", 0))
        port: int = probe.getsockname()[1]
    device = SharedUdpSocket.acquire(port)
    try:
        async with device.turn:
            search = asyncio.create_task(answers_to(lamp.question(), 0.1, port))
            await asyncio.sleep(0.02)
            assert lamp.questions == []
        assert len(await search) == 2
        assert lamp.asked_from == {port}
        assert device.shared.users == 1
    finally:
        device.release()


async def test_it_says_that_another_program_has_the_port(lamp: Lamp) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other:
        other.bind(("", 0))
        with pytest.raises(AnswersGoElsewhere, match="another program uses the port"):
            await answers_to(lamp.question(), from_port=other.getsockname()[1])


async def test_a_search_that_is_stopped_closes_its_socket(lamp: Lamp) -> None:
    lamp.answers = ()
    search = asyncio.create_task(answers_to(lamp.question(60), seconds=60))
    async with asyncio.timeout(5):
        while not lamp.asked_from:
            await asyncio.sleep(0.005)
    search.cancel()
    with pytest.raises(asyncio.CancelledError):
        await search
    # Its port is free again.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as next_one:
        next_one.bind(("", *lamp.asked_from))


@pytest.fixture
def on_two_networks(monkeypatch: pytest.MonkeyPatch) -> None:
    networks = [IPv4Interface("192.0.2.7/24"), IPv4Interface("198.51.100.7/25")]
    monkeypatch.setattr(udp_search, "own_networks", lambda: networks)


@pytest.mark.usefixtures("on_two_networks")
@pytest.mark.parametrize(
    ("to", "destinations"),
    [
        (None, [(None, "192.0.2.255"), (None, "198.51.100.127")]),
        (
            "239.255.255.250",
            [
                ("192.0.2.7", "239.255.255.250"),
                ("198.51.100.7", "239.255.255.250"),
            ],
        ),
        ("255.255.255.255", [(None, "255.255.255.255")]),
    ],
    ids=["each network", "a multicast group", "one address"],
)
def test_where_a_question_goes(
    to: str | None, destinations: list[tuple[str | None, str]]
) -> None:
    question = Question(b"who?", 4001, None if to is None else IPv4Address(to))
    assert [
        (None if own is None else str(own), str(address))
        for own, address in udp_search.destinations(question)
    ] == destinations


async def test_one_network_that_fails_does_not_stop_the_others(
    lamp: Lamp, monkeypatch: pytest.MonkeyPatch, refusals: Refusals
) -> None:
    def both(question: Question) -> list[tuple[None, IPv4Address]]:
        return [(None, IPv4Address("192.0.2.255")), (None, LOOPBACK)]

    monkeypatch.setattr(udp_search, "destinations", both)
    with refusals.expected("192.0.2.255"):
        assert len(await answers_to(lamp.question())) == 2


async def test_it_says_that_there_is_no_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(udp_search, "own_networks", list)
    with pytest.raises(Unavailable, match="this computer is on no network"):
        await answers_to(Question(b"who?", 4001))


async def test_only_errors_in_a_row_make_a_port_lost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(udp_reading, "MAX_ERRORS_IN_A_ROW", 3)
    error = ConnectionResetError(errno.ECONNRESET, "as on Windows")
    nobody = (b"", None)  # what asyncio gives there for the same error
    packet = (b"x", ("127.0.0.1", 1))
    results = iter([error, nobody, packet, error, error, packet, *[error] * 3])

    async def scripted(sock: socket.socket, size: int) -> tuple[bytes, object]:
        result = next(results)
        if isinstance(result, OSError):
            raise result
        return result

    monkeypatch.setattr(asyncio.get_running_loop(), "sock_recvfrom", scripted)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        assert await read_packet(sock) == (b"x", "127.0.0.1")
        assert await read_packet(sock) == (b"x", "127.0.0.1")
        with pytest.raises(ConnectionResetError):
            await read_packet(sock)


@pytest.mark.parametrize("shared", [False, True])
async def test_the_socket_may_send_broadcasts(shared: bool) -> None:
    """Else the system refuses them."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("", 0))
        port: int = probe.getsockname()[1]
    async with udp_search._socket_on(port if shared else None) as sock:
        assert sock.getsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST)


@pytest.mark.usefixtures("on_two_networks")
def test_a_multicast_question_goes_out_on_each_network() -> None:
    """Else the system sends it on one of them, each time."""
    sock = MagicMock()
    udp_search._send(sock, Question(b"who?", 4001, IPv4Address("239.255.255.250")))
    sent = call.sendto(b"who?", ("239.255.255.250", 4001))
    out_on = partial(call.setsockopt, socket.IPPROTO_IP, socket.IP_MULTICAST_IF)
    assert sock.mock_calls == [
        out_on(socket.inet_aton("192.0.2.7")),
        sent,
        out_on(socket.inet_aton("198.51.100.7")),
        sent,
    ]


async def test_it_says_that_it_lost_the_network_while_it_listened(
    lamp: Lamp, monkeypatch: pytest.MonkeyPatch
) -> None:
    lost = AsyncMock(side_effect=OSError(errno.ENETDOWN, "Network is down"))
    monkeypatch.setattr(udp_search, "read_packet", lost)
    with pytest.raises(Unavailable, match="Network is down"):
        await answers_to(lamp.question())


def test_the_networks_are_those_with_a_broadcast_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def address(
        ip: str, netmask: str | None, ptp: str | None = None
    ) -> SimpleNamespace:
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        return SimpleNamespace(family=family, address=ip, netmask=netmask, ptp=ptp)

    addresses = {
        "lo": [address("127.0.0.1", "255.0.0.0")],
        "wlan0": [address("192.0.2.7", "255.255.255.0"), address("fe80::1", None)],
        "tun0": [address("198.51.100.7", "255.255.255.0", ptp="198.51.100.1")],
    }
    monkeypatch.setattr("ledfx.utils.psutil.net_if_addrs", lambda: addresses)
    assert own_networks() == [IPv4Interface("192.0.2.7/24")]
