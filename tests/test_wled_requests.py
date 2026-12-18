"""WLED's JSON API helpers: requests blocks, so it runs off the loop."""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock, patch

import pytest
import requests

from ledfx.devices import DeviceManager
from ledfx.devices.wled import WLEDDevice
from ledfx.utils import WLED
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import install_virtuals, stop_virtuals


def ok_response() -> requests.Response:
    response = requests.Response()
    response.status_code = 200
    return response


async def test_a_wled_request_runs_off_the_event_loop() -> None:
    loop_thread = threading.current_thread()
    request_threads: list[threading.Thread] = []

    def get(url: str, *, timeout: float) -> requests.Response:
        request_threads.append(threading.current_thread())
        return ok_response()

    await WLED._wled_request(get, "192.0.2.1", "json/info")

    assert len(request_threads) == 1
    assert request_threads[0] is not loop_thread


async def test_a_failed_wled_request_is_reported_as_a_value_error() -> None:
    def get(url: str, *, timeout: float) -> requests.Response:
        raise requests.ConnectionError("unreachable")

    with pytest.raises(ValueError, match="Failed to connect"):
        await WLED._wled_request(get, "192.0.2.1", "json/info")


async def test_two_adds_of_one_wled_address_register_one_device() -> None:
    """The JSON API request runs in the executor, so a second add of the
    same address can pass the duplicate check while the first waits for
    its reply. The address is checked again before the device registers."""
    core = install_virtuals(fake_ledfx())
    core.loop = asyncio.get_running_loop()
    core.thread_executor = ThreadPoolExecutor(max_workers=2)
    core.devices = DeviceManager(core)
    both_requests_sent = threading.Barrier(2, timeout=2)

    def get(url: str, *, timeout: float) -> requests.Response:
        # Neither add gets its reply until both have asked.
        both_requests_sent.wait()
        reply = requests.Response()
        reply.status_code = 200
        reply._content = (
            b'{"brand": "WLED", "name": "Kitchen", "mac": "aabbccddeeff",'
            b' "vid": 2304090, "leds": {"count": 30, "rgbw": false}}'
        )
        return reply

    async def resolve(
        loop: asyncio.AbstractEventLoop, executor: ThreadPoolExecutor, address: str
    ) -> str:
        return address

    with (
        patch("ledfx.utils.requests.get", side_effect=get),
        patch("ledfx.devices.resolve_destination", side_effect=resolve),
        patch.object(WLEDDevice, "async_initialize", AsyncMock()),
    ):
        outcomes = await asyncio.gather(
            core.devices.add_new_device("wled", {"ip_address": "192.0.2.7"}),
            core.devices.add_new_device("wled", {"ip_address": "192.0.2.7"}),
            return_exceptions=True,
        )
    core.thread_executor.shutdown(wait=True)
    stop_virtuals(core)

    refusals = [
        outcome
        for outcome in outcomes
        if isinstance(outcome, ValueError) and "already exists" in str(outcome)
    ]
    assert len(refusals) == 1, outcomes
    assert [device.id for device in core.devices.values()] == ["kitchen"]
    assert [entry.id for entry in core.config.devices] == ["kitchen"]
