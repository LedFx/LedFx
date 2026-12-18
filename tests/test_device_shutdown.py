"""Device.async_shutdown stops a device's output, then drains its
background work, in that order, for every device."""

import asyncio
import time
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray
from typing_extensions import override

from ledfx.devices import Device, DeviceManager
from ledfx.devices.dummy import DummyDevice
from ledfx.utils import BaseRegistry
from tests.test_utilities.fake_ledfx import fake_ledfx


@BaseRegistry.no_registration
class OutputDevice(Device):
    """A device whose output needs stopping at shutdown."""

    def __init__(self, ledfx: MagicMock, steps: list[str]) -> None:
        super().__init__(ledfx, Device.Config.model_validate({"name": "output"}))
        self.steps = steps

    def flush(self, data: NDArray[np.generic]) -> None:
        pass

    @override
    async def _stop_output(self) -> None:
        self.steps.append("stop output")


@BaseRegistry.no_registration
class DrainingDevice(OutputDevice):
    """A subclass that adds background work, and overrides only _drain."""

    @override
    async def _drain(self) -> None:
        self.steps.append("drain")


async def test_shutdown_stops_the_output_before_draining() -> None:
    steps: list[str] = []
    device = DrainingDevice(MagicMock(), steps)
    await device.async_shutdown()
    assert steps == ["stop output", "drain"]


async def test_a_device_without_hooks_shuts_down_quietly() -> None:
    @BaseRegistry.no_registration
    class PlainDevice(Device):
        def flush(self, data: NDArray[np.generic]) -> None:
            pass

    device = PlainDevice(MagicMock(), Device.Config.model_validate({"name": "plain"}))
    await device.async_shutdown()


async def drain_for_a_while(device: DummyDevice) -> None:
    """A drain that takes 0.3 s, as Hue's can while a zone stops."""
    await asyncio.sleep(0.3)


async def test_devices_shut_down_together(monkeypatch: pytest.MonkeyPatch) -> None:
    # Each device waits up to its own timeout: three slow ones take as
    # long as one, not three times as long.
    monkeypatch.setattr(DummyDevice, "_drain", drain_for_a_while)
    ledfx = fake_ledfx()
    ledfx.loop = asyncio.get_running_loop()
    manager = DeviceManager(ledfx)
    for number in range(3):
        manager.create(
            id=f"strip-{number}",
            type="dummy",
            config={"name": f"strip {number}", "pixel_count": 1},
            ledfx=ledfx,
        )
    started = time.monotonic()
    await manager.async_shutdown_devices()
    assert time.monotonic() - started < 0.6
