import logging
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from ipaddress import IPv4Address
from typing import Annotated

from led_protocols import SharedArtNetSender
from led_protocols.artnet import ArtNetLayout, ArtNetPart
from pydantic import Field
from typing_extensions import override

from ledfx.artnet_discovery import ARTNET_FINDER
from ledfx.configuration.fields import X_REQUIRED, InForms, OneOf, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import (
    CHANNELS_AFTER_LEDS,
    CHANNELS_BEFORE_LEDS,
    COLOR_ORDER,
    FIRST_UNIVERSE,
    LED_COUNT,
    LEDS_FOR_EACH_DEVICE,
    UNIVERSE_CHANNELS,
    WHITE_LEDS,
    try_lock,
)
from ledfx.devices.addresses import address_text
from ledfx.devices.context import DeviceContext
from ledfx.devices.native_packet import ConnectionlessOutput, NativePacketDevice
from ledfx.devices.shared_universes import SharedOutput
from ledfx.devices.universes import UniverseUse
from ledfx.devices.utils.rgbw_conversion import RGB_MAPPING, WHITE_FUNCS_MAPPING
from ledfx.utils import check_if_ip_is_broadcast, extract_uint8_seq

_LOGGER = logging.getLogger(__name__)


def _wants_sync(uses: Sequence[UniverseUse[ArtNetLayout]]) -> bool:
    return any(use.sync for use in uses)


class ArtNetOutput:
    """A sender for all Art-Net devices of a group (SharedUniverses)."""

    def __init__(self, sender: SharedArtNetSender, sync: bool) -> None:
        self.sender = sender
        self._sync = sync

    def suits(self, uses: Sequence[UniverseUse[ArtNetLayout]]) -> bool:
        return self._sync == _wants_sync(uses)

    def add(self, use: UniverseUse[ArtNetLayout]) -> ArtNetPart:
        return self.sender.add(use.layout)

    def send(self) -> None:
        self.sender.send()

    async def stop(self) -> None:
        """Nothing runs beside it."""

    def close(self, blackout: bool) -> None:
        self.sender.close(blackout)


class ArtNetDevice(NativePacketDevice[SharedOutput[ArtNetLayout]]):
    """Art-Net output: the device's channels in a sender that it may share, and
    nonblocking flush ownership."""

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
            CHANNELS_BEFORE_LEDS,
        ] = Field("", description="Channel bytes to insert before the RGB data")
        post_amble: Annotated[
            str,
            OutputSetting(),
            CHANNELS_AFTER_LEDS,
        ] = Field("", description="Channel bytes to insert after the RGB data")
        pixels_per_device: Annotated[
            int,
            OutputSetting(),
            LEDS_FOR_EACH_DEVICE,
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
                "when the number is odd. Switch it off only if that causes trouble. If "
                "devices share a universe, it's enough that one of them has it on.",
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
        sync: Annotated[
            bool,
            OutputSetting(),
            InForms(
                title="Show all universes at once",
                help="For a picture that spans several universes, if one part of it "
                "changes before the rest. LedFx then tells the device when a picture is "
                "complete. The device has to support this, which is called ArtSync. It "
                "applies to every device that shares a universe with this one.",
                advanced=True,
            ),
        ] = Field(False, description="Send ArtSync after each picture")
        port: Annotated[
            int,
            OutputSetting(),
            InForms(
                help="The network port that the device listens on. Leave it at 6454 unless "
                "you've changed it on the device.",
                advanced=True,
            ),
        ] = Field(6454, description="port")

        @override
        def universe_use(self) -> UniverseUse[ArtNetLayout]:
            """Raises ValueError for universes that Art-Net doesn't have."""
            layout = ArtNetLayout(
                pixel_count=self.pixel_count,
                universe=self.universe,
                packet_size=self.packet_size,
                even_packet_size=self.even_packet_size,
                dmx_start_address=self.dmx_start_address,
                pixels_per_device=self.pixels_per_device,
                pre_amble=bytes(extract_uint8_seq(self.pre_amble)),
                post_amble=bytes(extract_uint8_seq(self.post_amble)),
                rgb_order=self.rgb_order,
                white_mode=self.white_mode,
            )
            return UniverseUse(
                layout,
                frame_size=self.pixel_count * 3,
                port=self.port,
                sync=self.sync,
            )

    config = TypedConfig(Config)

    def __init__(self, context: DeviceContext, config: Config) -> None:
        super().__init__(context, config)
        self._validate_configuration()

    @override
    def _validate_configuration(self) -> None:
        self.config.universe_use()

    @override
    def _make_sender(self, destination: IPv4Address) -> SharedOutput[ArtNetLayout]:
        def open_sender(uses: Sequence[UniverseUse[ArtNetLayout]]) -> ArtNetOutput:
            sync = _wants_sync(uses)
            return ArtNetOutput(self._open_sender(destination, sync), sync)

        return self._context.artnet_senders.join(
            (destination, self.config.port),
            self.config.universe_use(),
            lambda: self.name,
            lambda: self.log_name,
            open_sender,
            self._supervisor,
        )

    def _open_sender(self, destination: IPv4Address, sync: bool) -> SharedArtNetSender:
        return SharedArtNetSender(
            destination=destination,
            port=self.config.port,
            broadcast=check_if_ip_is_broadcast(address_text(destination)),
            sync=sync,
        )

    @override
    async def _disconnect(
        self, output: ConnectionlessOutput[SharedOutput[ArtNetLayout]]
    ) -> None:
        await output.sender.leave(gives_up=output.gave_up)

    @override
    @contextmanager
    def _locked_for_sending(self) -> Generator[bool, None, None]:
        # Skip a frame rather than wait while a config change or a reopen
        # holds device_lock (PR #2066): the next frame comes soon. The
        # config lock is not taken: a config change holds device_lock.
        with try_lock(self.device_lock) as locked:
            yield locked
