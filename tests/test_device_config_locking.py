"""Device publication must not block rendering behind a virtual callback."""

import asyncio
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from types import TracebackType
from unittest.mock import MagicMock, patch

import numpy as np

from ledfx.configuration.models import VirtualConfig
from ledfx.devices.artnet import ArtNetDevice
from ledfx.events import DeviceGeometryChangedEvent, Event
from ledfx.virtuals import Virtual
from tests.test_utilities.device_output import device_core, settle
from tests.test_utilities.fake_ledfx import core_device_frames


async def test_artnet_render_sends_while_configuration_waits_for_virtual() -> None:
    core = device_core()
    core.virtuals = MagicMock()
    rendering, callback = threading.Event(), threading.Event()

    class BoundedLock:
        def __init__(self) -> None:
            self.lock = threading.Lock()

        def __enter__(self) -> None:
            assert self.lock.acquire(timeout=2), "configuration/render lock cycle"

        def __exit__(
            self,
            exc_type: type[BaseException] | None,
            exc: BaseException | None,
            traceback: TracebackType | None,
        ) -> None:
            self.lock.release()

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(2)
        device = ArtNetDevice(
            core,
            ArtNetDevice.Config.model_validate(
                {
                    "name": "Art-Net",
                    "ip_address": "127.0.0.1",
                    "port": receiver.getsockname()[1],
                    "pixel_count": 1,
                    "packet_size": 6,
                }
            ),
        )
        device.__dict__["_id"] = "device"
        device._virtuals_objs = []
        virtual = Virtual(
            core,
            VirtualConfig.model_validate({"name": "attached"}),
            device_frames=core_device_frames(core),
        )
        virtual.__dict__["_id"] = "attached"
        virtual.is_device = device.id
        virtual._segments = [[device.id, 0, 0, False]]
        core.devices.get.return_value = device
        core.config_store.virtual_entry.return_value = None
        core.virtuals.__iter__.return_value = (virtual.id,)
        core.virtuals.get.return_value = virtual
        lock = BoundedLock()

        def report_geometry(event: Event) -> None:
            # The device's callback into the virtuals is now this event.
            if isinstance(event, DeviceGeometryChangedEvent):
                callback.set()

        core.events.fire_event.side_effect = report_geometry

        def render() -> None:
            with lock:
                rendering.set()
                assert callback.wait(2)
                # Match the renderer: it owns Virtual.lock while sending pixels.
                # The new configuration has committed before its callback starts.
                device.flush(np.full((2, 3), 73, dtype=np.uint8))

        device.activate()
        await settle(device)
        try:
            with (
                patch.object(virtual, "lock", lock),
                ThreadPoolExecutor(max_workers=2) as executor,
            ):
                rendered = executor.submit(render)
                assert rendering.wait(2)
                configured = executor.submit(device.update_config, {"pixel_count": 2})
                await asyncio.wait_for(asyncio.wrap_future(configured), 4)
                await asyncio.wait_for(asyncio.wrap_future(rendered), 4)
            assert callback.is_set() and device.pixel_count == 2
            # The frame rendered during the change was dropped: the output
            # open then was for one pixel. Once the output for two pixels
            # is open, a frame reaches the wire.
            await settle(device)
            device.flush(np.full((2, 3), 73, dtype=np.uint8))
            while True:
                packet = receiver.recv(1024)
                if packet[18:] == bytes([73] * 6):
                    break
            assert packet[:8] == b"Art-Net\x00"
        finally:
            device.deactivate()
            await settle(device)
