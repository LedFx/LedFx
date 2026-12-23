"""Helpers for tests of devices whose output an OutputSupervisor opens
and closes on the event loop."""

import asyncio
import socket
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import Protocol

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.devices import Device
from ledfx.devices.output_supervisor import OutputT

# Seconds a test waits for a supervisor to settle before it fails: more
# than a machine busy with other test runs has been seen to need. A test
# whose supervisor settles does not wait it out.
SETTLE_TIMEOUT_S = 10.0
# Retry delays short enough for a test to wait out, growing as the real
# ones do.
FAST_RETRY_DELAYS = (0.05, 0.1, 0.2)


def use_fast_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have the devices built from here on retry their output (and their
    background prepare) after FAST_RETRY_DELAYS, not after seconds."""
    monkeypatch.setattr(
        "ledfx.devices.output_supervisor.RETRY_DELAYS", FAST_RETRY_DELAYS
    )


@contextmanager
def udp_receiver(port: int = 0) -> Generator[socket.socket, None, None]:
    """A UDP socket open on 127.0.0.1, at port or at a free one: a device
    that takes frames. Sends to a port nobody has open are refused, and
    show the device offline."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", port))
        receiver.settimeout(1)
        yield receiver


class SupervisedDevice(Protocol):
    """Any Device: its supervisor opens and closes its output."""

    @property
    def name(self) -> str: ...

    async def wait_until_output_settles(self, timeout: float) -> bool: ...


def wait_for_sends(device: Device[OutputT]) -> None:
    """Wait until the frames a device was handed have gone out, or were
    dropped: a device whose sends can wait (SENDS_CAN_WAIT) sends from a
    thread of its own. Returns at once for one that sends in flush."""
    sender = device._frame_sender
    if sender is not None:
        assert sender.wait_until_sent(SETTLE_TIMEOUT_S), (
            f"{device.name}: the sender did not send its frames"
        )


def flush_and_wait(device: Device[OutputT], frame: NDArray[np.generic]) -> None:
    """Send frame, and wait until it has gone out (see wait_for_sends)."""
    device.flush(frame)
    wait_for_sends(device)


async def settle(device: SupervisedDevice) -> None:
    """Wait until the device's supervisor has opened or closed what
    activate, deactivate or a config change asked for."""
    finished = await device.wait_until_output_settles(SETTLE_TIMEOUT_S)
    assert finished, f"{device.name}: the output supervisor did not settle"


async def wait_until(condition: Callable[[], bool]) -> None:
    """Wait for something that happens on a timer or on another thread. After
    a fixed sleep it may not have happened yet: on a busy machine a timer of
    0.25 s has fired once in 0.9 s."""
    async with asyncio.timeout(SETTLE_TIMEOUT_S):
        while not condition():
            await asyncio.sleep(0.005)


def reason_offline(device: Device[OutputT]) -> str:
    """What the device tells people about why it is offline."""
    trouble = device.trouble
    assert trouble is not None and not device.online
    return trouble.reason
