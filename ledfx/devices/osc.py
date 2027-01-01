import logging
from ipaddress import IPv4Address
from typing import Annotated, Literal

from led_protocols import OSCSender
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import X_REQUIRED, InForms, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import NetworkedDevice
from ledfx.devices.native_packet import NativePacketDevice, PacedOutput

_LOGGER = logging.getLogger(__name__)

# Seconds between repeats of an unchanged frame. Only a send can find the receiver
# gone. OSC programs take the repeats: every message of a frame goes out when one
# LED changes, so they get values that didn't change all the time.
KEEPALIVE_S = 2.0


class OSCServerDevice(NativePacketDevice[PacedOutput[OSCSender]]):
    """OSC Server 'device' support"""

    NAME = "OSC"
    SUMMARY = "Programs and stage gear that accept colors as OSC messages."

    class Config(NetworkedDevice.Config):
        port: Annotated[
            int,
            OutputSetting(),
            InForms(
                help="The network port that your program or device listens on for OSC. "
                "Look it up in its settings."
            ),
        ] = Field(
            9000,
            description="Port of the OSC server",
            ge=1,
            le=65535,
            json_schema_extra={X_REQUIRED: True},
        )
        pixel_count: Annotated[
            int,
            OutputSetting(),
            InForms(
                title="Number of lights",
                help="How many LEDs or bulbs LedFx sends colors to.",
            ),
        ] = Field(
            1,
            description="The amount of channels OR if address_type == Three_addresses then this is the amount of RGB subsequent addresses (set to 3 if your addresses are defined like R,G,B,R,G,B)",
            ge=1,
            json_schema_extra={X_REQUIRED: True},
        )
        send_type: Annotated[
            Literal["One_Argument", "Three_Arguments", "Three_Addresses", "All_To_One"],
            OutputSetting(),
            InForms(
                help="How your program expects the colors. Look in its manual, or try "
                "one after the other.",
                labels={
                    "One_Argument": "A message per LED, as a list",
                    "Three_Arguments": "A message per LED, three numbers",
                    "Three_Addresses": "A message per color of an LED",
                    "All_To_One": "One message for all LEDs",
                },
                choice_help={
                    "One_Argument": "Each message holds one list: [R, G, B].",
                    "Three_Arguments": "Each message holds R, G and B, one after the other.",
                    "Three_Addresses": "R, G and B each go to an address of their own.",
                    "All_To_One": "It holds a list for each LED: [[R, G, B], [R, G, B], …].",
                },
            ),
        ] = Field(
            "One_Argument",
            description="One_Argument -> <addr> [R, G, B]; Three_Arguments -> <addr> R G B; Three_Addresses -> <addr> R, <addr+1> G, <addr+2> B; All_To_One -> <addr> [[R, G, B], [R, G, B], [R, G, B]]",
            json_schema_extra={X_REQUIRED: True},
        )
        starting_addr: Annotated[
            int,
            OutputSetting(),
            InForms(
                title="First number",
                help="The number that replaces {address} in the path of the first message. "
                "It goes up by one with each message.",
            ),
        ] = Field(
            0,
            description="Starting address/id of the OSC device",
            ge=0,
            json_schema_extra={X_REQUIRED: True},
        )
        path: Annotated[
            str,
            OutputSetting(),
            InForms(
                help="The OSC address that your program expects the colors at. LedFx "
                "replaces {address} with a number."
            ),
        ] = Field(
            "/0/dmx/{address}",
            description="The OSC Path to send to - Placeholders: {address} -> this will start at the starting_addr and count up",
            json_schema_extra={X_REQUIRED: True},
        )

    config = TypedConfig(Config)

    @override
    def _validate_configuration(self) -> None:
        # The public constructor validates native framing without sending a frame.
        probe = self._make_sender(IPv4Address("127.0.0.1"))
        probe.close()

    @override
    def _make_sender(self, destination: IPv4Address) -> PacedOutput[OSCSender]:
        return PacedOutput(
            OSCSender(
                destination=destination,
                port=self.config.port,
                pixel_count=self.config.pixel_count,
                path=self.config.path,
                starting_addr=self.config.starting_addr,
                send_type=self.config.send_type,
                keepalive_interval=KEEPALIVE_S,
            )
        )

    @override
    def _quiet_before_reachable(self) -> float:
        # As in UDPRealtimeDevice: an unchanged frame is sent only this often.
        return super()._quiet_before_reachable() + KEEPALIVE_S
