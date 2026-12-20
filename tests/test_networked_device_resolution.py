"""Address resolution every NetworkedDevice inherits: an output opens to
the address its lookup found, and a lookup's result is published only
while the address it looked up is still the device's."""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
from unittest.mock import MagicMock, patch

import numpy as np
from numpy.typing import NDArray
from typing_extensions import override

from ledfx.devices import NetworkedDevice, Preparation
from ledfx.devices.context import DeviceContext
from ledfx.devices.output_supervisor import OpenAttempt, OutputNotReady
from ledfx.utils import BaseRegistry
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import settle


class AddressedOutput:
    """An output that remembers where it was opened to."""

    def __init__(self, destination: IPv4Address) -> None:
        self.destination = destination
        self.closed = False
        self.frames: list[NDArray[np.generic]] = []

    def send(self, frame: NDArray[np.generic]) -> None:
        self.frames.append(frame)

    def close(self) -> None:
        self.closed = True


@BaseRegistry.no_registration
class PlainNetworkedDevice(NetworkedDevice[AddressedOutput]):
    """A networked device that only connects, as Govee or OpenRGB."""

    def __init__(self, context: DeviceContext, config: NetworkedDevice.Config) -> None:
        super().__init__(context, config)
        self.opened: list[AddressedOutput] = []
        self.prepared = 0

    @override
    async def _prepare_at(
        self, destination: IPv4Address, preparation: Preparation
    ) -> None:
        self.prepared += 1

    @override
    async def _connect_to(
        self, destination: IPv4Address, attempt: OpenAttempt
    ) -> AddressedOutput:
        output = AddressedOutput(destination)
        self.opened.append(output)
        return output


def plain_device(address: str) -> PlainNetworkedDevice:
    config = PlainNetworkedDevice.Config.model_validate(
        {"name": "plain", "ip_address": address, "pixel_count": 1}
    )
    return PlainNetworkedDevice(device_context(), config)


async def test_a_lookup_publishes_the_resolved_address() -> None:
    device = plain_device("first.local")
    with patch("ledfx.devices.context.look_up", return_value=IPv4Address("10.0.0.1")):
        await device.resolve_address()
    assert device.destination == IPv4Address("10.0.0.1")
    assert device.online


async def test_a_lookup_superseded_by_a_new_address_does_not_publish() -> None:
    device = plain_device("first.local")
    lookup_started, release_lookup = asyncio.Event(), asyncio.Event()

    async def slow_lookup(*args: object) -> IPv4Address:
        lookup_started.set()
        await release_lookup.wait()
        return IPv4Address("10.0.0.1")

    with patch("ledfx.devices.context.look_up", side_effect=slow_lookup):
        lookup = asyncio.create_task(device.resolve_address())
        await lookup_started.wait()
        device.update_config({"ip_address": "second.local"})
        release_lookup.set()
        await lookup
    assert device.destination is None


async def test_a_failed_lookup_marks_the_device_offline() -> None:
    device = plain_device("missing.local")
    with patch(
        "ledfx.devices.context.look_up", side_effect=OutputNotReady("DNS failed")
    ):
        await device.resolve_address()
    assert not device.online


def test_every_networked_device_updates_its_config_under_its_device_lock() -> None:
    config = PlainNetworkedDevice.Config.model_validate(
        {"name": "plain", "ip_address": "first.local"}
    )
    device = PlainNetworkedDevice(MagicMock(), config)
    updated = threading.Event()

    def update() -> None:
        device.update_config({"ip_address": "second.local"})
        updated.set()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with device.device_lock:
            pending = pool.submit(update)
            assert not updated.wait(0.1), "the update did not wait for device_lock"
        pending.result(timeout=2)
    assert device.config.ip_address == "second.local"


async def test_activate_connects_to_the_address_the_lookup_found() -> None:
    device = plain_device("strip.local")
    with patch("ledfx.devices.context.look_up", return_value=IPv4Address("10.0.0.1")):
        device.activate()
        await settle(device)
    assert [output.destination for output in device.opened] == [IPv4Address("10.0.0.1")]
    assert device.destination == IPv4Address("10.0.0.1") and device.online
    device.deactivate()
    await settle(device)
    assert device.opened[0].closed


