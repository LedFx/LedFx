"""No test may reach another machine: every search LedFx has is refused.

The addresses are TEST-NET ones, which belong to nobody, in case a guard that
is broken lets something through.
"""

import asyncio
import socket
import sys
import time

import ifaddr
import pytest
import requests
from aiohttp.test_utils import make_mocked_request

from ledfx.api.find_lifx import FindLifxEndpoint
from ledfx.errors import Unavailable
from ledfx.sendspin.discovery import find_sendspin_servers
from ledfx.wled_discovery import WLEDDiscovery
from tests.test_utilities.consts import SERVER_PATH
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.loopback_guard import LeavesThisMachine
from tests.test_utilities.ports import port_of_its_own
from tests.test_utilities.refusals import Refusals

NOT_THIS_MACHINE = "192.0.2.1"
SHORT_FORM = pytest.mark.skipif(
    sys.platform == "win32", reason="Windows does not take short forms"
)


@pytest.fixture
def on_a_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """mDNS searches every interface: this machine has one beyond loopback."""
    address = ifaddr.IP(NOT_THIS_MACHINE, 24, "eth0")
    monkeypatch.setattr(
        ifaddr, "get_adapters", lambda: [ifaddr.Adapter("eth0", "eth0", [address])]
    )


@pytest.fixture
def own_address() -> str:
    """This machine's address on its network. Skips where it has none: the OS
    then refuses before the guard is asked."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.connect((NOT_THIS_MACHINE, 9))
        except OSError:
            pytest.skip("this machine has no network")
        address: str = sock.getsockname()[0]
        return address


@pytest.mark.usefixtures("on_a_network")
async def test_find_devices_and_scan_on_startup_are_refused(
    refusals: Refusals,
) -> None:
    with refusals.expected(f"multicast group on interface {NOT_THIS_MACHINE}"):
        await WLEDDiscovery(fake_ledfx())._add_each_wled()


@pytest.mark.usefixtures("on_a_network")
async def test_a_search_for_sendspin_servers_is_refused(refusals: Refusals) -> None:
    with (
        refusals.expected(f"multicast group on interface {NOT_THIS_MACHINE}"),
        pytest.raises(Unavailable),
    ):
        core = fake_ledfx()
        await find_sendspin_servers(core.mdns, core.sendspin_servers, [], seconds=0.1)


async def _find_lifx(method: str) -> None:
    query = f"method={method}&discovery_timeout=0.1&broadcast_address=192.0.2.255"
    await FindLifxEndpoint(fake_ledfx()).handler(
        make_mocked_request("GET", f"/api/find_lifx?{query}")
    )


async def test_find_lifx_by_broadcast_is_refused(
    refusals: Refusals,
) -> None:
    with refusals.expected("192.0.2.255 port 56700"):
        await _find_lifx("udp")


@pytest.mark.usefixtures("on_a_network")
async def test_find_lifx_by_mdns_is_refused(refusals: Refusals) -> None:
    with refusals.expected(f"multicast group on interface {NOT_THIS_MACHINE}"):
        await _find_lifx("mdns")


async def test_multicast_on_the_default_interface_is_refused(
    refusals: Refusals,
) -> None:
    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        asyncio.DatagramProtocol, local_addr=("0.0.0.0", 0)
    )
    try:
        with refusals.expected("224.0.0.251 port 5353"):
            transport.sendto(b"x", ("224.0.0.251", 5353))
    finally:
        transport.close()


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux does this")
def test_a_group_that_another_program_joined_is_not_heard() -> None:
    """On Linux a socket hears what others on its port joined, on any interface:
    LedFx heard real lights announce themselves over mDNS."""
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other_program,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as ledfx,
    ):
        for sock in (other_program, ledfx):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.settimeout(1)
        other_program.bind(("", 0))
        ledfx.bind(other_program.getsockname())
        loopback = socket.inet_aton("127.0.0.1")
        group = "239.255.0.1"
        other_program.setsockopt(
            socket.IPPROTO_IP,
            socket.IP_ADD_MEMBERSHIP,
            socket.inet_aton(group) + loopback,
        )
        other_program.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, loopback)
        other_program.sendto(b"a light", (group, other_program.getsockname()[1]))
        assert other_program.recv(100) == b"a light"
        with pytest.raises(TimeoutError):
            ledfx.recv(100)


def test_the_live_ledfx_is_refused_too(refusals: Refusals) -> None:
    with refusals.expected(f"{NOT_THIS_MACHINE} port 6742"):
        reply = requests.post(
            f"http://{SERVER_PATH}/api/find_openrgb",
            json={"server": NOT_THIS_MACHINE},
            timeout=10,
        )
    assert "tests may not reach other machines" in reply.text


def test_a_dns_lookup_is_refused(refusals: Refusals) -> None:
    with (
        refusals.expected("a DNS lookup of ledfx.app"),
        pytest.raises(LeavesThisMachine),
    ):
        socket.getaddrinfo("ledfx.app", 443)


def test_a_name_given_to_a_socket_is_not_looked_up(
    refusals: Refusals,
) -> None:
    named = ("ledfx.app", 443)
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock,
        refusals.expected("a DNS lookup of ledfx.app"),
    ):
        for use in (sock.bind, sock.connect, sock.connect_ex):
            with pytest.raises(LeavesThisMachine):
                use(named)
        with pytest.raises(LeavesThisMachine):
            sock.sendto(b"x", named)
        if sys.platform != "win32":
            with pytest.raises(LeavesThisMachine):
                sock.sendmsg([b"x"], [], 0, named)


@pytest.mark.parametrize("address", [NOT_THIS_MACHINE, "127.123.45.67"])
def test_reverse_dns_lookups_are_refused(refusals: Refusals, address: str) -> None:
    with refusals.expected("a reverse DNS lookup of"):
        with pytest.raises(LeavesThisMachine):
            socket.gethostbyaddr(address)
        with pytest.raises(LeavesThisMachine):
            socket.getnameinfo((address, 80), 0)


def test_this_machines_own_name_is_not_looked_up() -> None:
    assert socket.getfqdn() == socket.gethostname()
    assert socket.gethostbyname(socket.gethostname()) == "127.0.0.1"


def test_expecting_one_refusal_does_not_hide_another(
    refusals: Refusals,
) -> None:
    with (
        pytest.raises(AssertionError, match="a DNS lookup of ledfx.app"),
        refusals.expected(f"a reverse DNS lookup of {NOT_THIS_MACHINE}"),
    ):
        with pytest.raises(LeavesThisMachine):
            socket.gethostbyaddr(NOT_THIS_MACHINE)
        with pytest.raises(LeavesThisMachine):
            socket.getaddrinfo("ledfx.app", 443)


async def test_a_connection_of_asyncio_is_refused(
    refusals: Refusals,
) -> None:
    with (
        refusals.expected(f"{NOT_THIS_MACHINE} port 80"),
        pytest.raises(LeavesThisMachine),
    ):
        await asyncio.open_connection(NOT_THIS_MACHINE, 80)


@pytest.mark.usefixtures("own_address")
def test_a_connected_udp_socket_may_not_send(refusals: Refusals) -> None:
    """Connecting it sends nothing, and is how LedFx learns its own address."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect((NOT_THIS_MACHINE, 9))
        with (
            refusals.expected(f"{NOT_THIS_MACHINE} port 9"),
            pytest.raises(LeavesThisMachine),
        ):
            sock.send(b"x")


async def test_a_subprocess_can_be_written_to() -> None:
    """On Windows, asyncio writes to its pipe as it does to a socket."""
    echo = "import sys; sys.stdout.write(sys.stdin.read())"
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        echo,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    written, _ = await process.communicate(b"hello")
    assert written == b"hello"


@pytest.mark.skipif(sys.platform != "win32", reason="others say so at once anyway")
async def test_windows_says_at_once_that_nothing_listens() -> None:
    port = port_of_its_own()
    began = time.monotonic()
    with pytest.raises(ConnectionRefusedError):
        await asyncio.open_connection("127.0.0.1", port)
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("127.0.0.1", port), timeout=5)
    assert time.monotonic() - began < 1


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "localhost",
        pytest.param("127.1", marks=SHORT_FORM),
        pytest.param("2130706433", marks=SHORT_FORM),
    ],
)
def test_loopback_is_allowed(host: str) -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        socket.create_connection((host, server.getsockname()[1]), timeout=5).close()
