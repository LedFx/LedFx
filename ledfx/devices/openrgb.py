import logging
import socket
from collections.abc import Generator
from contextlib import contextmanager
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
from ledfx.devices.output_supervisor import (
    OpenAttempt,
    OutputError,
    OutputLost,
    OutputNotReady,
    OutputUnsupported,
)
from ledfx.finders import OPENRGB_FINDER
from ledfx.messages import Message
from ledfx.openrgb_client import EndingOpenRGBClient, TooManyDevices
from ledfx.openrgb_identity import CHOSEN_BY_NUMBER, Identified, Wanted, identify

_LOGGER = logging.getLogger(__name__)

# The OpenRGB SDK protocol version LedFx speaks.
PROTOCOL_VERSION = 3
# Where OpenRGB's SDK server listens unless it was changed there.
OPENRGB_PORT = 6742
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


class ServerNotReached(OutputNotReady):
    """No OpenRGB server answers."""


class OpenRGBOutput:
    """A connection to the OpenRGB server, streaming to one of its devices
    in direct mode. Closing it disconnects from the server."""

    def __init__(
        self,
        client: EndingOpenRGBClient,
        found: Identified,
    ) -> None:
        self.client = client
        self.found = found
        self.device = found.device

    def send(self, frame: NDArray[np.generic]) -> None:
        sock = self.client.comms.sock
        if sock is None:
            raise OutputLost("the OpenRGB server connection is closed")
        if sock.has_something_to_say():
            # That its list has changed: another device can have this number now.
            raise OutputLost(
                "the OpenRGB server has listed its devices anew, or it has ended",
                told=Message(
                    "openrgb_list_changed", "OpenRGB has refreshed its list of devices."
                ),
            )
        try:
            send_out(sock, frame, self.device.id)
        except OSError as error:
            raise OutputLost(
                f"OpenRGB connection issue ({type(error).__name__}): {error}"
            ) from error

    def close(self) -> None:
        self.client.disconnect()


def has_direct_mode(device: OpenRGBServerDevice) -> bool:
    """Whether the device shows the colors that it is sent at once, which
    LedFx needs."""
    return any(mode.name.lower() == "direct" for mode in device.modes)


def connect_to_server(
    destination: str, port: int, client_name: str, wanted: Wanted
) -> OpenRGBOutput:
    """Connect to the OpenRGB server and pick the device that streams.
    Blocking: run it in the executor."""
    try:
        client = EndingOpenRGBClient(destination, port, client_name, PROTOCOL_VERSION)
    except OSError as error:
        answered = isinstance(error, TooManyDevices)
        raise (OutputNotReady if answered else ServerNotReached)(
            f"OpenRGB server {destination}:{port} not reachable. "
            f"Is OpenRGB server running? {error}"
        ) from error
    found = identify([each for each in client.devices if each is not None], wanted)
    if found is None:
        client.disconnect()
        # The server may not have found the device yet: try again later.
        raise _not_found(client, wanted)
    device = found.device
    if not has_direct_mode(device):
        client.disconnect()
        raise OutputUnsupported(
            f"OpenRGB device {device.id} doesn't support direct mode, which LedFx needs",
            told=Message(
                "openrgb_direct_mode_missing",
                "This OpenRGB device has no direct mode, which LedFx needs.",
            ),
        )
    # After discovery, which reads with the library's own timeouts.
    sock = device.comms.sock
    if sock is not None:
        sock.settimeout(WRITE_TIMEOUT_S)
    return OpenRGBOutput(client, found)


def _not_found(client: EndingOpenRGBClient, wanted: Wanted) -> OutputNotReady:
    if wanted.key not in (None, CHOSEN_BY_NUMBER):
        return OutputNotReady(
            "the OpenRGB server doesn't list the device",
            told=Message(
                "openrgb_device_not_found", "OpenRGB can't find this device right now."
            ),
        )
    if any(each is not None and each.id == wanted.number for each in client.devices):
        return OutputNotReady(
            f"OpenRGB device {wanted.number} is another device of LedFx now",
            told=Message(
                "openrgb_number_in_use",
                "Another LedFx device already has this number in OpenRGB. Change the "
                "number.",
            ),
        )
    if wanted.number < len(client.devices):
        return OutputNotReady(
            f"the server gave no usable answer about device {wanted.number}",
            told=Message(
                "openrgb_device_not_readable",
                "LedFx can't read what OpenRGB says about this device.",
            ),
        )
    return OutputNotReady(
        f"couldn't find OpenRGB device ID {wanted.number}",
        told=Message(
            "openrgb_number_not_found", "OpenRGB has no device with this number."
        ),
    )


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
    # From keys_of.
    key: str | None


