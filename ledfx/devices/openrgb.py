import asyncio
import logging
import socket
from ipaddress import IPv4Address
from typing import Annotated

import numpy as np
from ledfx_senders.encoders import encode_openrgb
from numpy.typing import NDArray
from openrgb.orgb import Device as OpenRGBServerDevice
from openrgb.utils import ControllerParsingError, SDKVersionError
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import X_REQUIRED, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import NetworkedDevice
from ledfx.devices.context import DeviceContext
from ledfx.devices.output_supervisor import (
    OpenAttempt,
    OutputLost,
    OutputNotReady,
    OutputUnsupported,
)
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
    if not any(mode.name.lower() == "direct" for mode in device.modes):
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


class OpenRGB(NetworkedDevice[OpenRGBOutput]):
    """OpenRGB protocol device support"""

    NAME = "OpenRGB"

    class Config(NetworkedDevice.Config):
        name: str = Field(
            description="Friendly name for the device",
            json_schema_extra={X_REQUIRED: True},
        )
        openrgb_id: Annotated[int, OutputSetting()] = Field(
            0,
            description="ID of OpenRGB device (within OpenRGB).",
            ge=0,
            json_schema_extra={X_REQUIRED: True},
        )
        pixel_count: int = Field(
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
        create_segments: bool = Field(
            False, description="Create a virtual for each OpenRGB zone"
        )

    config = TypedConfig(Config)

    def __init__(self, context: DeviceContext, config: Config) -> None:
        super().__init__(context, config)
        self._device_type = "OpenRGB"
        self._zones: list[tuple[str, int, int]] = []

    def _read_layout(self) -> tuple[int, list[tuple[str, int, int]]]:
        """Read the LED count and the (name, start, length) of each zone. Blocking."""
        client = EndingOpenRGBClient(
            str(self.config.ip_address), self.config.port, self.name, PROTOCOL_VERSION
        )
        try:
            device = client.devices[self.config.openrgb_id]
            return len(device.leds), self._zone_layout(device)
        finally:
            client.disconnect()

    @staticmethod
    def _zone_layout(device: OpenRGBServerDevice) -> list[tuple[str, int, int]]:
        """(name, start, length) of each zone; a zone starts at its first LED's id."""
        return [(z.name, z.leds[0].id, len(z.leds)) for z in device.zones if z.leds]

    @override
    async def async_initialize(self) -> None:
        await super().async_initialize()
        try:
            led_count, self._zones = await asyncio.to_thread(self._read_layout)
        except (
            OSError,
            IndexError,
            SDKVersionError,
            ControllerParsingError,
        ) as e:
            _LOGGER.warning(
                "OpenRGB %s: could not read device layout from %s:%s: %s",
                self.name,
                self.config.ip_address,
                self.config.port,
                e,
            )
            return
        if led_count > 0:
            self._set_config_values(pixel_count=led_count)

    @override
    async def add_postamble(self) -> None:
        if not (
            self.config.create_segments or self._ledfx.config.openrgb_create_segments
        ):
            return
        zones = [z for z in self._zones if z[2] > 0]
        if len(zones) < 2:
            return
        for name, start, length in zones:
            self.sub_v(name, self.config.icon_name, [[start, start + length - 1]], 1)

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
        return await self._run_blocking(
            connect_to_server,
            str(destination),
            port,
            self.name,
            openrgb_id,
            discard=OpenRGBOutput.close,
        )
