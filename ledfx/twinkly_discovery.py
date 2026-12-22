"""Finding Twinkly Squares on the network. The protocol is as xled documents it
(https://xled-docs.readthedocs.io): each Twinkly light answers a broadcast, and tells
what it is over HTTP."""

import asyncio
import logging
import re
from typing import TYPE_CHECKING

import aiohttp
from pydantic import TypeAdapter
from typing_extensions import TypedDict

from ledfx.finding import (
    Finder,
    Seen,
    can_be_a_device,
    has_device,
    learn_hardware_id,
)
from ledfx.udp_search import Question, ask_the_network

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

TYPE_ID = "twinkly_squares"
QUESTION = Question(b"\x01discover", port=5555)
SEARCH_S = 3.0
HTTP_PORT = 80
# The limits on what a light says about itself. A real one says about 700 bytes.
DESCRIPTION_TIMEOUT_S = 3.0
MOST_BYTES = 64 * 1024
# How many are asked at a time, and at most in one search: anybody can answer.
ASKED_AT_ONCE = 8
MOST_ASKED = 100

SQUARES_CODE = "TWQ064"  # what their product codes begin with
PANEL_LEDS = 64
MOST_PANELS = 4096  # as many as v2 takes for a device; no real set comes near


class Description(TypedDict):
    """The part of a light's own description that is read."""

    product_code: str
    device_name: str  # the name that people gave it
    number_of_led: int
    mac: str


DESCRIPTION = TypeAdapter(Description)


def is_answer(data: bytes) -> bool:
    """A Twinkly's: its address backwards, "OK", its id and a zero."""
    return data[4:13] == b"OKTwinkly" and data[-1:] == b"\0"


async def describe(session: aiohttp.ClientSession, address: str) -> bytes | None:
    """What the light says about itself. Without a login, which would end the one
    of the app or program that uses the light. None when it doesn't answer."""
    url = f"http://{address}:{HTTP_PORT}/xled/v1/gestalt"
    body = bytearray()
    try:
        async with session.get(url, allow_redirects=False) as response:
            if response.status != 200:
                return None
            async for chunk in response.content.iter_any():
                body += chunk
                if len(body) > MOST_BYTES:
                    return None
    except (aiohttp.ClientError, TimeoutError) as error:
        _LOGGER.debug("The Twinkly at %s doesn't say what it is: %r", address, error)
        return None
    return bytes(body)


def read_description(data: bytes, address: str) -> Seen | None:
    """None for a light that is no Squares: LedFx doesn't list those yet."""
    try:
        light = DESCRIPTION.validate_json(data)
    except ValueError:
        return None
    mac = light["mac"].replace(":", "").lower()
    panel_count = light["number_of_led"] // PANEL_LEDS
    if (
        not light["product_code"].startswith(SQUARES_CODE)
        or not 1 <= panel_count <= MOST_PANELS
        or not re.fullmatch("[0-9a-f]{12}", mac)
    ):
        return None
    return Seen(
        id=mac,
        name=light["device_name"],
        address=address,
        to_add={
            "name": light["device_name"],
            "ip_address": address,
            "panel_count": panel_count,
        },
    )


async def _search(ledfx: "LedFxCore") -> None:
    lights: list[str] = []

    async def note(data: bytes, sender: str) -> bool:
        if not is_answer(data) or not can_be_a_device(sender):
            return False
        if sender not in lights and len(lights) < MOST_ASKED:
            lights.append(sender)
        return True

    await ask_the_network(QUESTION, SEARCH_S, note)

    turn = asyncio.Semaphore(ASKED_AT_ONCE)
    timeout = aiohttp.ClientTimeout(total=DESCRIPTION_TIMEOUT_S)

    async def list_it(address: str) -> None:
        async with turn, aiohttp.ClientSession(timeout=timeout) as session:
            data = await describe(session, address)
        seen = None if data is None else read_description(data, address)
        if seen is not None:
            learn_hardware_id(ledfx, TYPE_ID, seen)
            ledfx.found.note(TYPE_ID, seen)

    async with asyncio.TaskGroup() as asking:
        for address in lights:
            asking.create_task(list_it(address))


TWINKLY_SQUARES_FINDER = Finder(
    kind="device",
    next_step="add",
    is_in_use=lambda ledfx, seen: has_device(ledfx, TYPE_ID, seen),
    search=_search,
    is_followed=True,
)
