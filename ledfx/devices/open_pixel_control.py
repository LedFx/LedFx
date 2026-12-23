import logging
from ipaddress import IPv4Address
from typing import Annotated

from ledfx_senders import OPCSender
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import X_REQUIRED, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import LED_COUNT, NetworkedDevice
from ledfx.devices.native_packet import NativePacketDevice
from ledfx.messages import BadValue, Message

_LOGGER = logging.getLogger(__name__)

# What fits in one UDP packet.
MOST_PIXELS = 21834


class OpenPixelControl(NativePacketDevice[OPCSender]):
    """OpenPixelControl device support"""

    NAME = "Open Pixel Control"
    SUMMARY = "LED controllers that take Open Pixel Control over UDP."

    class Config(NetworkedDevice.Config):
        pixel_count: Annotated[int, OutputSetting(), LED_COUNT] = Field(
            1,
            description="Number of individual pixels",
            ge=1,
            json_schema_extra={X_REQUIRED: True},
        )
        channel: Annotated[int, OutputSetting()] = Field(
            0,
            description="Channel to send pixel data",
            ge=0,
            le=255,
            json_schema_extra={X_REQUIRED: True},
        )

    config = TypedConfig(Config)

    @override
    def _validate_configuration(self) -> None:
        if not 1 <= self.config.pixel_count <= MOST_PIXELS:
            raise BadValue(
                Message(
                    "opc_too_many_pixels",
                    "Open Pixel Control takes {most} pixels at most.",
                    most=MOST_PIXELS,
                ),
                v1_text="OPC frame exceeds UDP payload ceiling",
            )

    @override
    def _make_sender(self, destination: IPv4Address) -> OPCSender:
        return OPCSender(
            self.config.pixel_count,
            destination=destination,
            channel=self.config.channel,
        )
