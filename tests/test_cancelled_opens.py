"""An open that the core cancels at shutdown, while a worker still connects:
what the worker then opened is closed, not left on."""

import asyncio
import threading
from collections.abc import Callable
from typing import TypeVar
from unittest.mock import MagicMock, patch

import numpy as np
import xled

from ledfx.devices import Device
from ledfx.devices.launchpad import LaunchpadDevice, LaunchpadModel
from ledfx.devices.launchpad_lib import LaunchpadBase
from ledfx.devices.openrgb import OpenRGB, OpenRGBOutput
from ledfx.devices.output_supervisor import OutputT
from ledfx.devices.twinkly_squares import TwinklySquaresDevice
from ledfx.devices.zengee import ZenggeDevice, ZenggeOutput
from tests.test_utilities.device_context import device_context

ConnectedT = TypeVar("ConnectedT")


class HeldConnect:
    """A connect that a test lets finish after its waiter was cancelled."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()

    def returning(self, output: ConnectedT) -> Callable[..., ConnectedT]:
        def connect(*_: object) -> ConnectedT:
            self.entered.set()
            assert self.release.wait(3), "the test did not release the connect"
            return output

        return connect


async def cancel_while_opening(device: Device[OutputT], connect: HeldConnect) -> None:
    """Activate device, and cancel its open as the core does at shutdown."""
    device.activate()
    assert await asyncio.to_thread(connect.entered.wait, 2)
    opening = asyncio.all_tasks() - {asyncio.current_task()}
    for task in opening:
        task.cancel()
    await asyncio.sleep(0.05)
    connect.release.set()
    await asyncio.wait(opening, timeout=2)


async def test_a_zengge_bulb_connected_too_late_is_turned_off() -> None:
    config = {"name": "bulb", "ip_address": "127.0.0.1"}
    device = ZenggeDevice(device_context(), ZenggeDevice.Config.model_validate(config))
    connect, bulb = HeldConnect(), MagicMock()
    with patch(
        "ledfx.devices.zengee.connect_to_bulb",
        connect.returning(ZenggeOutput(bulb, "127.0.0.1")),
    ):
        await cancel_while_opening(device, connect)
    bulb.turnOff.assert_called_once_with()
    bulb.close.assert_called_once_with()


async def test_an_openrgb_server_connected_too_late_is_disconnected() -> None:
    config = {"name": "PC", "ip_address": "127.0.0.1", "pixel_count": 1}
    device = OpenRGB(device_context(), OpenRGB.Config.model_validate(config))
    connect, client = HeldConnect(), MagicMock()
    with patch(
        "ledfx.devices.openrgb.connect_to_server",
        connect.returning(OpenRGBOutput(client, MagicMock())),
    ):
        await cancel_while_opening(device, connect)
    client.disconnect.assert_called_once_with()


async def test_a_launchpad_opened_too_late_is_closed() -> None:
    config = {"name": "pad", "pixel_count": 81, "rows": 9}
    device = LaunchpadDevice(
        device_context(), LaunchpadDevice.Config.model_validate(config)
    )
    connect, pad = HeldConnect(), MagicMock(spec=LaunchpadBase)
    model = LaunchpadModel("Launchpad X", "LPX", 1, pad)
    with patch("ledfx.devices.launchpad.open_launchpad", connect.returning(model)):
        await cancel_while_opening(device, connect)
    pad.Close.assert_called_once_with()


async def test_a_twinkly_switched_too_late_leaves_real_time_mode() -> None:
    config = {"name": "squares", "ip_address": "127.0.0.1"}
    device = TwinklySquaresDevice(
        device_context(), TwinklySquaresDevice.Config.model_validate(config)
    )
    connect, controller = HeldConnect(), MagicMock(spec=xled.HighControlInterface)
    corners = np.array([[-1, 0], [1, 0], [-1, 1], [1, 1]], dtype=np.float32)
    with (
        patch(
            "ledfx.devices.twinkly_squares.read_led_coordinates", return_value=corners
        ),
        patch(
            "ledfx.devices.twinkly_squares.start_real_time",
            connect.returning(controller),
        ),
    ):
        await cancel_while_opening(device, connect)
    controller.set_mode.assert_called_once_with("movie")
