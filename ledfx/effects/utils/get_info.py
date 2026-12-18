import asyncio
import logging
from collections.abc import Callable
from typing import TypedDict

import aiohttp

from ledfx.loop_thread import start_on_loop

_LOGGER = logging.getLogger(__name__)


class WledLedsInfo(TypedDict, total=False):
    fps: int
    count: int


class WledWifiInfo(TypedDict, total=False):
    rssi: int
    signal: int


class WledInfo(TypedDict, total=False):
    """The parts of WLED's /json/info that the diagnostics show."""

    ver: str
    name: str
    leds: WledLedsInfo
    wifi: WledWifiInfo


InfoCallback = Callable[[WledInfo], None]


async def fetch_info(
    session: aiohttp.ClientSession, ip_address: str, callback: InfoCallback
) -> None:
    """Fetches WLED device information, and hands it to callback. A device
    that does not answer, or answers with something other than JSON, is
    logged as a warning."""
    url = f"http://{ip_address}/json/info"
    try:
        timeout = aiohttp.ClientTimeout(total=0.8)
        async with session.get(url, timeout=timeout) as response:
            info: WledInfo = await response.json()
    except (aiohttp.ClientError, TimeoutError, ValueError) as error:
        _LOGGER.warning("Error fetching info from %s: %s", ip_address, error)
        return
    callback(info)


def get_info_async(
    loop: asyncio.AbstractEventLoop, ip_address: str, callback: InfoCallback
) -> None:
    """Launches an asynchronous request to fetch WLED device information.

    Safe from any thread: LogSecHelper calls it on the render thread. The
    callback runs on the loop."""
    start_on_loop(loop, _start_request(ip_address, callback))


async def _start_request(ip_address: str, callback: InfoCallback) -> None:
    """Fetch WLED device information in a session of its own."""
    async with aiohttp.ClientSession() as session:
        await fetch_info(session, ip_address, callback)
