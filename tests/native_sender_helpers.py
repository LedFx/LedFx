"""Native packet devices that send to capture senders: they record each
packet instead of sending it, so a test can read what would go on the
wire."""

from ipaddress import IPv4Address
from typing import TypeVar, overload

from ledfx_senders import (
    ArtNetSender,
    DDPSender,
    E131Sender,
    OPCSender,
    OSCSender,
    UDPRealtimeSender,
)
from typing_extensions import override

from ledfx.devices.addresses import address_text
from ledfx.devices.artnet import ArtNetDevice
from ledfx.devices.ddp import DDPDevice
from ledfx.devices.e131 import (
    E131Device,
    E131Output,
    channel_layout,
    start_e131_output,
)
from ledfx.devices.native_packet import PacedOutput
from ledfx.devices.open_pixel_control import OpenPixelControl
from ledfx.devices.osc import OSCServerDevice
from ledfx.devices.udp import UDPRealtimeDevice
from ledfx.utils import BaseRegistry, extract_uint8_seq
from tests.test_utilities.device_output import device_core, settle


@BaseRegistry.no_registration
class CaptureArtNet(ArtNetDevice):
    @override
    def _make_sender(self, destination: IPv4Address) -> ArtNetSender:
        return ArtNetSender._test_sender(
            destination=address_text(destination),
            port=self.config.port,
            universe=self.config.universe,
            packet_size=self.config.packet_size,
            even_packet_size=self.config.even_packet_size,
            dmx_start_address=self.config.dmx_start_address,
            pixel_count=self.config.pixel_count,
            pixels_per_device=self.config.pixels_per_device,
            pre_amble=bytes(extract_uint8_seq(self.config.pre_amble)),
            post_amble=bytes(extract_uint8_seq(self.config.post_amble)),
            rgb_order=self.config.rgb_order,
            white_mode=self.config.white_mode,
            broadcast=False,
            mode="capture",
        )


@BaseRegistry.no_registration
class CaptureOPC(OpenPixelControl):
    @override
    def _make_sender(self, destination: IPv4Address) -> OPCSender:
        return OPCSender._test_sender(
            self.config.pixel_count,
            destination=address_text(destination),
            channel=self.config.channel,
            mode="capture",
        )


@BaseRegistry.no_registration
class CaptureOSC(OSCServerDevice):
    @override
    def _make_sender(self, destination: IPv4Address) -> PacedOutput[OSCSender]:
        return PacedOutput(
            OSCSender._test_sender(
                destination=address_text(destination),
                port=self.config.port,
                pixel_count=self.config.pixel_count,
                path=self.config.path,
                starting_addr=self.config.starting_addr,
                send_type=self.config.send_type,
                mode="capture",
            )
        )


@BaseRegistry.no_registration
class CaptureE131(E131Device):
    @override
    def _make_sender(self, destination: IPv4Address | None) -> E131Output:
        if destination is None:
            target = "multicast"
        else:
            target = address_text(destination)
        return start_e131_output(
            E131Sender._test_sender(
                channel_layout(self.config),
                mode="capture",
                destination=target,
                source_name=self.name,
            ),
            self._ledfx.loop,
            self._ledfx.thread_executor,
            self.name,
        )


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
    ArtNetSender | DDPSender | E131Sender | OPCSender | OSCSender | UDPRealtimeSender
)


@overload
def published_sender(device: ArtNetDevice) -> ArtNetSender | None: ...
@overload
def published_sender(device: DDPDevice) -> DDPSender | None: ...
@overload
def published_sender(device: E131Device) -> E131Sender | None: ...
@overload
def published_sender(device: OpenPixelControl) -> OPCSender | None: ...
@overload
def published_sender(device: OSCServerDevice) -> OSCSender | None: ...
@overload
def published_sender(device: UDPRealtimeDevice) -> UDPRealtimeSender | None: ...
@overload
def published_sender(device: NativeDevice) -> NativeSender | None: ...
def published_sender(device: NativeDevice) -> NativeSender | None:
    """The native sender the device sends its frames through, or None
    while no output is open for its current config."""
    output = device._supervisor.output
    if output is None:
        return None
    return native_sender(output.sender)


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
    device = cls(
        device_core(),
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


def capture_packets(device: NativeDevice) -> list[bytes]:
    """The packets the device's open capture sender has recorded."""
    sender = published_sender(device)
    assert sender is not None
    return [packet for packet, _ in sender._engine.captures()]