def read_layout(
    destination: str, port: int, client_name: str, wanted: Wanted
) -> Layout:
    """Ask the OpenRGB server for a device's LEDs. Raises as
    connect_to_server. Blocking: run it in the executor."""
    output = connect_to_server(destination, port, client_name, wanted)
    try:
        return Layout(
            len(output.device.leds), zones_of(output.device), output.found.key
        )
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
        port: Annotated[
            int,
            OutputSetting(),
            InForms(
                help="The network port that OpenRGB's SDK server listens on. Leave it at "
                "6742 unless you've changed it in OpenRGB.",
                advanced=True,
            ),
        ] = Field(
            OPENRGB_PORT,
            description="Port for the UDP device",
            ge=1,
            le=65535,
            json_schema_extra={X_REQUIRED: True},
        )
        create_segments: Annotated[
            bool,
            InForms(
                title="Also make a light for each zone",
                help="Only when you add the device, and if it has more than one zone. "
                "Each zone can then have an effect of its own.",
            ),
        ] = Field(
            False,
            description="Create a virtual for each OpenRGB zone when the device is added",
        )

    config = TypedConfig(Config)

    @contextmanager
    @override
    def _config_update_context(
        self, changed: frozenset[str]
    ) -> Generator[None, None, None]:
        with self.device_lock:
            with super()._config_update_context(changed):
                yield
            if "openrgb_id" in changed:
                self._keep_key(CHOSEN_BY_NUMBER)
            elif changed & {"ip_address", "port"}:
                self._keep_key(None)  # another server

    def _keep_key(self, key: str | None) -> None:
        """What tells the server's device from its others. The caller holds
        device_lock."""
        if key != self.hardware_id:
            self.hardware_id = key
            self._context.save_hardware_id(self.id, key)

    def found_as(self, found: Identified) -> None:
        """Remember which of the server's devices this one is for. A new number opens
        the output again. Loop only."""
        with self.device_lock:
            self._keep_key(found.key)
            if found.device.id != self.config.openrgb_id:
                self._set_config_values(openrgb_id=found.device.id)

    def wanted(self) -> Wanted:
        """Which of the server's devices this one is for. Loop only."""
        taken = self._context.lights.ids_beside(self.id)
        with self.device_lock:
            return Wanted(
                number=self.config.openrgb_id,
                key=self.hardware_id,
                name=self.name,
                led_count=self.pixel_count,
                taken=taken,
            )

    @override
    async def find_sub_virtuals(self) -> list[SubVirtual]:
        """A virtual for each zone (create_segments) of a device with two or
        more. It also stores the LED count that the server reports.

        Both only while the device is added: another size later must not change
        the virtuals that the user has made."""
        self.hardware_id = CHOSEN_BY_NUMBER  # stored with the device
        layout = await self._ask_for_layout()
        if layout is None:
            return []
        self.hardware_id = layout.key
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
            destination = self.destination
            if destination is None:
                raise OutputNotReady("its address could not be looked up")
            with self._asking(destination, no_answer=ServerNotReached):
                return await self._run_blocking(
                    read_layout,
                    str(destination),
                    self.config.port,
                    self.name,
                    self.wanted(),
                )
        except OutputError as reason:
            _LOGGER.warning(
                "Device %s: its LED count and zones were not read, so it has %s "
                "LEDs and no virtuals for its zones. To get them, remove it and "
                "add it again once OpenRGB answers: %s",
                self.log_name,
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
            wanted = self.wanted()
        with self._asking(destination, no_answer=ServerNotReached):
            output = await self._run_blocking(
                connect_to_server,
                str(destination),
                port,
                self.name,
                wanted,
                discard=OpenRGBOutput.close,
            )
        with self.device_lock:
            if attempt.is_current():
                # A new number makes this attempt stale: the next one starts at once.
                self.found_as(output.found)
        led_count = len(output.device.leds)
        if led_count != self.pixel_count:
            _LOGGER.warning(
                "Device %s has %s pixels in LedFx, but OpenRGB's device %s (%s) has "
                "%s LEDs. Check its OpenRGB ID, or change its pixel count.",
                self.log_name,
                self.pixel_count,
                output.device.id,
                output.device.name,
                led_count,
            )
        return output
