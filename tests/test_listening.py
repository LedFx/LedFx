"""Opening a port for others to send to, and why it can't be opened."""

import asyncio
import errno
import socket

import pytest

from ledfx.devices.utils.shared_udp_socket import SharedUdpSocket
from ledfx.listening import open_tcp_port, open_udp_port, why_not_listening
from ledfx.trouble import TroubleCode
from ledfx.udp_reading import read_packet
from tests.test_utilities.ports import port_of_its_own
from tests.test_utilities.sentences import key_of

HERE = "127.0.0.1"


async def is_heard(sock: socket.socket, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        sender.sendto(b"x", (HERE, port))
    async with asyncio.timeout(5):
        return await read_packet(sock) == (b"x", HERE)


async def test_it_hears_what_comes_to_the_port() -> None:
    port = port_of_its_own()
    with await open_udp_port(HERE, port) as sock:
        assert await is_heard(sock, port)


async def test_many_that_come_at_once_are_all_heard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Some systems keep only a few until LedFx reads them."""

    class KeepsLittle(socket.socket):
        def __init__(self, *args: int) -> None:
            super().__init__(*args)
            self.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8192)

    port = port_of_its_own()
    with monkeypatch.context() as patch:
        patch.setattr(socket, "socket", KeepsLittle)
        sock = await open_udp_port(HERE, port)
    with sock, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as desk:
        for number in range(200):
            desk.sendto(bytes([number]), (HERE, port))
        async with asyncio.timeout(5):
            heard = [(await read_packet(sock))[0] for _ in range(200)]
    assert heard == [bytes([number]) for number in range(200)]


async def test_a_name_can_have_an_address_that_cannot_be_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """As localhost, where IPv6 is switched off."""
    port = port_of_its_own()

    async def two_addresses(*_args: object, **_kwargs: object) -> list[object]:
        return [
            (socket.AF_INET, socket.SOCK_DGRAM, 17, "", ("192.0.2.1", port)),
            (socket.AF_INET, socket.SOCK_DGRAM, 17, "", (HERE, port)),
        ]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", two_addresses)
    with await open_udp_port("localhost", port) as sock:
        assert sock.getsockname() == (HERE, port)


async def test_it_waits_for_a_search_from_the_port() -> None:
    port = port_of_its_own()
    search = SharedUdpSocket.acquire(port)
    async with search.turn:
        opening = asyncio.create_task(open_udp_port(HERE, port))
        await asyncio.sleep(0.05)
        assert not opening.done()
    search.release()
    (await opening).close()


async def test_a_port_that_is_taken() -> None:
    port = port_of_its_own()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other:
        other.bind((HERE, port))
        with pytest.raises(OSError) as refused:
            await open_udp_port(HERE, port)
    code, reason = why_not_listening(refused.value, HERE, port)
    assert (code, key_of(reason)) == (TroubleCode.IN_USE, "port_in_use")
    (await open_udp_port(HERE, port)).close()  # the failed one left nothing behind


async def test_an_address_of_another_computer() -> None:
    with pytest.raises(OSError) as refused:
        await open_udp_port("192.0.2.1", port_of_its_own())
    code, reason = why_not_listening(refused.value, "192.0.2.1", 1)
    assert code == TroubleCode.SETTINGS
    assert key_of(reason) == "address_not_of_this_computer"


@pytest.mark.parametrize(
    ("error", "code", "key"),
    [
        (
            socket.gaierror(socket.EAI_NONAME, "no such name"),
            TroubleCode.SETTINGS,
            "address_not_of_this_computer",
        ),
        (
            PermissionError(errno.EACCES, "a port below 1024"),
            TroubleCode.LOCAL,
            "port_not_opened",
        ),
    ],
)
def test_why_it_cannot_listen(error: OSError, code: TroubleCode, key: str) -> None:
    found, reason = why_not_listening(error, "desk", 80)
    assert (found, key_of(reason)) == (code, key)


async def test_a_tcp_port_opens_again_at_once() -> None:
    """Although the system remembers the connections that it had."""
    port = port_of_its_own()
    for _ in range(2):
        sock = await open_tcp_port(HERE, port)
        with sock, socket.create_connection((HERE, port)) as caller:
            there, _ = await asyncio.get_running_loop().sock_accept(sock)
            there.close()  # LedFx hangs up first
            assert caller.recv(1) == b""


async def test_a_tcp_port_that_is_taken() -> None:
    port = port_of_its_own()
    with await open_tcp_port(HERE, port):
        with pytest.raises(OSError) as refused:
            await open_tcp_port(HERE, port)
        code, _reason = why_not_listening(refused.value, HERE, port)
        assert code == TroubleCode.IN_USE
        (await open_udp_port(HERE, port)).close()  # UDP has ports of its own
