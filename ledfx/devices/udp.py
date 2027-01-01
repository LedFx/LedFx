import logging
from ipaddress import IPv4Address
from typing import Annotated, Literal, get_args

from led_protocols import UDPRealtimeSender
from pydantic import Field
from typing_extensions import override

from ledfx.beat import frames_drawn
from ledfx.configuration.fields import X_REQUIRED, InForms, OneOf, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import LED_COUNT, NetworkedDevice
from ledfx.devices.native_packet import NativePacketDevice, PacedOutput
from ledfx.messages import BadValue, Message

_LOGGER = logging.getLogger(__name__)

# The packet encodings the UDP realtime sender supports.
UDPPacketType = Literal[
    "DRGB",
    "WARLS",
    "DRGBW",
    "DNRGB",
    "adaptive_smallest",
    "RGB (HyperHDR)",
]
SUPPORTED_PACKETS: list[str] = list(get_args(UDPPacketType))


# The timeout that stands for none: the receiver waits for frames for ever.
NO_TIMEOUT = 255


class UDPRealtimeDevice(NativePacketDevice[PacedOutput[UDPRealtimeSender]]):
    """Generic UDP Realtime device support"""

    NAME = "UDP Realtime"
    SUMMARY = "LED controllers that accept WLED's or HyperHDR's realtime UDP packets."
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
                help="The network port that the device listens on. Leave it at 21324 unless "
                "you've changed it on the device.",
                advanced=True,
            ),
        ] = Field(
            21324,
            description="Port for the UDP device",
            ge=1,
            le=65535,
            json_schema_extra={X_REQUIRED: True},
        )
        udp_packet_type: Annotated[
            str,
            OneOf(list(SUPPORTED_PACKETS)),
            OutputSetting(),
            InForms(
                title="Format",
                help="How LedFx packs the colors for sending. The device has to support "
                "it: DRGB is right for most.",
                choice_help={
                    "DRGB": "Right for most. With more than 486 LEDs, LedFx uses DNRGB instead.",
                    "WARLS": "Sends only the LEDs that change. For up to 255 LEDs.",
                    "DRGBW": "Has room for white LEDs, but LedFx leaves them off. For up to 364 "
                    "LEDs.",
                    "DNRGB": "Splits long strips into several packets, with up to 485 LEDs each.",
                    "adaptive_smallest": "LedFx picks WARLS, DRGB or DNRGB for each "
                    "picture.",
                    "RGB (HyperHDR)": "Only for the program HyperHDR, with up to 500 LEDs.",
                },
            ),
        ] = Field(
            "DRGB",
            description="RGB packet encoding",
            json_schema_extra={X_REQUIRED: True},
        )
        timeout: Annotated[
            int,
            OutputSetting(),
            InForms(
                title="Time until its own effect (seconds)",
                help="How long the device waits after LedFx stops before it goes back to "
                "its own effect. With 255, it waits forever.",
                advanced=True,
            ),
        ] = Field(
            1,
            description="Seconds to wait after the last received packet to yield device control",
            ge=1,
            le=255,
        )
        minimise_traffic: Annotated[
            bool,
            OutputSetting(),
            InForms(
                title="Send only changes",
                help="While the picture stays the same, LedFx only sends it now and "
                "then. That's easier on your network.",
                advanced=True,
            ),
        ] = Field(
            True,
            description="Won't send updates if nothing has changed on the LED device",
        )

    config = TypedConfig(Config)

    @property
    @override
    def keeps_last_frame(self) -> bool:
        # Without a timeout, the receiver never goes back to its own. HyperHDR always
        # does (HYPERHDR_WAITS_S).
        return (
            self.config.timeout == NO_TIMEOUT
            and self.config.udp_packet_type != HYPERHDR_PACKET
        )

    @property
    @override
    def stays_black(self) -> bool:
        return self.keeps_last_frame

    @override
    def _output_setting_names(self) -> frozenset[str]:
        # The keepalive interval is worked out from the refresh rate.
        return super()._output_setting_names() | {"refresh_rate"}

    @override
    def _validate_configuration(self) -> None:
        check_udp_realtime_config(self.config)

    @override
    def _make_sender(self, destination: IPv4Address) -> PacedOutput[UDPRealtimeSender]:
        return PacedOutput(udp_realtime_sender(self.config, destination))

    @override
    def _quiet_before_reachable(self) -> float:
        # While the frame does not change, only a keepalive can find the
        # device gone: the OS has its report ready in the usual time, and
        # the next keepalive is the send that gets it.
        quiet = super()._quiet_before_reachable()
        if self.config.minimise_traffic:
            quiet += keepalive_interval(self.config)
        return quiet


# Shared with WLED, which streams UDP realtime to a WLED device.

# A packet numbers its pixels with 16 bits.
MOST_REALTIME_PIXELS = 65536

HYPERHDR_PACKET: UDPPacketType = "RGB (HyperHDR)"
# HyperHDR takes a frame as one datagram of plain RGB. It drops any that is longer
# than 1500 bytes, and WLED's packets with an index, as it knows no other format.
MOST_HYPERHDR_PIXELS = 500
# It gives the LEDs back after this long without a packet. The timeout doesn't count:
# its packets have no room for it.
HYPERHDR_WAITS_S = 3


def check_udp_realtime_config(config: UDPRealtimeDevice.Config) -> None:
    """Raise ValueError if no UDP realtime sender can be built from config."""
    if not 1 <= config.pixel_count <= MOST_REALTIME_PIXELS:
        raise BadValue(
            Message(
                "udp_realtime_too_many_pixels",
                "The UDP realtime protocol supports at most {most} LEDs.",
                most=MOST_REALTIME_PIXELS,
            ),
            v1_text="Realtime pixel count exceeds 16-bit pixel index range",
        )
    if (
        config.udp_packet_type == HYPERHDR_PACKET
        and config.pixel_count > MOST_HYPERHDR_PIXELS
    ):
        raise BadValue(
            Message(
                "hyperhdr_too_many_pixels",
                "HyperHDR supports at most {most} LEDs. For another receiver, choose "
                "another format.",
                most=MOST_HYPERHDR_PIXELS,
            )
        )


def keepalive_interval(config: UDPRealtimeDevice.Config) -> float:
    """Seconds between repeats of an unchanged frame, so the device does
    not time out and fall back to its own effects."""
    timeout = config.timeout
    if config.udp_packet_type == HYPERHDR_PACKET:
        timeout = min(timeout, HYPERHDR_WAITS_S)
    frames_a_second = frames_drawn(config.refresh_rate)
    return ((timeout * frames_a_second - 1) // 2) / frames_a_second


def udp_realtime_sender(
    config: UDPRealtimeDevice.Config, destination: IPv4Address
) -> UDPRealtimeSender:
    return UDPRealtimeSender(
        destination=destination,
        port=config.port,
        pixel_count=config.pixel_count,
        packet_type=config.udp_packet_type,
        timeout=config.timeout,
        minimise_traffic=config.minimise_traffic,
        keepalive_interval=keepalive_interval(config),
    )
