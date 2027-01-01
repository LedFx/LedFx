import logging
from ipaddress import IPv4Address
from typing import Annotated

from led_protocols import DDPSender
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import X_REQUIRED, InForms, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import LED_COUNT, NetworkedDevice
from ledfx.devices.native_packet import NativePacketDevice
from ledfx.messages import BadValue, Message

_LOGGER = logging.getLogger(__name__)


class DDPDevice(NativePacketDevice[DDPSender]):
    """DDP device support"""

    NAME = "DDP"
    SUMMARY = "LED controllers that support DDP."
    NOT_TOLD = ("pixel_count",)

    class Config(NetworkedDevice.Config):
        pixel_count: Annotated[int, OutputSetting(), LED_COUNT] = Field(
            1,
            description="Number of individual pixels",
            ge=1,
            json_schema_extra={X_REQUIRED: True},
        )
        port: Annotated[
            int,
            OutputSetting(),
            InForms(
                help="The network port that the device listens on. Leave it at 4048 unless "
                "you've changed it on the device.",
                advanced=True,
            ),
        ] = Field(
            4048,
            description="Port for the UDP device",
            ge=1,
            le=65535,
            json_schema_extra={X_REQUIRED: True},
        )
        destination_id: Annotated[
            int,
            OutputSetting(),
            InForms(
                title="Output of the device",
                help="Which output of the device lights up, if it has several. 1 is "
                "right for WLED and Falcon Player.",
                advanced=True,
            ),
        ] = Field(
            1,
            description="DDP destination ID (1=default, 2-249=custom, 250=config, 251=status, 254=DMX, 255=all)",
            ge=1,
            le=255,
        )

    config = TypedConfig(Config)

    @override
    def _validate_configuration(self) -> None:
        check_ddp_config(self.config)

    @override
    def _make_sender(self, destination: IPv4Address) -> DDPSender:
        return ddp_sender(self.config, destination)


# Shared with WLED, which streams DDP to a WLED device.


def check_ddp_config(config: DDPDevice.Config) -> None:
    """Raise ValueError if no DDP sender can be built from config."""
    if not 1 <= config.pixel_count * 3 <= 2**32 - 1:
        raise BadValue(
            Message(
                "ddp_too_many_pixels",
                "DDP supports at most {most} LEDs.",
                most=(2**32 - 1) // 3,
            ),
            v1_text="DDP channel count exceeds offset range",
        )


def ddp_sender(config: DDPDevice.Config, destination: IPv4Address) -> DDPSender:
    return DDPSender(
        config.pixel_count * 3,
        destination=destination,
        port=config.port,
        destination_id=config.destination_id,
    )
