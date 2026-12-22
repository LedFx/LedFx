import logging
import socket
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import Annotated

import numpy as np
from ledfx_senders.encoders import encode_openrgb
from numpy.typing import NDArray
from openrgb.orgb import Device as OpenRGBServerDevice
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import X_REQUIRED, InForms, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import NetworkedDevice, SubVirtual
from ledfx.devices.context import DeviceContext
from ledfx.devices.output_supervisor import (
    OpenAttempt,
    OutputError,
    OutputLost,
    OutputNotReady,
    OutputUnsupported,
)
from ledfx.finders import OPENRGB_FINDER
from ledfx.openrgb_client import EndingOpenRGBClient

_LOGGER = logging.getLogger(__name__)

# The OpenRGB SDK protocol version LedFx speaks.
PROTOCOL_VERSION = 3
# Seconds a frame's send may wait for the server to read: a send holds
# the device lock, so a server that stops reading must not hold it (and
# any config edit) for the 10 s the client library allows. A send that
# times out loses the output, which reopens with backoff.
WRITE_TIMEOUT_S = 0.5


def send_out(sock: socket.socket, data: NDArray[np.generic], device_id: int) -> None:
    """Send one frame to an OpenRGB device through the server connection."""
    packet = encode_openrgb(data, device_id)
    # TCP may accept only part of a large frame in one send().
    sock.sendall(packet)


class OpenRGBOutput:
    """A connection to the OpenRGB server, streaming to one of its devices
    in direct mode. Closing it disconnects from the server."""

    def __init__(
        self, client: EndingOpenRGBClient, device: OpenRGBServerDevice
    ) -> None:
        self.client = client
        self.device = device

    def send(self, frame: NDArray[np.generic]) -> None:
        sock = self.device.comms.sock
        if sock is None:
            raise OutputLost("the OpenRGB server connection is closed")
        try:
            send_out(sock, frame, self.device.id)
        except OSError as error:
            raise OutputLost(
                f"OpenRGB connection issue ({type(error).__name__}): {error}"
            ) from error

    def close(self) -> None:
        self.client.disconnect()


def has_direct_mode(device: OpenRGBServerDevice) -> bool:
    """Whether the device shows the colours that it is sent at once, which
    LedFx needs."""
    return any(mode.name.lower() == "direct" for mode in device.modes)


def connect_to_server(
    destination: str, port: int, client_name: str, openrgb_id: int
) -> OpenRGBOutput:
    """Connect to the OpenRGB server and pick the device that streams.
    Blocking: run it in the executor."""
    try:
        client = EndingOpenRGBClient(destination, port, client_name, PROTOCOL_VERSION)
    except OSError as error:
        raise OutputNotReady(
            f"OpenRGB server {destination}:{port} not reachable. "
            f"Is OpenRGB server running? {error}"
        ) from error
    try:
        device = client.devices[openrgb_id]
    except IndexError:
        client.disconnect()
        # The server may not have found the device yet: try again later.
        raise OutputNotReady(
            f"couldn't find OpenRGB device ID {openrgb_id}",
            told="OpenRGB has no device with this ID",
        )
    if device is None:
        client.disconnect()
        raise OutputNotReady(
            f"the server gave no usable answer about device {openrgb_id}",
            told="OpenRGB's description of this device can't be read",
        )
    if not has_direct_mode(device):
        client.disconnect()
        raise OutputUnsupported(
            f"OpenRGB device {openrgb_id} doesn't support direct mode, "
            "which LedFx needs",
            told="This OpenRGB device has no direct mode, which LedFx needs",
        )
    # After discovery, which reads with the library's own timeouts.
    sock = device.comms.sock
    if sock is not None:
        sock.settimeout(WRITE_TIMEOUT_S)
    return OpenRGBOutput(client, device)


@dataclass(frozen=True)
class Zone:
    """A zone of an OpenRGB device: a run of its LEDs."""

    # Its number on the device, which it keeps when it is resized.
    id: int
    name: str
    first_led: int
    led_count: int


def zones_of(device: OpenRGBServerDevice) -> list[Zone]:
    """The zones that have LEDs. The library numbers a zone's LEDs as the
    device does."""
    return [
        Zone(zone.id, zone.name, zone.leds[0].id, len(zone.leds))
        for zone in device.zones
        if zone.leds
    ]


@dataclass(frozen=True)
class Layout:
    """The LEDs of an OpenRGB device, as the server lists them."""

    led_count: int
    zones: list[Zone]


def read_layout(
    destination: str, port: int, client_name: str, openrgb_id: int
) -> Layout:
    """Ask the OpenRGB server for a device's LEDs. Raises as
    connect_to_server. Blocking: run it in the executor."""
    output = connect_to_server(destination, port, client_name, openrgb_id)
    try:
        return Layout(len(output.device.leds), zones_of(output.device))
    finally:
        output.close()


