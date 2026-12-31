import logging
from collections.abc import Generator
from contextlib import contextmanager
from ipaddress import IPv4Address
from typing import Annotated

from ledfx_senders import ArtNetSender
from pydantic import Field
from typing_extensions import override

from ledfx.artnet_discovery import ARTNET_FINDER
from ledfx.configuration.fields import X_REQUIRED, InForms, OneOf, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import (
    COLOR_ORDER,
    FIRST_UNIVERSE,
    LED_COUNT,
    UNIVERSE_CHANNELS,
    WHITE_LEDS,
    try_lock,
)
from ledfx.devices.addresses import address_text
from ledfx.devices.context import DeviceContext
from ledfx.devices.native_packet import NativePacketDevice
from ledfx.devices.utils.rgbw_conversion import RGB_MAPPING, WHITE_FUNCS_MAPPING
from ledfx.utils import check_if_ip_is_broadcast, extract_uint8_seq

_LOGGER = logging.getLogger(__name__)


class ArtNetDevice(NativePacketDevice[ArtNetSender]):
    """Art-Net output with immutable native layout and nonblocking flush ownership."""

    NAME = "Art-Net"
    SUMMARY = "Stage lights and LED controllers that support Art-Net."
    FINDER = ARTNET_FINDER
    # A node knows its universes, not what is connected to it.
    NOT_TOLD = ("pixel_count",)

    class Config(NativePacketDevice.Config):
        pixel_count: Annotated[int, OutputSetting(), LED_COUNT] = Field(
            1,
            description="Number of individual pixels",
            ge=1,
            json_schema_extra={X_REQUIRED: True},
        )
        universe: Annotated[
            int,
            OutputSetting(),
            FIRST_UNIVERSE,
        ] = Field(0, description="DMX universe for the device", ge=0)
        packet_size: Annotated[
            int,
            OutputSetting(),
            UNIVERSE_CHANNELS,
        ] = Field(510, description="Size of each DMX universe", ge=1, le=512)
        pre_amble: Annotated[
            str,
            OutputSetting(),
            InForms(
                title="Channels before the LEDs",
                help="For devices that need something before the colors, such as 255 "
                "for a dimmer. Enter values from 0 to 255, separated by commas. Check "
                "the device's manual, because a wrong value can make the light flash "
                "constantly.",
                advanced=True,
            ),
        ] = Field("", description="Channel bytes to insert before the RGB data")
        post_amble: Annotated[
            str,
            OutputSetting(),
            InForms(
                title="Channels after the LEDs",
                help="For devices that need something after the colors, such as 255 for "
                "a dimmer. Enter values from 0 to 255, separated by commas, as the "
                "device's manual says.",
                advanced=True,
            ),
        ] = Field("", description="Channel bytes to insert after the RGB data")
        pixels_per_device: Annotated[
            int,
            OutputSetting(),
            InForms(
                title="LEDs for each device",
                help="For several devices of the same kind in a row: how many LEDs each "
                "one has. LedFx then sends the channels before and after the LEDs for "
                "each of them. With 0, one device has them all.",
                advanced=True,
            ),
        ] = Field(
            0,
            description="Number of pixels to consume per device. Pre and post ambles are repeated per device. By default (0) all pixels will be used by one instance",
            ge=0,
        )
        dmx_start_address: Annotated[
            int,
            OutputSetting(),
            InForms(
                title="First channel",
                help="The channel where the device starts in its first universe. It's 1 "
                "unless you've set another one on the device.",
                advanced=True,
            ),
        ] = Field(1, description="The start address within the universe", ge=1, le=512)
        even_packet_size: Annotated[
            bool,
            OutputSetting(),
            InForms(
                title="Even number of channels",
                help="Some devices only accept an even number, so LedFx adds a channel "
                "when the number is odd. Switch it off only if that causes trouble.",
                advanced=True,
            ),
        ] = Field(True, description="Whether to use even packet size")
        rgb_order: Annotated[
            str,
            OneOf(RGB_MAPPING),
            OutputSetting(),
            COLOR_ORDER,
        ] = Field(
            "RGB",
            description="RGB data order mode, supported for physical hardware that just doesn't play by the rules",
        )
        white_mode: Annotated[
            str,
            OneOf(WHITE_FUNCS_MAPPING.keys()),
            OutputSetting(),
            WHITE_LEDS,
        ] = Field(
            "None",
            description="White channel handling mode, if RGB leave as None. Commonly written as RGBW or RGBA",
        )
        port: Annotated[
            int,
            OutputSetting(),
            InForms(
                help="The network port that the device listens on. Leave it at 6454 unless "
                "you've changed it on the device.",
                advanced=True,
            ),
        ] = Field(6454, description="port")

    config = TypedConfig(Config)

    def __init__(self, context: DeviceContext, config: Config) -> None:
        super().__init__(context, config)
        self._validate_configuration()

    @override
    def _validate_configuration(self) -> None:
        ArtNetSender.validate_layout(
            pixel_count=self.config.pixel_count,
            universe=self.config.universe,
            packet_size=self.config.packet_size,
            dmx_start_address=self.config.dmx_start_address,
            pixels_per_device=self.config.pixels_per_device,
            pre_amble=bytes(extract_uint8_seq(self.config.pre_amble)),
            post_amble=bytes(extract_uint8_seq(self.config.post_amble)),
            rgb_order=self.config.rgb_order,
            white_mode=self.config.white_mode,
        )

    @override
    def _make_sender(self, destination: IPv4Address) -> ArtNetSender:
        return ArtNetSender(
            destination=destination,
            port=self.config.port,
            universe=self.config.universe,
            packet_size=self.config.packet_size,
            even_packet_size=self.config.even_packet_size,
            dmx_start_address=self.config.dmx_start_address,
            pixel_count=self.config.pixel_count,
            pixels_per_device=self.config.pixels_per_device,
            pre_amble=bytes(extract_uint8_seq(self.config.pre_amble)),
            post_amble=bytes(extract_uint8_seq(self.config.post_amble)),
            rgb_order=self.config.rgb_order,
            white_mode=self.config.white_mode,
            broadcast=check_if_ip_is_broadcast(address_text(destination)),
        )

    @override
    @contextmanager
    def _locked_for_sending(self) -> Generator[bool, None, None]:
        # Skip a frame rather than wait while a config change or a reopen
        # holds device_lock (PR #2066): the next frame comes soon. The
        # config lock is not taken: a config change holds device_lock.
        with try_lock(self.device_lock) as locked:
            yield locked
