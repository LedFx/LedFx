"""Native packet devices that send to capture senders: they record each
packet instead of sending it, so a test can read what would go on the
wire. Each capture device keeps every sender it built (built), so a test
can tell which one the device sends through (sender_that_receives)."""

import itertools
from collections.abc import Sequence
from contextlib import ExitStack
from ipaddress import IPv4Address
from typing import Protocol, TypeVar
from unittest.mock import MagicMock, patch

import numpy as np
from led_protocols import (
    DDPSender,
    E131Sender,
    OPCSender,
    OSCSender,
    SharedArtNetSender,
    SharedE131Sender,
    UDPRealtimeSender,
)
from led_protocols.e131 import ChannelLayout, E131Destinations
from numpy.typing import NDArray
from typing_extensions import override

from ledfx.devices import Device
from ledfx.devices.artnet import ArtNetDevice
from ledfx.devices.context import DeviceContext
from ledfx.devices.ddp import DDPDevice
from ledfx.devices.e131 import (
    E131Device,
    E131Output,
    SharedE131Output,
)
from ledfx.devices.native_packet import PacedOutput
from ledfx.devices.open_pixel_control import OpenPixelControl
from ledfx.devices.osc import OSCServerDevice
from ledfx.devices.udp import UDPRealtimeDevice
from ledfx.devices.wled import WLEDDevice, WLEDSender
from ledfx.utils import BaseRegistry
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import settle, wait_for_sends


@BaseRegistry.no_registration
class CaptureArtNet(ArtNetDevice):
    def __init__(self, context: DeviceContext, config: ArtNetDevice.Config) -> None:
        super().__init__(context, config)
        # Every sender it opened, oldest first. None while it shares another's.
        self.built: list[SharedArtNetSender] = []

    @override
    def _open_sender(self, destination: IPv4Address, sync: bool) -> SharedArtNetSender:
        sender = SharedArtNetSender._test_sender(
            destination=destination,
            port=self.config.port,
            sync=sync,
            mode="capture",
        )
        self.built.append(sender)
        return sender


@BaseRegistry.no_registration
class CaptureOPC(OpenPixelControl):
    """Its sync_mode has to be UDP: TCP has no sender."""

    def __init__(self, context: DeviceContext, config: OpenPixelControl.Config) -> None:
        super().__init__(context, config)
        # Every sender built, oldest first.
        self.built: list[OPCSender] = []

    @override
    def _make_sender(self, destination: IPv4Address) -> OPCSender:
        sender = OPCSender._test_sender(
            self.config.pixel_count,
            destination=destination,
            channel=self.config.channel,
            mode="capture",
        )
        self.built.append(sender)
        return sender


@BaseRegistry.no_registration
class CaptureOSC(OSCServerDevice):
    def __init__(self, context: DeviceContext, config: OSCServerDevice.Config) -> None:
        super().__init__(context, config)
        # Every sender built, oldest first.
        self.built: list[OSCSender] = []

    @override
    def _make_sender(self, destination: IPv4Address) -> PacedOutput[OSCSender]:
        sender = OSCSender._test_sender(
            destination=destination,
            port=self.config.port,
            pixel_count=self.config.pixel_count,
            path=self.config.path,
            starting_addr=self.config.starting_addr,
            send_type=self.config.send_type,
            mode="capture",
        )
        self.built.append(sender)
        return PacedOutput(sender)


class CapturedE131Senders:
    """Stands in for SharedE131Sender (patch it with this object): builds capture
    senders. Keeps every one built, and where each sends, oldest first."""

    def __init__(self) -> None:
        self.built: list[SharedE131Sender] = []
        self.destinations: list[E131Destinations] = []

    def __call__(
        self, destinations: E131Destinations, *, source_name: str
    ) -> SharedE131Sender:
        sender = SharedE131Sender._test_sender(
            destinations, source_name=source_name, mode="capture"
        )
        self.built.append(sender)
        self.destinations.append(destinations)
        return sender


class SocketE131Senders:
    """Stands in for E131Sender, whose unicast sends to the sACN port
    unless told otherwise: its unicast senders send to port."""

    def __init__(self, port: int) -> None:
        self.port = port

    def unicast(
        self,
        layout: ChannelLayout,
        destination: IPv4Address,
        *,
        source_name: str,
        priority: int,
    ) -> E131Sender:
        return E131Sender.unicast(
            layout,
            destination,
            port=self.port,
            source_name=source_name,
            priority=priority,
        )


class SocketSharedE131Senders:
    """Stands in for SharedE131Sender: its unicast senders send to port."""

    def __init__(self, port: int) -> None:
        self.port = port

    def __call__(
        self, destinations: E131Destinations, *, source_name: str
    ) -> SharedE131Sender:
        assert destinations.receiver is not None
        address, _sacn_port = destinations.receiver
        return SharedE131Sender(
            E131Destinations((address, self.port)), source_name=source_name
        )


