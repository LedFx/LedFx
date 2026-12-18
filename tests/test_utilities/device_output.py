"""Helpers for tests of devices whose output an OutputSupervisor opens
and closes on the event loop."""

import asyncio
from unittest.mock import MagicMock

from ledfx.devices import Device
from ledfx.devices.output_supervisor import OutputT

# Seconds a test waits for a supervisor to settle before it fails.
SETTLE_TIMEOUT_S = 2.0


def device_core() -> MagicMock:
    """A core for a device under test: the test's running loop, its
    default executor, and no virtuals. Call it from an async test."""
    core = MagicMock()
    core.loop = asyncio.get_running_loop()
    core.thread_executor = None
    core.virtuals = dict[str, object]()
    return core


async def settle(device: Device[OutputT]) -> None:
    """Wait until the device's supervisor has opened or closed what
    activate, deactivate or a config change asked for."""
    finished = await device.wait_until_output_settles(SETTLE_TIMEOUT_S)
    assert finished, f"{device.name}: the output supervisor did not settle"
