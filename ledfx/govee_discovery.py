"""Finding Govee lights on the network, as Govee's guide says
(https://app-h5.govee.com/user-manual/wlan-guide)."""

import re
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Literal

from pydantic import TypeAdapter
from typing_extensions import TypedDict

from ledfx.finding import Finder, Seen, has_device, learn_hardware_id
from ledfx.udp_search import Question, ask_the_network

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

TYPE_ID = "govee"
QUESTION = Question(
    b'{"msg":{"cmd":"scan","data":{"account_topic":"reserve"}}}',
    port=4001,
    to=IPv4Address("239.255.255.250"),
)
# Every Govee light answers to this port, whoever asks.
REPLY_PORT = 4002
# Short: LedFx's own Govee lights wait so long to be asked for their status.
SEARCH_S = 2.5


class Identity(TypedDict):
    device: str  # unique, eight bytes such as "1F:80:C5:32:32:36:72:4E"
    sku: str  # its model, such as "H6047"


class Answer(TypedDict):
    cmd: Literal["scan"]
    data: Identity


class AnswerMessage(TypedDict):
    msg: Answer


ANSWER = TypeAdapter(AnswerMessage)


def read_answer(data: bytes, sender: str) -> Seen | None:
    """None for anything but a light's answer."""
    try:
        identity = ANSWER.validate_json(data)["msg"]["data"]
    except ValueError:
        return None
    device_id = identity["device"].replace(":", "").lower()
    if not re.fullmatch("(?:[0-9a-f]{2}){6,8}", device_id):
        return None
    name = f"Govee {identity['sku']} {device_id[-4:].upper()}"
    return Seen(
        id=device_id,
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

    await ask_the_network(QUESTION, SEARCH_S, note, from_port=REPLY_PORT)


GOVEE_FINDER = Finder(
    kind="device",
    next_step="add",
    is_in_use=lambda ledfx, seen: has_device(ledfx, TYPE_ID, seen),
    search=_search,
    is_followed=True,
    has_to_be_on="Turn on LAN Control for the light in the Govee app",
    # Its number of segments, which it doesn't tell.
    ask_for=("pixel_count",),
)
