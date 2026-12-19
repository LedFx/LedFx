"""Helpers for tests of devices whose output an OutputSupervisor opens
and closes on the event loop."""

import asyncio
from typing import Protocol
from unittest.mock import MagicMock

import pytest

# Seconds a test waits for a supervisor to settle before it fails.
SETTLE_TIMEOUT_S = 2.0
# Retry delays short enough for a test to wait out, growing as the real
# ones do.
FAST_RETRY_DELAYS = (0.05, 0.1, 0.2)


def use_fast_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have the devices built from here on retry their output (and their
    background prepare) after FAST_RETRY_DELAYS, not after seconds."""
    monkeypatch.setattr(
        "ledfx.devices.output_supervisor.RETRY_DELAYS", FAST_RETRY_DELAYS
    )


def device_core() -> MagicMock:
    """A core for a device under test: the test's running loop, its
    default executor, and no virtuals. Call it from an async test."""
    core = MagicMock()
    core.loop = asyncio.get_running_loop()
    core.thread_executor = None
    core.virtuals = dict[str, object]()
    return core


class SupervisedDevice(Protocol):
    """Any Device: its supervisor opens and closes its output."""

    @property
    def name(self) -> str: ...

    async def wait_until_output_settles(self, timeout: float) -> bool: ...


async def settle(device: SupervisedDevice) -> None:
    """Wait until the device's supervisor has opened or closed what
    activate, deactivate or a config change asked for."""
    finished = await device.wait_until_output_settles(SETTLE_TIMEOUT_S)
    assert finished, f"{device.name}: the output supervisor did not settle"
