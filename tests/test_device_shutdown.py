"""Device.async_shutdown stops a device's output, then drains its
background work, in that order, for every device."""

import asyncio
import logging
import time

import numpy as np
import pytest
from numpy.typing import NDArray
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import Device, DeviceManager, shut_down
from ledfx.devices.context import DeviceContext
from ledfx.devices.dummy import DummyDevice
from ledfx.devices.output_supervisor import OpenAttempt, Output
from ledfx.utils import BaseRegistry
from tests.test_utilities.device_context import context_of_core, device_context
from tests.test_utilities.device_output import settle
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.logged import logged


class StepOutput:
    """An output that sends nowhere."""

    def send(self, frame: NDArray[np.generic]) -> None:
        pass

    def close(self) -> None:
        pass


@BaseRegistry.no_registration
class OutputDevice(Device):
    """A device whose output needs stopping at shutdown."""

    class Config(Device.Config):
        pixel_count: int = Field(1, ge=1)

    config = TypedConfig(Config)

    def __init__(self, context: DeviceContext, steps: list[str]) -> None:
        config = OutputDevice.Config.model_validate({"name": "output"})
        super().__init__(context, config)
        self.steps = steps

    @override
    async def _connect(self, attempt: OpenAttempt) -> Output:
        return StepOutput()

    @override
    async def _disconnect(self, output: Output) -> None:
        self.steps.append("stop output")


@BaseRegistry.no_registration
class DrainingDevice(OutputDevice):
    """A subclass that adds background work, and overrides only _drain."""

    @override
    async def _drain(self) -> None:
        self.steps.append("drain")


async def test_shutdown_stops_the_output_before_draining() -> None:
    steps: list[str] = []
    device = DrainingDevice(device_context(), steps)
    device.activate()
    await settle(device)
    await device.async_shutdown()
    assert steps == ["stop output", "drain"]


async def test_a_device_without_hooks_shuts_down_quietly() -> None:
    @BaseRegistry.no_registration
    class PlainDevice(Device):
        pass

    device = PlainDevice(
        device_context(), Device.Config.model_validate({"name": "plain"})
    )
    await device.async_shutdown()


async def test_devices_shut_down_together(monkeypatch: pytest.MonkeyPatch) -> None:
    # Each device waits up to its own timeout: three slow ones take as
    # long as one, not three times as long. Each drain here ends once all
    # three have begun. One after the other, each gives up instead, before
    # its device's timeout.
    all_draining = asyncio.Barrier(3)
    drained: list[str] = []

    async def drain_with_the_others(device: DummyDevice) -> None:
        async with asyncio.timeout(DummyDevice.SHUTDOWN_TIMEOUT_S / 2):
            await all_draining.wait()
        drained.append(device.id)

    monkeypatch.setattr(DummyDevice, "_drain", drain_with_the_others)
    ledfx = fake_ledfx()
    ledfx.loop = asyncio.get_running_loop()
    manager = DeviceManager(ledfx, context_of_core(ledfx))
    for number in range(3):
        manager.create(
            id=f"strip-{number}",
            type="dummy",
            config={"name": f"strip {number}", "pixel_count": 1},
            context=context_of_core(ledfx),
        )
    await manager.async_shutdown_devices()
    assert sorted(drained) == ["strip-0", "strip-1", "strip-2"]


@BaseRegistry.no_registration
class HungDrainDevice(OutputDevice):
    """A device whose background work never finishes."""

    SHUTDOWN_TIMEOUT_S = 0.1

    @override
    async def _drain(self) -> None:
        await asyncio.Event().wait()


async def test_a_hung_drain_does_not_hold_up_shutdown(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = HungDrainDevice(device_context(), [])
    with caplog.at_level(logging.WARNING, logger="ledfx.devices"):
        # Bounded by the test too, so a regression fails instead of hanging.
        await asyncio.wait_for(shut_down(device), timeout=2)
    assert len(logged(caplog, "ledfx.devices")) == 1


@BaseRegistry.no_registration
class BlockingDrainDevice(OutputDevice):
    """A device whose drain is a blocking call in the executor, which a
    cancel cannot cut short (_run_blocking waits for it)."""

    SHUTDOWN_TIMEOUT_S = 0.1

    @override
    async def _drain(self) -> None:
        await self._run_blocking(time.sleep, 1.0)


async def test_a_blocking_drain_does_not_hold_up_shutdown(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = BlockingDrainDevice(device_context(), [])
    started = time.monotonic()
    with caplog.at_level(logging.WARNING, logger="ledfx.devices"):
        await shut_down(device)
    assert time.monotonic() - started < 0.5
    (warning,) = logged(caplog, "ledfx.devices")
    assert "output" in warning.getMessage()


@BaseRegistry.no_registration
class LateFailingDrainDevice(OutputDevice):
    """A device whose drain outlives its shutdown's deadline, then fails
    once the test lets it go on."""

    SHUTDOWN_TIMEOUT_S = 0.1

    def __init__(self) -> None:
        super().__init__(device_context(), [])
        self.let_drain_finish = asyncio.Event()

    @override
    async def _drain(self) -> None:
        await self.let_drain_finish.wait()
        raise RuntimeError("drain failed late")


async def test_a_shutdown_that_fails_after_its_deadline_names_the_device(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = LateFailingDrainDevice()
    with caplog.at_level(logging.WARNING, logger="ledfx.devices"):
        await shut_down(device)
        device.let_drain_finish.set()
        async with asyncio.timeout(2):
            while "drain failed late" not in caplog.text:
                await asyncio.sleep(0.01)
    failed = logged(caplog, "ledfx.devices")[-1]
    assert failed.exc_info
    assert "output" in failed.getMessage()
