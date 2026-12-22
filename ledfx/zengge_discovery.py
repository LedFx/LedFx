"""Finding Zengge / MagicHome lights on the network, by asking for them.

The maker publishes nothing about it. The question, the port and the answer are as
in flux_led (https://github.com/lightinglibs/flux_led, scanner.py), whose own scan
isn't used: it also sends commands that any module of this kind follows."""

import re
from typing import TYPE_CHECKING

from ledfx.errors import Unavailable
from ledfx.finding import Finder, Seen, has_device, learn_hardware_id
from ledfx.udp_search import OnAnswer, Question, ask_the_network

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

TYPE_ID = "zengee"
QUESTION = Question(b"HF-A11ASSISTHREAD", port=48899)
SEARCH_S = 3.0
# Its address, its MAC address and its Wi-Fi module. Solar inverters and other
# things with such a module answer too: only these modules are made for lights.
ANSWER = re.compile(rb"[0-9.]+,([0-9A-Fa-f]{12}),(?:AK001|HF-A11|HF-LPB100)-ZJ[ -~]*")


def read_answer(data: bytes, sender: str) -> Seen | None:
    """None for anything but a light's answer."""
    answer = ANSWER.fullmatch(data.strip())
    if answer is None:
        return None
    mac = answer[1].decode().lower()
    name = f"MagicHome {mac[-6:].upper()}"
    return Seen(
        id=mac,
        name=name,
        address=sender,
        to_add={"name": name, "ip_address": sender},
    )


async def _search(ledfx: "LedFxCore") -> None:
    async def note(data: bytes, sender: str) -> bool:
        seen = read_answer(data, sender)
        if seen is None:
            return False
        learn_hardware_id(ledfx, TYPE_ID, seen)
        ledfx.found.note(TYPE_ID, seen)
        return True

    await _ask(note)


async def _ask(on_answer: OnAnswer) -> None:
    try:
        # Old lights answer only a question from this port.
        await ask_the_network(QUESTION, SEARCH_S, on_answer, from_port=QUESTION.port)
    except Unavailable:
        # Another program may have the port.
        await ask_the_network(QUESTION, SEARCH_S, on_answer)


ZENGGE_FINDER = Finder(
    kind="device",
    next_step="add",
    is_in_use=lambda ledfx, seen: has_device(ledfx, TYPE_ID, seen),
    search=_search,
    is_followed=True,
)
