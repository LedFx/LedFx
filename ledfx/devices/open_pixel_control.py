import logging
from ipaddress import IPv4Address
from typing import Annotated

from ledfx_senders import OPCSender
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import X_REQUIRED, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import NetworkedDevice
from ledfx.devices.addresses import address_text
from ledfx.devices.native_packet import NativePacketDevice

_LOGGER = logging.getLogger(__name__)


class OpenPixelControl(NativePacketDevice[OPCSender]):
    """OpenPixelControl device support"""

    class Config(NetworkedDevice.Config):
        pixel_count: Annotated[int, OutputSetting()] = Field(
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
        if not 1 <= self.config.pixel_count <= 21834:
            raise ValueError("OPC frame exceeds UDP payload ceiling")

    @override
    def _make_sender(self, destination: IPv4Address) -> OPCSender:
        return OPCSender(
            self.config.pixel_count,
            destination=address_text(destination),
            channel=self.config.channel,
        )
