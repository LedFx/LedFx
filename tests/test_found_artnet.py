"""Finding Art-Net nodes. Nobody has tried it with a real one yet.

The answer is the one of OLA 0.10.9 (https://github.com/OpenLightingProject/ola), a
lighting server that can be a node, taken in a network of its own. A WLED's is as in
its source (https://github.com/wled/WLED, wled00/e131.cpp)."""

import asyncio
import socket
from collections.abc import AsyncIterator
from ipaddress import IPv4Address
from unittest.mock import MagicMock

import pytest

from ledfx import artnet_discovery
from ledfx.artnet_discovery import ARTNET_PORT, ARTPOLL, QUESTION
from ledfx.configuration.models import DeviceEntry
from ledfx.devices.utils.shared_udp_socket import SharedUdpSocket
from ledfx.errors import Unavailable
from ledfx.found import FoundDevice, FoundList
from ledfx.integrations.dmx_input import DMXInput, _ArtNetPort, build_artpollreply
from ledfx.udp_reading import read_packet
from ledfx.udp_search import OnAnswer, Question
from tests.test_utilities.device_core import core_with_devices, find_stand_ins_here
from tests.test_utilities.fake_udp_network import FakeUdpNetwork

# Its net is 1 and its sub-net 2. Its four ports go both ways, and the first one
# puts out universe 5 of that sub-net.
OLA = bytes.fromhex(
    "4172742d4e65740000210a63000b361900000102043100d2707a54727573730000000000"
    "00000000000000004f4c41206f6e20746865207472757373000000000000000000000000"
    "000000000000000000000000000000000000000000000000000000000000000000000000"
    "2330303031205b355d204f4c410000000000000000000000000000000000000000000000"
    "000000000000000000000000000000000000000000000000000000000004c0c0c0c00000"
    "0008808080002f2021202526272000000000000000baa687c13d6f0a63000b0008"
).ljust(239, b"\0")
MAC = "baa687c13d6f"
SHORT_NAME, REPORT, PORT_COUNT, PORT_TYPES = 26, 108, 173, 174
NET, FIRST_SWITCH, STYLE, MAC_AT, BIND_INDEX = 18, 190, 200, 201, 211


def changed(at: int, value: bytes, answer: bytes = OLA) -> bytes:
    return answer[:at] + value + answer[at + len(value) :]


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> FakeUdpNetwork:
    network = FakeUdpNetwork()
    network.answers.append((OLA, "127.0.0.5"))
    network.install(monkeypatch, artnet_discovery)
    return network


@pytest.fixture
async def core(
    monkeypatch: pytest.MonkeyPatch, network: FakeUdpNetwork
) -> AsyncIterator[MagicMock]:
    find_stand_ins_here(monkeypatch)
    async with core_with_devices(monkeypatch) as core:
        core.found = FoundList(core)
        yield core


async def searched(core: MagicMock) -> list[FoundDevice]:
    found: FoundList = core.found
    await found._search_for("artnet", found._finders()["artnet"])
    return found.items()


async def test_a_node_that_answers_is_listed(
    core: MagicMock, network: FakeUdpNetwork
) -> None:
    assert await searched(core) == [
        FoundDevice(
            key="artnet_" + MAC,
            kind="device",
            type="artnet",
            name="Truss",
            address="127.0.0.5",
            next_step="add",
            # Without its pixels, which it doesn't know.
            add={"name": "Truss", "ip_address": "127.0.0.5", "universe": 0x125},
            device_id=None,
            device_count=None,
            ignored=False,
        )
    ]
    [(question, from_port)] = network.asked
    assert (question.packet, question.port) == (ARTPOLL, 6454)
    # A node answers to that port only.
    assert (question.to, from_port) == (None, 6454)
    # WLED 16.0.0 ignores one of under 16 bytes.
    assert len(ARTPOLL) == 22


async def test_a_node_with_many_ports_is_one_with_its_first_universe(
    core: MagicMock, network: FakeUdpNetwork
) -> None:
    """It sends an answer for every four ports, in any order."""
    network.answers[:] = [
        (
            changed(BIND_INDEX, bytes([n]), changed(FIRST_SWITCH, bytes([n]))),
            "127.0.0.5",
        )
        for n in (3, 1, 2)
    ]
    [node] = await searched(core)
    assert node.add == {"name": "Truss", "ip_address": "127.0.0.5", "universe": 0x121}


