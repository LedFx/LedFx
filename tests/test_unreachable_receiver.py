"""A device whose receiver is gone shows offline, through the real native
senders: one on loopback whose port closes, and opens again."""

import asyncio
import itertools
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal
from unittest.mock import patch

import numpy as np
import pytest

from ledfx.devices.ddp import DDPDevice
from ledfx.devices.e131 import E131Device
from ledfx.devices.nanoleaf import NanoleafDevice
from ledfx.devices.native_packet import QUIET_BEFORE_REACHABLE_S
from ledfx.devices.udp import UDPRealtimeDevice
from tests.native_sender_helpers import SocketE131Senders
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import settle, udp_receiver
from tests.test_utilities.fake_nanoleaf import TOKEN, running_nanoleaf

ProtocolName = Literal["DDP", "UDP", "E1.31", "Nanoleaf"]
PROTOCOLS: list[ProtocolName] = ["DDP", "UDP", "E1.31", "Nanoleaf"]
StreamingDevice = DDPDevice | UDPRealtimeDevice | E131Device | NanoleafDevice
# Seconds in which a closed port must have been noticed: the OS reports it
# on a later send than the one it refused, once its answer has come back.
NOTICE_TIMEOUT_S = 5.0

# Each frame is unlike the one before: the UDP realtime sender sends an
# unchanged one only as a keepalive.
_levels = itertools.cycle(range(1, 256))


class HandMovedClock:
    """The clock the quiet spell is timed with, moved only by the test."""

    def __init__(self) -> None:
        self.now = 100.0

    def time(self) -> float:
        return self.now


def send_frame(device: StreamingDevice) -> None:
    device.flush(np.full((1, 3), next(_levels)))


@asynccontextmanager
async def streaming_device(
    protocol: ProtocolName, port: int
) -> AsyncIterator[StreamingDevice]:
    """A one-pixel device that streams to port on 127.0.0.1."""
    settings = {"name": "strip", "ip_address": "127.0.0.1", "pixel_count": 1}
    context = device_context()
    async with running_nanoleaf() as panel:
        device: StreamingDevice
        match protocol:
            case "DDP":
                device = DDPDevice(
                    context, DDPDevice.Config.model_validate({**settings, "port": port})
                )
            case "UDP":
                device = UDPRealtimeDevice(
                    context,
                    UDPRealtimeDevice.Config.model_validate({**settings, "port": port}),
                )
            case "E1.31":
                device = E131Device(context, E131Device.Config.model_validate(settings))
            case "Nanoleaf":
                device = NanoleafDevice(
                    context,
                    NanoleafDevice.Config.model_validate(
                        {
                            **settings,
                            "port": panel.port,
                            "udp_port": port,
                            "auth_token": TOKEN,
                            "model": "NL29",
                            "pixel_layout": [{"panelId": 7}],
                        }
                    ),
                )
        with patch("ledfx.devices.e131.E131Sender", SocketE131Senders(port)):
            try:
                device.activate()
                await settle(device)
                yield device
            finally:
                await device.async_shutdown()


@pytest.mark.parametrize("protocol", PROTOCOLS)
async def test_a_device_is_offline_from_its_receiver_closing_until_it_is_back(
    protocol: ProtocolName, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = HandMovedClock()
    monkeypatch.setattr("ledfx.devices.native_packet.reachability_clock", clock.time)
    with udp_receiver() as receiver:
        port = receiver.getsockname()[1]
        async with streaming_device(protocol, port) as device:
            send_frame(device)
            assert receiver.recv(2048) and device.online
            receiver.close()
            async with asyncio.timeout(NOTICE_TIMEOUT_S):
                while device.online:
                    send_frame(device)
                    await asyncio.sleep(0.01)
            with udp_receiver(port) as receiver_back:
                # The first may still report the closed port.
                send_frame(device)
                send_frame(device)
                assert receiver_back.recv(2048)
                clock.now += QUIET_BEFORE_REACHABLE_S - 0.1
                send_frame(device)
                assert not device.online
                clock.now += 0.1
                send_frame(device)
                assert device.online
