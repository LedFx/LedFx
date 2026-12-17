import asyncio
import logging
import socket

import numpy as np
from ledfx_senders.encoders import encode_openrgb
from openrgb import OpenRGBClient
from openrgb.orgb import Device
from openrgb.utils import ControllerParsingError, SDKVersionError
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import X_REQUIRED
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import NetworkedDevice

_LOGGER = logging.getLogger(__name__)


class OpenRGB(NetworkedDevice):
    """OpenRGB protocol device support"""

    class Config(NetworkedDevice.Config):
        name: str = Field(
            description="Friendly name for the device",
            json_schema_extra={X_REQUIRED: True},
        )
        openrgb_id: int = Field(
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
        port: int = Field(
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

    def __init__(self, ledfx, config):
        """
        Initializes an OpenRGB device.

        Args:
            ledfx (LedFx): The main LedFx instance.
            config (dict): The configuration for the OpenRGB device.

        Attributes:
            _ledfx (LedFx): The main LedFx instance.
            ip_address (str): The IP address of the OpenRGB device.
            port (int): The port number of the OpenRGB device.
            openrgb_device_id (int): The ID of the OpenRGB device.
        """
        super().__init__(ledfx, config)
        self._device_type = "OpenRGB"
        self._ledfx = ledfx
        self.ip_address = self.config.ip_address
        self.port = self.config.port
        self.openrgb_device_id = self.config.openrgb_id
        self._zones: list[tuple[str, int, int]] = []

    def _read_layout(self) -> tuple[int, list[tuple[str, int, int]]]:
        """Read the LED count and the (name, start, length) of each zone. Blocking."""
        client = OpenRGBClient(self.ip_address, self.port, self.name, 3)
        try:
            device = client.devices[self.openrgb_device_id]
            return len(device.leds), self._zone_layout(device)
        finally:
            client.disconnect()

    @staticmethod
    def _zone_layout(device: Device) -> list[tuple[str, int, int]]:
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
                self.ip_address,
                self.port,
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

    def activate(self):
        """
        Activates the OpenRGB device.

        This method establishes a connection with the OpenRGB server and checks if the device supports direct mode.
        If the device is not reachable or the device ID is not found, it deactivates the device and sets the online status to False.
        If the device does not support direct mode, it deactivates the device and sets the online status to False.
        Otherwise, it sets the online status to True and calls the superclass's activate method.

        Raises:
            ConnectionRefusedError: If the OpenRGB server is not running or the device is not reachable.
            TimeoutError: If the connection to the OpenRGB server times out.
            IndexError: If the OpenRGB device ID is not found.
        """
        try:
            self.openrgb_device = OpenRGBClient(
                self.ip_address,
                self.port,
                self.name,
                3,  # protocol_version
            )
            self.openrgb_device = self.openrgb_device.devices[self.openrgb_device_id]

        except (ConnectionRefusedError, TimeoutError):
            _LOGGER.warning(
                "OpenRGB server %s:%s not reachable for device %s. Is OpenRGB server running?",
                self.ip_address,
                self.port,
                self.openrgb_device_id,
            )
            self.set_offline()
            return

        except IndexError:
            _LOGGER.warning(
                "Couldn't find OpenRGB device ID: %s", self.openrgb_device_id
            )
            self.set_offline()
            return

        device_supports_direct = False
        for mode in self.openrgb_device.modes:
            if mode.name.lower() == "direct":
                device_supports_direct = True
        if not device_supports_direct:
            _LOGGER.warning(
                "%s doesn't support direct mode - not supported by LedFx.",
                self.openrgb_device_id,
            )
            self.set_offline()
            return
        else:
            self._online = True
            super().activate()

    def deactivate(self):
        """
        Deactivates the OpenRGB device.

        This method overrides the deactivate method of the base class.
        """
        super().deactivate()

    def flush(self, data: np.ndarray):
        """
        Flush LED data to the OpenRGB device.

        Args:
            data (ndarray): The LED data to be flushed.

        Raises:
            AttributeError: If the OpenRGB device is not activated.
            ConnectionAbortedError: If the device connection is aborted.
            ConnectionResetError: If the device connection is reset.
            BrokenPipeError: If there is a broken pipe in the device connection.
        """
        try:
            OpenRGB.send_out(
                self.openrgb_device.comms.sock,
                data,
                self.openrgb_device.id,
            )
        except AttributeError:
            self.activate()

        except (
            ConnectionAbortedError,
            ConnectionResetError,
            BrokenPipeError,
        ) as e:
            # Unexpected device disconnect - deactivate and tell the frontend
            _LOGGER.warning(
                "Device %s connection issue (%s): %s",
                self.name,
                type(e).__name__,
                e,
            )
            self.set_offline()

    @staticmethod
    def send_out(sock: socket.socket, data: np.ndarray, device_id: int):
        """
        Sends the given data to the specified device using the provided socket.

        Args:
            sock (socket.socket): The socket to send the data through.
            data (np.ndarray): The data to be sent.
            device_id (int): The ID of the device to send the data to.
        """
        packet = encode_openrgb(data, device_id)
        # TCP may accept only part of a large frame in one send().
        sock.sendall(packet)
