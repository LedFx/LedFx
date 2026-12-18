"""Address resolution every NetworkedDevice inherits: a lookup's result is
published only while the address it looked up is still the device's."""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch

import numpy as np
from numpy.typing import NDArray

from ledfx.devices import NetworkedDevice
from ledfx.utils import BaseRegistry


@BaseRegistry.no_registration
class PlainNetworkedDevice(NetworkedDevice):
    """A networked device with no resolution of its own, as Govee or OpenRGB."""

    def flush(self, data: NDArray[np.generic]) -> None:
        pass


def plain_device(address: str) -> PlainNetworkedDevice:
    core = MagicMock()
    core.loop = asyncio.get_running_loop()
    config = PlainNetworkedDevice.Config.model_validate(
        {"name": "plain", "ip_address": address}
    )
    device = PlainNetworkedDevice(core, config)
    device._destination = None
    return device


async def test_a_lookup_publishes_the_resolved_address() -> None:
    device = plain_device("first.local")
    resolved = MagicMock()
    with patch("ledfx.devices.resolve_destination", return_value="10.0.0.1"):
        await device.resolve_address(resolved)
    assert device.destination == "10.0.0.1"
    assert device.is_online()
    resolved.assert_called_once()


async def test_a_lookup_superseded_by_a_new_address_does_not_publish() -> None:
    device = plain_device("first.local")
    lookup_started, release_lookup = asyncio.Event(), asyncio.Event()

    async def slow_lookup(*args: object) -> str:
        lookup_started.set()
        await release_lookup.wait()
        return "10.0.0.1"

    resolved = MagicMock()
    with patch("ledfx.devices.resolve_destination", side_effect=slow_lookup):
        lookup = asyncio.create_task(device.resolve_address(resolved))
        await lookup_started.wait()
        device.update_config({"ip_address": "second.local"})
        release_lookup.set()
        await lookup
    assert device._destination is None
    resolved.assert_not_called()


async def test_a_failed_lookup_marks_the_device_offline() -> None:
    device = plain_device("missing.local")
    with patch(
        "ledfx.devices.resolve_destination", side_effect=ValueError("DNS failed")
    ):
        await device.resolve_address()
    assert not device.is_online()


def test_every_networked_device_updates_its_config_under_its_device_lock() -> None:
    core = MagicMock()
    config = PlainNetworkedDevice.Config.model_validate(
        {"name": "plain", "ip_address": "first.local"}
    )
    device = PlainNetworkedDevice(core, config)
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
