"""Finding Art-Net nodes on the network: the boxes that turn Art-Net into DMX or
into the signal of LED strips. As in Art-Net 4, version 1.4
(https://art-net.org.uk/downloads/art-net.pdf): a controller broadcasts ArtPoll, and
each node says what it has in an ArtPollReply."""

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from ledfx.finding import Finder, Seen, has_device, learn_hardware_id
from ledfx.integrations.dmx_input import (
    ARTNET_ID,
    ARTNET_PORT,
    OPCODE_ARTPOLLREPLY,
    DMXInput,
)
from ledfx.udp_search import OnAnswer, Question, ask_the_network

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

TYPE_ID = "artnet"
# ArtPoll, of protocol 14: it asks for no other messages, and of all nodes, and gives
# 0x00FF as the maker's code, which means none. All 22 bytes: WLED 16.0.0 ignores a
# shorter one.
ARTPOLL = ARTNET_ID + b"\x00\x20" + b"\x00\x0e" + bytes(8) + b"\x00\xff"
QUESTION = Question(ARTPOLL, port=ARTNET_PORT)
SEARCH_S = 3.0  # a node may take a second

SHORTEST_REPLY = 207  # as old nodes send it. Newer fields come after it.
IS_OUTPUT = 0x80  # of a port's type; the rest is what it sends
CARRIES = 0x3F
DMX512, ART_NET = 0, 5
A_NODE = 0  # its style. The others are desks, media servers, monitors, and so on.
# What programs that LedFx doesn't want here say of themselves: LedFx's own DMX
# Input, and a WLED, which LedFx finds as a WLED.
OWN_NAME = "LedFx DMX Input"
WLED_REPORT = " - WLED "


@dataclass(frozen=True)
class Node:
    """What one answer says. A node with more than four ports sends several."""

    bind_index: int  # which of its answers this is
    mac: str | None  # a node may leave it out
    seen: Seen


def _text(field: bytes) -> str:
    return field.partition(b"\0")[0].decode("utf-8", "replace").strip()


def _output_universes(reply: bytes) -> Iterator[int]:
    """The Port-Address of each output: net, sub-net and the port's own switch."""
    port_count = int.from_bytes(reply[172:174], "big")  # there is room for four
    for port_type, switch in zip(
        reply[174 : 174 + port_count], reply[190:194], strict=False
    ):
        if port_type & IS_OUTPUT and port_type & CARRIES in (DMX512, ART_NET):
            yield (reply[18] & 0x7F) << 8 | (reply[19] & 0x0F) << 4 | switch & 0x0F


def read_answer(data: bytes, sender: str) -> Node | None:
    """None for anything but the answer of a node with an output that LedFx can
    send to."""
    if (
        len(data) < SHORTEST_REPLY
        or data[:8] != ARTNET_ID
        or int.from_bytes(data[8:10], "little") != OPCODE_ARTPOLLREPLY
        or data[200] != A_NODE
    ):
        return None
    name = _text(data[26:44]) or _text(data[44:108]) or "Art-Net node"
    universe = next(_output_universes(data), None)
    if universe is None or name == OWN_NAME or WLED_REPORT in _text(data[108:172]):
        return None
    mac = data[201:207].hex() if any(data[201:207]) else None
    return Node(
        bind_index=data[211] if len(data) > 211 else 0,
        mac=mac,
        seen=Seen(
            id=mac or sender,
            name=name,
            # Not the one in the answer: that is anybody's text.
            address=sender,
            to_add={"name": name, "ip_address": sender, "universe": universe},
        ),
    )


async def _search(ledfx: "LedFxCore") -> None:
    first_answers: dict[tuple[str | None, str], Node] = {}  # by MAC and IP address

    async def take(data: bytes, sender: str) -> bool:
        node = read_answer(data, sender)
        if node is None:
            return False
        known = first_answers.get((node.mac, sender))
        if known is None or node.bind_index < known.bind_index:
            first_answers[node.mac, sender] = node
        return True

    await _ask(ledfx, take)
    count_by_mac = Counter(node.mac for node in first_answers.values())
    for (mac, sender), node in first_answers.items():
        seen = node.seen
        if mac is not None:
            # Cheap boards can all have the same MAC address. Such a one is known
            # by its IP address too, also while the others don't answer.
            shared_id = f"{mac}_{sender}"
            if count_by_mac[mac] > 1 or ledfx.found.lists(TYPE_ID, shared_id):
                ledfx.found.forget(TYPE_ID, mac)
                seen = replace(seen, id=shared_id)
            else:
                learn_hardware_id(ledfx, TYPE_ID, seen)
        ledfx.found.note(TYPE_ID, seen)


async def _ask(ledfx: "LedFxCore", on_answer: OnAnswer) -> None:
    """Nodes answer to Art-Net's own port only, which DMX Input may have."""
    for integration in ledfx.integrations.values():
        if isinstance(integration, DMXInput) and integration.hears_nodes():
            await integration.ask_nodes(QUESTION, SEARCH_S, on_answer)
            return
    await ask_the_network(QUESTION, SEARCH_S, on_answer, from_port=ARTNET_PORT)


ARTNET_FINDER = Finder(
    kind="device",
    next_step="add",
    is_in_use=lambda ledfx, seen: has_device(ledfx, TYPE_ID, seen),
    search=_search,
    # A node knows its universes, not what is connected to it.
    ask_for=("pixel_count",),
)
