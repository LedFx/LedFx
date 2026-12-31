import logging
from dataclasses import replace
from ipaddress import IPv4Address
from typing import Annotated, Literal, get_args

from ledfx_senders import UDPRealtimeSender
from pydantic import Field
from typing_extensions import override

from ledfx.beat import frames_drawn
from ledfx.configuration.fields import X_REQUIRED, InForms, OneOf, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import COLOR_ORDER, LED_COUNT, WHITE_LEDS, NetworkedDevice
from ledfx.devices.native_packet import NativePacketDevice, PacedOutput
from ledfx.devices.utils.rgbw_conversion import RGB_MAPPING, WHITE_FUNCS_MAPPING
from ledfx.errors import RefusedConfig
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


# The only packet with room for white, and the most LEDs that fit into one. For more,
# the sender takes a packet without white.
WHITE_PACKET: UDPPacketType = "DRGBW"
MOST_WHITE_PIXELS = 364

# The timeout that stands for none: the receiver waits for frames for ever.
NO_TIMEOUT = 255


class UDPRealtimeDevice(NativePacketDevice[PacedOutput[UDPRealtimeSender]]):
    """Generic UDP Realtime device support"""

    NAME = "UDP Realtime"
    SUMMARY = "LED controllers that take WLED's realtime UDP packets, or HyperHDR's."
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
                help="Where the device listens. It is 21324 unless you changed it "
                "there.",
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
                help="How LedFx packs the colors. The device has to know it.",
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
                help="How long the device waits after LedFx stops before it shows "
                "its own effect. 255: for ever.",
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
                help="While all LEDs stay as they are, LedFx only repeats the "
                "picture now and then.",
                advanced=True,
            ),
        ] = Field(
            True,
            description="Won't send updates if nothing has changed on the LED device",
        )
        rgb_order: Annotated[
            str,
            OneOf(RGB_MAPPING),
            OutputSetting(),
            replace(COLOR_ORDER, advanced=True),
        ] = Field("RGB", description="The order in which the LEDs take their colors")
        white_mode: Annotated[
            str,
            OneOf(WHITE_FUNCS_MAPPING.keys()),
            OutputSetting(),
            replace(
                WHITE_LEDS,
                help=f"{WHITE_LEDS.help} Only with the format DRGBW, and for up to "
                f"{MOST_WHITE_PIXELS} LEDs. A WLED doesn't need this: it can make "
                "white by itself.",
                advanced=True,
            ),
        ] = Field(
            "None",
            description="How white LEDs are lit. With None, LedFx sends no white",
        )

    config = TypedConfig(Config)

    @property
    @override
    def keeps_last_frame(self) -> bool:
        # Without a timeout, the receiver never goes back to its own.
        return self.config.timeout == NO_TIMEOUT

    @property
    @override
    def stays_black(self) -> bool:
        return self.keeps_last_frame

    @override
    def _output_setting_names(self) -> frozenset[str]:
        # The keepalive interval is worked out from the refresh rate.
        return super()._output_setting_names() | {"refresh_rate"}

    @override
    async def async_initialize(self) -> None:
        # A stored one still loads, and says what is wrong when it opens.
        if self.is_being_added:
            check_room_for_white(self.config)
        await super().async_initialize()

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


def check_udp_realtime_config(config: UDPRealtimeDevice.Config) -> None:
    """Raise ValueError if no UDP realtime sender can be built from config."""
    if not 1 <= config.pixel_count <= MOST_REALTIME_PIXELS:
        raise BadValue(
            Message(
                "udp_realtime_too_many_pixels",
                "The UDP realtime protocol takes {most} LEDs at most.",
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
                "HyperHDR takes {most} LEDs at most. For another receiver, "
                "choose another format.",
                most=MOST_HYPERHDR_PIXELS,
            )
        )
    check_room_for_white(config)


def check_room_for_white(config: UDPRealtimeDevice.Config) -> None:
    """Raise RefusedConfig if the packets have no channel for white LEDs."""
    if config.white_mode != "None" and (
        config.udp_packet_type != WHITE_PACKET or config.pixel_count > MOST_WHITE_PIXELS
    ):
        raise RefusedConfig(
            Message(
                "udp_realtime_no_room_for_white",
                "White LEDs need the format DRGBW, which takes {most} LEDs at most.",
                most=MOST_WHITE_PIXELS,
            ),
            setting="white_mode",
        )


def keepalive_interval(config: UDPRealtimeDevice.Config) -> float:
    """Seconds between repeats of an unchanged frame, so the device does
    not time out and fall back to its own effects."""
    frames_a_second = frames_drawn(config.refresh_rate)
    return ((config.timeout * frames_a_second - 1) // 2) / frames_a_second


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
        rgb_order=config.rgb_order,
        white_mode=config.white_mode,
    )