class OpenRGB(NetworkedDevice[OpenRGBOutput]):
    """OpenRGB protocol device support"""

    NAME = "OpenRGB"
    SUMMARY = "Keyboards, fans, RAM and other parts of a computer, through OpenRGB."
    FINDER = OPENRGB_FINDER
    ONLY_COUNT_WHEN_ADDED = ("create_segments",)
    # A TCP send waits for the server.
    SENDS_CAN_WAIT = True

    class Config(NetworkedDevice.Config):
        name: Annotated[str, InForms(help="What you want to call it.")] = Field(
            description="Friendly name for the device",
            json_schema_extra={X_REQUIRED: True},
        )
        openrgb_id: Annotated[
            int,
            OutputSetting(),
            InForms(
                title="Device number in OpenRGB",
                help="Which of the OpenRGB server's devices this is. The first is 0.",
            ),
        ] = Field(
            0,
            description="ID of OpenRGB device (within OpenRGB).",
            ge=0,
            json_schema_extra={X_REQUIRED: True},
        )
        pixel_count: Annotated[
            int,
            InForms(
                title="Number of LEDs",
                help="LedFx asks OpenRGB for it when you add the device. If it changes "
                "in OpenRGB later, change it here, too.",
            ),
        ] = Field(
            1,
            description="Number of individual pixels",
            ge=1,
            json_schema_extra={X_REQUIRED: True},
        )
        port: Annotated[int, OutputSetting()] = Field(
            6742,
            description="Port for the UDP device",
            ge=1,
            le=65535,
            json_schema_extra={X_REQUIRED: True},
        )
        create_segments: Annotated[
            bool,
            InForms(
                title="Also make a light for each zone",
                help="Only when you add the device, and if it has more than one zone.",
            ),
        ] = Field(
            False,
            description="Create a virtual for each OpenRGB zone when the device is added",
        )

    config = TypedConfig(Config)

    def __init__(self, context: DeviceContext, config: Config) -> None:
        super().__init__(context, config)
        self._device_type = "OpenRGB"

    @override
    async def find_sub_virtuals(self) -> list[SubVirtual]:
        """A virtual for each zone (create_segments) of a device with two or
        more. It also stores the LED count that the server reports.

        Both only while the device is added. openrgb_id is a place in the
        server's list, so after a start of OpenRGB it can be another device:
        its size must not change the virtuals that the user has made."""
        layout = await self._ask_for_layout()
        if layout is None:
            return []
        if layout.led_count > 0:
            self._set_config_values(pixel_count=layout.led_count)
        wanted = (
            self.config.create_segments
            or self._context.settings.openrgb_create_segments
        )
        if not wanted or len(layout.zones) < 2:
            return []
        return [
            SubVirtual(
                part=f"zone-{zone.id}",
                name=zone.name,
                icon_name=self.config.icon_name,
                pixel_ranges=[(zone.first_led, zone.first_led + zone.led_count - 1)],
                rows=1,
            )
            for zone in layout.zones
        ]

    async def _ask_for_layout(self) -> Layout | None:
        """What the server says of the device, or None when it doesn't: the
        device is then added with the LED count it was given."""
        try:
            if self.destination is None:
                raise OutputNotReady("its address could not be looked up")
            return await self._run_blocking(
                read_layout,
                str(self.destination),
                self.config.port,
                self.name,
                self.config.openrgb_id,
            )
        except OutputError as reason:
            _LOGGER.warning(
                "Device %s: its LED count and zones were not read, so it has %s "
                "LEDs and no virtuals for its zones. To get them, remove it and "
                "add it again once OpenRGB answers: %s",
                self.name,
                self.pixel_count,
                reason,
            )
            return None

    @override
    async def _connect_to(
        self, destination: IPv4Address, attempt: OpenAttempt
    ) -> OpenRGBOutput:
        """Connect to the OpenRGB server in the executor. Break-before-
        make: the supervisor disconnects the old connection first, and the
        server takes one direct-mode stream per device."""
        with self.device_lock:
            port = self.config.port
            openrgb_id = self.config.openrgb_id
        output = await self._run_blocking(
            connect_to_server,
            str(destination),
            port,
            self.name,
            openrgb_id,
            discard=OpenRGBOutput.close,
        )
        led_count = len(output.device.leds)
        if led_count != self.pixel_count:
            _LOGGER.warning(
                "Device %s has %s pixels in LedFx, but OpenRGB's device %s (%s) has "
                "%s LEDs. Check its OpenRGB ID, or change its pixel count.",
                self.name,
                self.pixel_count,
                openrgb_id,
                output.device.name,
                led_count,
            )
        return output
