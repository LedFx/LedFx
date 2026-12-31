"""Dummy and Adalight follow the Device lifecycle: activate opens their
output on the loop, and a lost serial port reopens with backoff."""

import asyncio
import logging
import threading
from unittest.mock import patch

import numpy as np
import pytest
import serial
from serial.urlhandler import protocol_loop as loop_port
from typing_extensions import override

from ledfx.devices.adalight import AdalightDevice
from ledfx.devices.dummy import DummyDevice
from ledfx.devices.output_supervisor import OpenAttempt
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import flush_and_wait, settle
from tests.test_utilities.logged import logged

# Seconds a test waits for the first retry, which comes after 1 s.
RETRY_WAIT_S = 3
OUTPUT_LOGGER = "ledfx.devices.output_supervisor"


def adalight(com_port: str = "loop://") -> AdalightDevice:
    """An Adalight device on the test's running loop."""
    config = AdalightDevice.Config.model_validate(
        {"name": "strip", "pixel_count": 1, "com_port": com_port, "baudrate": 115200}
    )
    return AdalightDevice(device_context(), config)


class LoopbackPorts:
    """Opens loop:// ports in place of serial.Serial, and keeps them, so
    a test reads what the device wrote."""

    def __init__(self) -> None:
        self.opened: list[serial.SerialBase] = []
        self.write_timeouts: list[float | None] = []

    def open(
        self, port: str, baudrate: int, write_timeout: float | None = None
    ) -> serial.SerialBase:
        loopback = serial.serial_for_url("loop://", baudrate)
        self.opened.append(loopback)
        self.write_timeouts.append(write_timeout)
        return loopback


async def test_dummy_is_online_and_swallows_frames_once_active() -> None:
    device = DummyDevice(
        device_context(),
        DummyDevice.Config.model_validate({"name": "dummy", "pixel_count": 2}),
    )
    device.activate()
    await settle(device)
    assert device.is_active() and device.online
    flush_and_wait(device, np.ones((2, 3)))
    device.deactivate()
    await settle(device)
    assert not device.is_active()


async def test_adalight_opens_its_port_and_sends_frames() -> None:
    device = adalight()
    ports = LoopbackPorts()
    with patch("serial.Serial", side_effect=ports.open):
        device.activate()
        await settle(device)
    port = ports.opened[0]
    flush_and_wait(device, np.array([[1, 2, 3]]))
    frame = b"Ada\0\0\x55\1\2\3"
    assert port.read(len(frame)) == frame
    await device.async_shutdown()
    assert not port.is_open


async def test_the_port_closes_off_the_loop() -> None:
    """Closing a port waits until the bytes written to it are sent: up to
    30 s on Linux, for a board that stopped reading."""
    closed_on: list[threading.Thread] = []

    class RecordingPort(loop_port.Serial):
        @override
        def close(self) -> None:
            closed_on.append(threading.current_thread())
            super().close()

    device = adalight()
    with patch("serial.Serial", return_value=RecordingPort("loop://")):
        device.activate()
        await settle(device)
        await device.async_shutdown()
    assert closed_on and threading.current_thread() not in closed_on


async def test_the_port_opens_with_a_write_timeout() -> None:
    # A stuck write fails (OutputLost) instead of holding the send lock.
    device = adalight()
    ports = LoopbackPorts()
    with patch("serial.Serial", side_effect=ports.open):
        device.activate()
        await settle(device)
    assert ports.write_timeouts[0] is not None and ports.write_timeouts[0] > 0
    await device.async_shutdown()


async def test_a_new_color_order_applies_without_reopening_the_port() -> None:
    # Reopening a serial port resets an Arduino board.
    device = adalight()
    ports = LoopbackPorts()
    with patch("serial.Serial", side_effect=ports.open):
        device.activate()
        await settle(device)
        device.update_config({"color_order": "BGR"})
        await settle(device)
    port = ports.opened[0]
    flush_and_wait(device, np.array([[1, 2, 3]]))
    assert len(ports.opened) == 1
    frame_in_bgr = b"Ada\0\0\x55\3\2\1"
    assert port.read(len(frame_in_bgr)) == frame_in_bgr
    await device.async_shutdown()


async def test_without_a_port_the_device_waits_for_one(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = adalight("")
    ports = LoopbackPorts()
    with (
        patch("serial.Serial", side_effect=ports.open),
        caplog.at_level(logging.DEBUG),
    ):
        device.activate()
        await settle(device)
        await asyncio.sleep(1.5)  # past the first retry delay
        await settle(device)
    assert ports.opened == [] and not device.online
    assert len(logged(caplog, OUTPUT_LOGGER)) == 1
    assert logged(caplog, OUTPUT_LOGGER, logging.DEBUG) == []  # a retry that fails
    await device.async_shutdown()


async def test_a_lost_serial_port_is_reopened() -> None:
    device = adalight()
    ports = LoopbackPorts()
    with patch("serial.Serial", side_effect=ports.open):
        device.activate()
        await settle(device)
        lost = ports.opened[0]
        lost.close()  # unplugged: the next write fails
        flush_and_wait(device, np.array([[1, 2, 3]]))
        assert not device.online
        # Reopened after the first retry delay.
        async with asyncio.timeout(RETRY_WAIT_S):
            while len(ports.opened) < 2:
                await asyncio.sleep(0.01)
        await settle(device)
        # Online again once a frame goes through the reopened port.
        assert not device.online
        flush_and_wait(device, np.array([[1, 2, 3]]))
        assert device.online
    assert device.is_active() and len(ports.opened) == 2
    assert ports.opened[1].is_open
    await device.async_shutdown()


async def test_a_port_whose_open_is_cancelled_is_closed() -> None:
    """The core cancels every task still running once its wait for the
    devices is over: a port that opens after that has nothing to own it."""
    device = adalight()
    ports = LoopbackPorts()
    opening, let_it_open = threading.Event(), threading.Event()

    def open_slowly(
        port: str, baudrate: int, write_timeout: float | None = None
    ) -> serial.SerialBase:
        opening.set()
        assert let_it_open.wait(2), "the test did not let the port open"
        return ports.open(port, baudrate, write_timeout)

    with patch("serial.Serial", side_effect=open_slowly):
        opened = asyncio.create_task(
            device._connect(OpenAttempt(device._supervisor.config_ticket()))
        )
        assert await asyncio.to_thread(opening.wait, 2)
        opened.cancel()
        let_it_open.set()
        with pytest.raises(asyncio.CancelledError):
            await opened
    assert not ports.opened[0].is_open


async def test_a_missing_serial_port_takes_the_device_offline_and_is_retried() -> None:
    device = adalight("/dev/missing")
    with patch("serial.Serial", side_effect=serial.SerialException("no such port")):
        device.activate()
        await settle(device)
    assert device.is_active() and not device.online
    ports = LoopbackPorts()
    with patch("serial.Serial", side_effect=ports.open):
        device.update_config({"com_port": "loop://"})
        await settle(device)
    assert device.online and ports.opened[0].is_open
    await device.async_shutdown()
