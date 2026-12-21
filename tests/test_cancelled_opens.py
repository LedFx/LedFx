"""An open that the core cancels at shutdown, while a worker still connects:
what the worker then opened is closed, not left on."""

import asyncio
import threading
from collections.abc import Callable
from unittest.mock import MagicMock, patch

from ledfx.devices import Device
from ledfx.devices.openrgb import OpenRGB, OpenRGBOutput
from ledfx.devices.output_supervisor import OutputT
from ledfx.devices.zengee import ZenggeDevice, ZenggeOutput
from tests.test_utilities.device_context import device_context


class HeldConnect:
    """A connect that a test lets finish after its waiter was cancelled."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()

    def returning(self, output: OutputT) -> Callable[..., OutputT]:
        def connect(*_: object) -> OutputT:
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
        "ledfx.devices.zengee.connect_to_bulb", connect.returning(ZenggeOutput(bulb))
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