async def test_a_universe_has_15_bits(core: MagicMock, network: FakeUdpNetwork) -> None:
    """Each part has room for more than Art-Net uses."""
    answer = changed(NET, b"\xff\xff", changed(FIRST_SWITCH, b"\xff"))
    network.answers[:] = [(answer, "127.0.0.5")]
    [node] = await searched(core)
    assert node.add is not None
    assert node.add["universe"] == 32767
    answer = changed(NET, b"\x80\x12", changed(FIRST_SWITCH, b"\x15"))
    network.answers[:] = [(answer, "127.0.0.5")]
    [node] = await searched(core)
    assert node.add is not None
    assert node.add["universe"] == 0x25


def addresses(nodes: list[FoundDevice]) -> list[str]:
    return sorted(node.address or "" for node in nodes)


async def test_boards_with_the_same_mac_address_are_all_listed(
    core: MagicMock, network: FakeUdpNetwork
) -> None:
    one, other = (OLA, "127.0.0.5"), (OLA, "127.0.0.6")
    both = ["127.0.0.5", "127.0.0.6"]
    assert addresses(await searched(core)) == ["127.0.0.5"]
    network.answers[:] = [one, other]
    assert addresses(await searched(core)) == both
    network.answers[:] = [other]  # and one of them is lost once
    assert addresses(await searched(core)) == both


async def test_a_board_is_no_other_with_its_mac_address(
    core: MagicMock, network: FakeUdpNetwork
) -> None:
    entry = has_node(core)
    assert await searched(core) == []
    assert entry.hardware_id == MAC
    network.answers.append((OLA, "127.0.0.6"))
    assert addresses(await searched(core)) == ["127.0.0.6"]


async def test_the_first_port_that_puts_something_out_counts(
    core: MagicMock, network: FakeUdpNetwork
) -> None:
    network.answers[:] = [(changed(PORT_TYPES, b"\x40"), "127.0.0.5")]
    [node] = await searched(core)
    assert node.add is not None
    assert node.add["universe"] == 0x126


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(build_artpollreply("127.0.0.5"), id="another LedFx"),
        pytest.param(
            changed(REPORT, b"#0001 [0003] OK - WLED v16.0.1"),
            id="a WLED, which is found as one",
        ),
        pytest.param(changed(STYLE, b"\x01"), id="a lighting desk"),
        pytest.param(changed(PORT_COUNT, b"\0"), id="no port"),
        pytest.param(changed(PORT_TYPES, b"\x40" * 4), id="only inputs"),
        pytest.param(changed(PORT_TYPES, b"\x81" * 4), id="only MIDI"),
        pytest.param(OLA[:206], id="cut off"),
        pytest.param(changed(8, b"\x00\x20"), id="a question"),
        pytest.param(b"Art-Nope" + OLA[8:], id="something else"),
        pytest.param(b"", id="nothing"),
    ],
)
async def test_what_ledfx_can_not_drive_is_left_out(
    core: MagicMock, network: FakeUdpNetwork, answer: bytes
) -> None:
    network.answers[:] = [(answer, "127.0.0.5")]
    assert await searched(core) == []
    assert network.counted == [False]


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(changed(MAC_AT, bytes(6)), id="no MAC address"),
        pytest.param(changed(MAC_AT, bytes(6))[:207], id="an old, short answer"),
    ],
)
async def test_a_node_may_leave_out_its_mac_address(
    core: MagicMock, network: FakeUdpNetwork, answer: bytes
) -> None:
    network.answers[:] = [(answer, "127.0.0.5")]
    [node] = await searched(core)
    assert node.key == "artnet_127.0.0.5"
    entry = has_node(core)
    assert await searched(core) == []
    # An address is no serial number.
    assert entry.hardware_id is None


async def test_a_node_without_a_name_gets_one(
    core: MagicMock, network: FakeUdpNetwork
) -> None:
    nameless = changed(SHORT_NAME, bytes(18))
    network.answers[:] = [(nameless, "127.0.0.5")]
    assert [node.name for node in await searched(core)] == ["OLA on the truss"]
    network.answers[:] = [(changed(SHORT_NAME, bytes(82)), "127.0.0.5")]
    assert [node.name for node in await searched(core)] == ["Art-Net node"]


