"""WLED's JSON API helpers: requests blocks, so it runs off the loop."""

import asyncio
import threading
from concurrent.futures import Executor, ThreadPoolExecutor
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, patch

import pytest
import requests

from ledfx.devices import DeviceManager
from ledfx.devices.wled import WLEDDevice
from ledfx.utils import WLED
from tests.test_utilities.device_context import context_of_core, device_context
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
    core.devices = DeviceManager(core, context_of_core(core))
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

    async def resolve(host: str, executor: Executor | None) -> IPv4Address:
        return IPv4Address(host)

    with (
        patch("ledfx.utils.requests.get", side_effect=get),
        patch("ledfx.devices.context.look_up", side_effect=resolve),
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


def kitchen_reply(url: str, *, timeout: float) -> requests.Response:
    reply = requests.Response()
    reply.status_code = 200
    reply._content = (
        b'{"brand": "WLED", "name": "Kitchen", "mac": "aabbccddeeff",'
        b' "vid": 2304090, "leds": {"count": 30, "rgbw": false}}'
    )
    return reply


async def resolve_to_one_address(host: str, executor: Executor | None) -> IPv4Address:
    return IPv4Address("192.0.2.7")


class LedCountReply:
    """A WLED device's json/info reply, with the LED count given as JSON:
    null from a device still starting up."""

    def __init__(self, count_json: str) -> None:
        self.count_json = count_json

    def __call__(self, url: str, *, timeout: float) -> requests.Response:
        reply = requests.Response()
        reply.status_code = 200
        reply._content = (
            b'{"brand": "WLED", "name": "Kitchen", "mac": "aabbccddeeff",'
            b' "vid": 2304090, "leds": {"count": '
            + self.count_json.encode()
            + b', "rgbw": false}}'
        )
        return reply


# true: bool subclasses int, and the config would store it as 1.
@pytest.mark.parametrize(
    ("count_json", "reported"), [("null", "None"), ("true", "True")]
)
async def test_a_wled_that_reports_no_leds_is_not_added(
    count_json: str, reported: str
) -> None:
    core = install_virtuals(fake_ledfx())
    core.loop = asyncio.get_running_loop()
    core.devices = DeviceManager(core, context_of_core(core))
    with (
        patch("ledfx.utils.requests.get", side_effect=LedCountReply(count_json)),
        patch("ledfx.devices.context.look_up", side_effect=resolve_to_one_address),
        patch.object(WLEDDevice, "async_initialize", AsyncMock()),
        pytest.raises(ValueError, match=f"reported {reported} LEDs"),
    ):
        await core.devices.add_new_device("wled", {"ip_address": "192.0.2.7"})
    assert list(core.devices.values()) == []
    assert core.config.devices == []
    stop_virtuals(core)


async def test_a_wled_add_compares_the_host_as_it_is_stored() -> None:
    # "WLED.Local." and "wled.local" are one host: the second add is the
    # same device, even before either address was looked up by the device.
    core = install_virtuals(fake_ledfx())
    core.loop = asyncio.get_running_loop()
    core.devices = DeviceManager(core, context_of_core(core))
    with (
        patch("ledfx.utils.requests.get", side_effect=kitchen_reply),
        patch("ledfx.devices.context.look_up", side_effect=resolve_to_one_address),
        patch.object(WLEDDevice, "async_initialize", AsyncMock()),
    ):
        await core.devices.add_new_device("wled", {"ip_address": "wled.local"})
        with pytest.raises(ValueError, match="already exists"):
            await core.devices.add_new_device("wled", {"ip_address": "WLED.Local."})
    stop_virtuals(core)


async def test_a_wled_add_at_an_ipv6_address_gets_the_ipv4_guidance() -> None:
    core = install_virtuals(fake_ledfx())
    core.loop = asyncio.get_running_loop()
    core.thread_executor = None
    core.devices = DeviceManager(core, context_of_core(core))
    with pytest.raises(ValueError, match="IPv4 addresses only"):
        await core.devices.add_new_device("wled", {"ip_address": "::1"})
    stop_virtuals(core)


async def test_probing_a_wled_asks_only_for_its_info() -> None:
    """Its sync settings (json/cfg) were read too, and nothing used them."""
    requested: list[str] = []

    def get(url: str, *, timeout: float) -> requests.Response:
        requested.append(url)
        return kitchen_reply(url, timeout=timeout)

    # Never probed: initialising waits for the probe.
    device = WLEDDevice(
        device_context(),
        WLEDDevice.Config.model_validate(
            {"name": "kitchen", "ip_address": "127.0.0.1"}
        ),
    )
    with patch("ledfx.utils.requests.get", side_effect=get):
        await device.async_initialize()
    assert requested == ["http://127.0.0.1/json/info"]
    await device.async_shutdown()


def no_nodes_reply(url: str, *, timeout: float) -> requests.Response:
    reply = requests.Response()
    reply.status_code = 200
    reply._content = b'{"nodes": []}'
    return reply


async def test_a_wled_that_was_never_probed_still_answers_for_its_nodes() -> None:
    """The add endpoint asks a new WLED for its nodes. If the device's own
    probe had failed, its JSON API helper was None there."""
    requested: list[str] = []

    def get(url: str, *, timeout: float) -> requests.Response:
        requested.append(url)
        return no_nodes_reply(url, timeout=timeout)

    device = WLEDDevice(
        device_context(),
        WLEDDevice.Config.model_validate(
            {"name": "kitchen", "ip_address": "wled-kitchen.local", "pixel_count": 30}
        ),
    )
    with patch("ledfx.utils.requests.get", side_effect=get):
        nodes = await device.wled.get_nodes()
    assert nodes == {"nodes": []}
    assert requested == ["http://wled-kitchen.local/json/nodes"]
    await device.async_shutdown()