async def test_an_unresolved_address_is_retried_while_wanted() -> None:
    device = plain_device("strip.local")
    with patch(
        "ledfx.devices.context.look_up", side_effect=OutputNotReady("DNS failed")
    ):
        device.activate()
        await settle(device)
    assert device.opened == [] and not device.online
    assert device.is_active()
    # A lookup that finds the device retries at once, without the backoff.
    with patch("ledfx.devices.context.look_up", return_value=IPv4Address("10.0.0.1")):
        await device.resolve_address()
        await settle(device)
    assert [output.destination for output in device.opened] == [IPv4Address("10.0.0.1")]
    device.deactivate()
    await settle(device)


async def test_a_new_address_prepares_the_device_again_and_reopens() -> None:
    device = plain_device("10.0.0.1")
    device.activate()
    await settle(device)
    device.update_config({"name": "renamed"})
    await settle(device)
    assert device.prepared == 1 and len(device.opened) == 1
    device.update_config({"ip_address": "10.0.0.2"})
    await settle(device)
    assert device.prepared == 2
    assert [output.destination for output in device.opened] == [
        IPv4Address("10.0.0.1"),
        IPv4Address("10.0.0.2"),
    ]
    assert device.opened[0].closed and device.destination == IPv4Address("10.0.0.2")
    device.deactivate()
    await settle(device)


async def test_a_lookup_that_finds_a_new_address_reopens_the_output() -> None:
    device = plain_device("strip.local")
    with patch("ledfx.devices.context.look_up", return_value=IPv4Address("10.0.0.1")):
        device.activate()
        await settle(device)
        await device.resolve_address()
        await settle(device)
    assert len(device.opened) == 1
    with patch("ledfx.devices.context.look_up", return_value=IPv4Address("10.0.0.2")):
        await device.resolve_address()
        # The output open to the old address gets no more frames.
        assert device.destination == IPv4Address("10.0.0.2")
        device.flush(np.ones((1, 3)))
        assert device.opened[0].frames == []
        await settle(device)
    assert [output.destination for output in device.opened] == [
        IPv4Address("10.0.0.1"),
        IPv4Address("10.0.0.2"),
    ]
    assert device.opened[0].closed and device.destination == IPv4Address("10.0.0.2")
    device.deactivate()
    await settle(device)


async def test_a_refresh_that_finds_the_host_at_a_new_address_prepares_it_again() -> (
    None
):
    device = plain_device("strip.local")
    with patch("ledfx.devices.context.look_up", return_value=IPv4Address("10.0.0.1")):
        device.activate()
        await settle(device)
        # The same address again: nothing to probe again.
        await device.resolve_address()
        await settle(device)
    assert device.prepared == 1
    with patch("ledfx.devices.context.look_up", return_value=IPv4Address("10.0.0.2")):
        await device.resolve_address()
        await settle(device)
    # The host now answers at another IP, which may be another device.
    assert device.prepared == 2
    assert [output.destination for output in device.opened] == [
        IPv4Address("10.0.0.1"),
        IPv4Address("10.0.0.2"),
    ]
    device.deactivate()
    await settle(device)


async def test_a_reopen_that_finds_the_host_at_a_new_address_prepares_it_again() -> (
    None
):
    device = plain_device("strip.local")
    with patch("ledfx.devices.context.look_up", return_value=IPv4Address("10.0.0.1")):
        device.activate()
        await settle(device)
        device.deactivate()
        await settle(device)
        device.activate()
        await settle(device)
    assert device.prepared == 1
    device.deactivate()
    await settle(device)
    with patch("ledfx.devices.context.look_up", return_value=IPv4Address("10.0.0.2")):
        device.activate()
        await settle(device)
    assert device.prepared == 2
    assert [output.destination for output in device.opened] == [
        IPv4Address("10.0.0.1"),
        IPv4Address("10.0.0.1"),
        IPv4Address("10.0.0.2"),
    ]
    device.deactivate()
    await settle(device)


async def test_a_lookup_overtaken_by_deactivate_does_not_connect() -> None:
    device = plain_device("strip.local")
    lookup_started, release_lookup = asyncio.Event(), asyncio.Event()

    async def slow_lookup(*args: object) -> IPv4Address:
        lookup_started.set()
        await release_lookup.wait()
        return IPv4Address("10.0.0.1")

    with patch("ledfx.devices.context.look_up", side_effect=slow_lookup):
        device.activate()
        await lookup_started.wait()
        device.deactivate()
        release_lookup.set()
        await settle(device)
    assert device.opened == [] and device.destination is None