def has_node(core: MagicMock) -> DeviceEntry:
    entry = DeviceEntry(
        id="truss",
        type="artnet",
        config={"name": "Truss", "ip_address": "127.0.0.5", "pixel_count": 10},
    )
    core.config.devices.append(entry)
    core.devices.create_from_config([entry])
    return entry


async def test_a_node_that_ledfx_has_is_known_also_at_another_address(
    core: MagicMock, network: FakeUdpNetwork
) -> None:
    entry = has_node(core)
    assert await searched(core) == []
    assert entry.hardware_id == MAC
    network.answers[:] = [(OLA, "127.0.0.6")]
    assert await searched(core) == []


async def test_another_program_may_have_the_port(
    core: MagicMock, network: FakeUdpNetwork
) -> None:
    network.taken_ports.add(ARTNET_PORT)
    with pytest.raises(Unavailable, match="another program uses the port"):
        await searched(core)


# ---- while DMX Input has the port ------------------------------------------


@pytest.mark.parametrize("hears_nodes", [True, False])
async def test_dmx_input_asks_when_it_hears_the_answers(
    core: MagicMock, network: FakeUdpNetwork, hears_nodes: bool
) -> None:
    dmx = MagicMock(spec=DMXInput)
    dmx.hears_nodes.return_value = hears_nodes

    async def ask_nodes(question: Question, seconds: float, take: OnAnswer) -> None:
        await take(OLA, "127.0.0.5")

    dmx.ask_nodes.side_effect = ask_nodes
    core.integrations.values.return_value = [MagicMock(), dmx]
    assert [node.name for node in await searched(core)] == ["Truss"]
    assert dmx.ask_nodes.called == hears_nodes
    assert bool(network.asked) != hears_nodes


@pytest.mark.parametrize(
    ("address", "hears_nodes"),
    [
        (("0.0.0.0", 6454), True),
        (("10.0.0.1", 6454), True),
        (("127.0.0.1", 6454), False),  # nobody on the network can answer there
        (("0.0.0.0", 6455), False),
    ],
)
def test_where_dmx_input_hears_nodes(
    address: tuple[str, int], hears_nodes: bool
) -> None:
    sock = MagicMock(family=socket.AF_INET)
    sock.getsockname.return_value = address
    assert _ArtNetPort(sock, MagicMock(), *address).hears_nodes() == hears_nodes


def on_loopback() -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    sock.bind(("127.0.0.1", 0))
    return sock


async def test_answers_that_come_to_dmx_input_are_handed_on() -> None:
    dmx = MagicMock()
    taken: list[tuple[bytes, str]] = []

    async def take(data: bytes, sender: str) -> bool:
        taken.append((data, sender))
        return True

    with on_loopback() as mine, on_loopback() as node:
        port = _ArtNetPort(mine, dmx, "127.0.0.1", 0)
        port.take(OLA, "127.0.0.5")  # nobody asked
        reading = asyncio.create_task(port.read())
        to = Question(
            QUESTION.packet, node.getsockname()[1], IPv4Address("127.0.0.1"), ()
        )
        asking = asyncio.create_task(port.ask_nodes(to, 0.5, take))
        async with asyncio.timeout(5):
            assert (await read_packet(node))[0] == ARTPOLL
            node.sendto(OLA, mine.getsockname())
            await asking
        port.take(OLA, "127.0.0.5")  # too late
        reading.cancel()
        await asyncio.wait([reading])
    assert taken == [(OLA, "127.0.0.1")]
    assert port._node_answers is None
    dmx.assert_not_called()


async def test_dmx_input_keeps_no_more_answers_than_a_search_takes() -> None:
    port = _ArtNetPort(MagicMock(), MagicMock(), "127.0.0.1", 0)
    port._node_answers = asyncio.Queue(1)
    port.take(OLA, "127.0.0.5")
    port.take(OLA, "127.0.0.6")
    assert port._node_answers.get_nowait() == (OLA, "127.0.0.5")
    assert port._node_answers.empty()


async def test_who_needs_the_port_waits_until_a_search_let_go_of_it() -> None:
    with on_loopback() as free:
        port = free.getsockname()[1]
    async with asyncio.timeout(5):
        await SharedUdpSocket.wait_for_turn(port)  # nobody has it
        lease = SharedUdpSocket.acquire(port)
        async with lease.turn:
            waiting = asyncio.create_task(SharedUdpSocket.wait_for_turn(port))
            await asyncio.sleep(0.01)
            assert not waiting.done()
        lease.release()
        await waiting