@BaseRegistry.no_registration
class CaptureE131(E131Device):
    def __init__(self, context: DeviceContext, config: E131Device.Config) -> None:
        super().__init__(context, config)
        # Every sender it opened, oldest first. None while it shares another's.
        self.built: list[SharedE131Sender] = []

    @override
    def _open_sender(
        self, destination: IPv4Address | None, priority: int
    ) -> SharedE131Output:
        senders = CapturedE131Senders()
        with patch("ledfx.devices.e131.SharedE131Sender", senders):
            output = super()._open_sender(destination, priority)
        self.built += senders.built
        return output


CaptureDevice = CaptureArtNet | CaptureOPC | CaptureOSC | CaptureE131
CaptureDeviceT = TypeVar("CaptureDeviceT", bound=CaptureDevice)

NativeDevice = (
    ArtNetDevice
    | DDPDevice
    | E131Device
    | OpenPixelControl
    | OSCServerDevice
    | UDPRealtimeDevice
)
NativeSender = (
    DDPSender
    | E131Sender
    | OPCSender
    | OSCSender
    | SharedArtNetSender
    | SharedE131Sender
    | UDPRealtimeSender
)


NativeSenderT = TypeVar("NativeSenderT", bound=NativeSender)


class FlushTarget(Protocol):
    """A device a test flushes frames to."""

    @property
    def pixel_count(self) -> int: ...

    def flush(self, data: NDArray[np.generic]) -> None: ...


# Each probe flushes a frame unlike the one before, so a sender that sends
# an unchanged frame only as a keepalive (UDP realtime, OSC) still sends it.
_probe_values = itertools.cycle(range(1, 256))


def sender_that_receives(
    device: FlushTarget, senders: Sequence[NativeSenderT]
) -> NativeSenderT | None:
    """Flush a frame to device, and return which of senders (the senders
    the device built) it sent the frame with: the sender the device sends
    through now. None if it sent with none of them: no output is open."""
    with ExitStack() as watching:
        send_calls: list[MagicMock] = []
        for sender in senders:
            watched_send = patch.object(sender, "send", wraps=sender.send)
            send_calls.append(watching.enter_context(watched_send))
        device.flush(np.full((device.pixel_count, 3), next(_probe_values)))
        if isinstance(device, Device):
            wait_for_sends(device)
    for sender, send in zip(senders, send_calls, strict=True):
        if send.called:
            return sender
    return None


@BaseRegistry.no_registration
class RecordingArtNet(ArtNetDevice):
    """An Art-Net device that builds real senders, and keeps every one it
    built, oldest first."""

    def __init__(self, context: DeviceContext, config: ArtNetDevice.Config) -> None:
        super().__init__(context, config)
        self.built: list[SharedArtNetSender] = []

    @override
    def _open_sender(self, destination: IPv4Address, sync: bool) -> SharedArtNetSender:
        sender = super()._open_sender(destination, sync)
        self.built.append(sender)
        return sender


@BaseRegistry.no_registration
class RecordingWLED(WLEDDevice):
    """A WLED device that keeps every sender it builds (unwrapped),
    oldest first."""

    def __init__(self, context: DeviceContext, config: WLEDDevice.Config) -> None:
        super().__init__(context, config)
        self.built: list[NativeSender] = []

    @override
    def _make_sender(self, destination: IPv4Address) -> WLEDSender:
        sender = super()._make_sender(destination)
        self.built.append(native_sender(sender))
        return sender


def native_sender(
    sender: NativeSender
    | PacedOutput[OSCSender]
    | PacedOutput[UDPRealtimeSender]
    | E131Output,
) -> NativeSender:
    """The native sender itself, out of the adapter a device wraps it in."""
    if isinstance(sender, PacedOutput | E131Output):
        return sender.sender
    return sender


async def make_device(
    cls: type[CaptureDeviceT], pixels: int, **settings: object
) -> CaptureDeviceT:
    """An active capture device at 127.0.0.1, its output open. Call it
    from an async test, and shut the device down at the end."""
    return await open_device(cls, device_context(), pixels, **settings)


async def open_device(
    cls: type[CaptureDeviceT],
    context: DeviceContext,
    pixels: int,
    **settings: object,
) -> CaptureDeviceT:
    """make_device on context, which other devices can have too."""
    device = cls(
        context,
        cls.Config.model_validate(
            {
                "name": "test",
                "ip_address": "127.0.0.1",
                "pixel_count": pixels,
                **settings,
            }
        ),
    )
    device._virtuals_objs = []
    device.activate()
    await settle(device)
    return device


def capture_packets(device: CaptureDevice) -> list[bytes]:
    """The packets the newest sender the device built has recorded."""
    return [packet for packet, _ in device.built[-1]._engine.captures()]
