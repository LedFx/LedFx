"""A device whose receiver is gone shows offline, through the real native
senders: one on loopback whose port closes, and opens again."""

import asyncio
import itertools
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Literal
from unittest.mock import patch

import numpy as np
import pytest

from ledfx.devices.ddp import DDPDevice
from ledfx.devices.e131 import E131Device
from ledfx.devices.nanoleaf import NanoleafDevice
from ledfx.devices.native_packet import QUIET_BEFORE_REACHABLE_S
from ledfx.devices.osc import KEEPALIVE_S, OSCServerDevice
from ledfx.devices.udp import UDPRealtimeDevice, keepalive_interval
from ledfx.devices.wled import WLEDDevice
from tests.native_sender_helpers import SocketSharedE131Senders
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import (
    settle,
    udp_receiver,
    use_fast_retries,
)
from tests.test_utilities.fake_nanoleaf import TOKEN, running_nanoleaf
from tests.test_utilities.fake_wled import fake_wled
from tests.test_utilities.ports import port_of_its_own

# "WLED" is a WLED device in UDP mode: in its other modes it streams
# through the DDP or the E1.31 sender.
ProtocolName = Literal["DDP", "UDP", "OSC", "E1.31", "Nanoleaf", "WLED"]
PROTOCOLS: list[ProtocolName] = ["DDP", "UDP", "OSC", "E1.31", "Nanoleaf", "WLED"]
StreamingDevice = (
    DDPDevice
    | UDPRealtimeDevice
    | OSCServerDevice
    | E131Device
    | NanoleafDevice
    | WLEDDevice
)
# Seconds in which a closed port must have been noticed: the OS reports it
# on a later send than the one it refused, once its answer has come back.
NOTICE_TIMEOUT_S = 5.0

# Each frame is unlike the one before: the UDP realtime and OSC senders send
# an unchanged one only as a keepalive.
_levels = itertools.cycle(range(1, 256))


class HandMovedClock:
    """Stands in for the time module in native_packet: the clock the quiet
    spell and the senders' keepalives are timed with, moved only by the
    test."""

    def __init__(self) -> None:
        self.now = 100.0

    def monotonic(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> HandMovedClock:
    clock = HandMovedClock()
    monkeypatch.setattr("ledfx.devices.native_packet.time", clock)
    return clock


def send_frame(device: StreamingDevice) -> None:
    device.flush(np.full((1, 3), next(_levels)))


@asynccontextmanager
async def streaming_device(
    protocol: ProtocolName, port: int, udp_timeout: int = 1
) -> AsyncGenerator[StreamingDevice, None]:
    """A one-pixel device that streams to port on 127.0.0.1. A UDP device
    has udp_timeout as its timeout."""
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
                    UDPRealtimeDevice.Config.model_validate(
                        {**settings, "port": port, "timeout": udp_timeout}
                    ),
                )
            case "OSC":
                device = OSCServerDevice(
                    context,
                    OSCServerDevice.Config.model_validate({**settings, "port": port}),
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
            case "WLED":
                device = WLEDDevice(
                    context,
                    WLEDDevice.Config.model_validate({**settings, "sync_mode": "UDP"}),
                )
                device.sync_modes.udp.port = port
        with (
            patch("ledfx.devices.e131.SharedE131Sender", SocketSharedE131Senders(port)),
            patch("ledfx.devices.wled.WLED", return_value=fake_wled(1)),
        ):
            try:
                device.activate()
                await settle(device)
                yield device
            finally:
                await device.async_shutdown()


@pytest.mark.parametrize("protocol", PROTOCOLS)
async def test_a_device_is_offline_from_its_receiver_closing_until_it_is_back(
    protocol: ProtocolName, clock: HandMovedClock
) -> None:
    port = port_of_its_own()
    with udp_receiver(port) as receiver:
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
                quiet = QUIET_BEFORE_REACHABLE_S
                if isinstance(device, UDPRealtimeDevice):
                    quiet += keepalive_interval(device.config)
                if isinstance(device, OSCServerDevice):
                    quiet += KEEPALIVE_S
                clock.now += quiet - 0.1
                send_frame(device)
                assert not device.online
                clock.now += 0.1
                send_frame(device)
                assert device.online


@pytest.mark.parametrize("protocol", PROTOCOLS)
async def test_a_frame_with_bad_numbers_leaves_the_device_online(
    protocol: ProtocolName,
) -> None:
    port = port_of_its_own()
    with udp_receiver(port):
        async with streaming_device(protocol, port) as device:
            with pytest.raises(ValueError):
                device.flush(np.full((1, 3), np.nan))
            assert device.online


async def stream_static_frame(
    device: StreamingDevice, clock: HandMovedClock, seconds: float
) -> list[bool]:
    """Send one unchanging frame ten times a second, for seconds on clock,
    and return whether the device was online after each."""
    online_after_each: list[bool] = []
    for _ in range(round(seconds * 10)):
        clock.now += 0.1
        device.flush(np.full((1, 3), 7))
        # Time for the OS's answer, and for the supervisor to reopen an
        # output that was given up on. In a thread, as asyncio.sleep takes
        # 16 ms at the least on Windows, and there are a thousand of these.
        await asyncio.to_thread(time.sleep, 0.002)
        online_after_each.append(device.online)
    return online_after_each


# UDP realtime repeats an unchanged frame only as a keepalive, about every half
# timeout, and OSC every KEEPALIVE_S: only those sends can find the port closed.
@pytest.mark.parametrize(
    ("protocol", "two_keepalives_s"),
    [("UDP", 1), ("UDP", 5), ("UDP", 20), ("WLED", 1), ("OSC", 4)],
)
async def test_a_static_frame_keeps_a_device_offline_until_its_receiver_is_back(
    protocol: ProtocolName,
    two_keepalives_s: int,
    clock: HandMovedClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_fast_retries(monkeypatch)
    port = port_of_its_own()
    with udp_receiver(port) as receiver:
        async with streaming_device(protocol, port, two_keepalives_s) as device:
            assert all(await stream_static_frame(device, clock, 1))
            receiver.close()
            # Two keepalives: the second finds that the first was refused.
            await stream_static_frame(device, clock, two_keepalives_s + 1)
            assert not device.online
            assert not any(await stream_static_frame(device, clock, 60))
            with udp_receiver(port):
                # A keepalive that reports the closed port, then a quiet
                # spell.
                await stream_static_frame(
                    device, clock, two_keepalives_s + QUIET_BEFORE_REACHABLE_S + 1
                )
                assert device.online
                assert all(await stream_static_frame(device, clock, 30))
