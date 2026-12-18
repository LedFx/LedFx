import logging
from ipaddress import IPv4Address
from typing import Annotated, ClassVar, Literal

from ledfx_senders import DDPSender, UDPRealtimeSender
from pydantic import Field
from pydantic.json_schema import SkipJsonSchema
from typing_extensions import override

from ledfx.configuration.fields import OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import NetworkedDevice, Preparation, SubVirtual
from ledfx.devices.addresses import address_text
from ledfx.devices.ddp import DDPDevice, check_ddp_config, ddp_sender
from ledfx.devices.e131 import (
    E131Device,
    E131Output,
    channel_layout,
    e131_sender,
    start_e131_output,
)
from ledfx.devices.native_packet import (
    ConnectionlessOutput,
    NativePacketDevice,
    PacedOutput,
)
from ledfx.devices.output_supervisor import OpenAttempt, OutputNotReady
from ledfx.devices.udp import (
    UDPRealtimeDevice,
    check_udp_realtime_config,
    udp_realtime_sender,
)
from ledfx.utils import WLED, wled_support_DDP

_LOGGER = logging.getLogger(__name__)

# What a WLED device streams through, by sync mode.
WLEDSender = PacedOutput[UDPRealtimeSender] | DDPSender | E131Output
# The settings its sender is built from, by sync mode.
SenderConfig = UDPRealtimeDevice.Config | DDPDevice.Config | E131Device.Config


class WLEDDevice(NativePacketDevice[WLEDSender]):
    """
    Dedicated WLED device support
    This class fetches its config (px count, etc) from the WLED device
    at launch, and lets the user choose a sync mode to use. It streams
    through the UDP realtime, DDP or E1.31 sender for that mode.
    """

    class Config(NetworkedDevice.Config):
        sync_mode: Annotated[Literal["DDP", "UDP", "E131"], OutputSetting()] = Field(
            "DDP",
            description="Streaming protocol to WLED device. Recommended: DDP for 0.13 or later. Use UDP for older versions.",
        )
        timeout: int = Field(
            1,
            description="Time between LedFx effect off and WLED effect activate",
            ge=0,
            le=255,
        )
        create_segments: bool = Field(
            False, description="Import WLED segments into LedFx"
        )
        icon_name: str = Field("wled", description="Icon for the device*")
        # Read from the device at setup, not set by the user: left out of
        # the schema.
        pixel_count: Annotated[SkipJsonSchema[int], OutputSetting()] = Field(1, ge=1)

    config = TypedConfig(Config)

    SENDER_CONFIGS: ClassVar[
        dict[
            str,
            type[UDPRealtimeDevice.Config]
            | type[DDPDevice.Config]
            | type[E131Device.Config],
        ]
    ] = {
        "UDP": UDPRealtimeDevice.Config,
        "DDP": DDPDevice.Config,
        "E131": E131Device.Config,
    }

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)
        # Set once the device was probed (_prepare).
        self.wled: WLED | None = None

        # moved DEVICE_CONFIGS class var to device_configs instance var as it is manipulated in seperate instances
        # see https://github.com/LedFx/LedFx/pull/237
        self.device_configs: dict[str, dict[str, object]] = {
            "UDP": {
                "port": 21324,
                "udp_packet_type": "DNRGB",
                "timeout": 1,
                "minimise_traffic": True,
            },
            "DDP": {
                "port": 4048,
                "destination_id": 1,
            },
            "E131": {
                "universe": 1,
                "universe_size": 510,
                "channel_offset": 0,
                "packet_priority": 100,
            },
        }

    @override
    def _output_setting_names(self) -> frozenset[str]:
        # Also in the sender's settings (_sender_config): the E1.31 source
        # name, and the UDP keepalive interval.
        return super()._output_setting_names() | {"name", "refresh_rate"}

    def _sender_config(self) -> SenderConfig:
        """The settings the sender for the sync mode is built from. Raises
        ValueError if they are not valid for it."""
        config_type = self.SENDER_CONFIGS[self.config.sync_mode]
        settings = self.device_configs[self.config.sync_mode] | {
            "name": self.config.name,
            "ip_address": self.config.ip_address,
            "pixel_count": self.config.pixel_count,
            "refresh_rate": self.config.refresh_rate,
        }
        return config_type.model_validate(settings)

    @override
    def _validate_configuration(self) -> None:
        sender_config = self._sender_config()
        if isinstance(sender_config, UDPRealtimeDevice.Config):
            check_udp_realtime_config(sender_config)
        elif isinstance(sender_config, DDPDevice.Config):
            check_ddp_config(sender_config)
        else:
            channel_layout(sender_config)

    @override
    def _make_sender(self, destination: IPv4Address) -> WLEDSender:
        sender_config = self._sender_config()
        if isinstance(sender_config, UDPRealtimeDevice.Config):
            return PacedOutput(udp_realtime_sender(sender_config, destination))
        if isinstance(sender_config, DDPDevice.Config):
            return ddp_sender(sender_config, destination)
        return start_e131_output(
            e131_sender(sender_config, destination, self.name),
            self._ledfx.loop,
            self._ledfx.thread_executor,
            self.name,
        )

    @override
    async def _disconnect(self, output: ConnectionlessOutput[WLEDSender]) -> None:
        if isinstance(output.sender, E131Output):
            await output.sender.stop_service()
        output.close()

    @override
    async def _prepare_at(
        self, destination: IPv4Address, preparation: Preparation
    ) -> None:
        """Read the LED count and colour mode from the device, and store
        them: a new LED count reopens the output. Raises OutputNotReady if
        the device does not answer, or the preparation went stale
        meanwhile: the probe runs again before the next connect."""
        wled = WLED(address_text(destination))
        wled_config = await wled.get_config()
        led_info = wled_config["leds"]
        with self.device_lock:
            if not preparation.is_current():
                raise OutputNotReady("superseded while probing")
            self.wled = wled
            # Not the firmware name: the stored name is the user's choice.
            self._set_config_values(
                pixel_count=led_info["count"], rgbw_led=led_info["rgbw"]
            )
        # Currently *assuming* that this PR gets released in 0.13
        # https://github.com/Aircoookie/WLED/pull/1944
        wled_build = wled_config["vid"]
        if wled_support_DDP(wled_build):
            _LOGGER.info("WLED Build Supports Sync Setting API: %s", wled_build)
            await wled.get_sync_settings()

    @override
    async def async_initialize(self) -> None:
        """Look the address up and probe the device when it is added or
        loaded, so its LED count is known before its virtuals are made. If
        it does not answer, the first open probes it."""
        await self.resolve_address()
        with self.device_lock:
            # After the lookup, which reopens the output to a new address.
            attempt = OpenAttempt(self._supervisor.config_ticket())
            destination = self.destination
        if destination is None:
            _LOGGER.info(
                "Device %s: not probed: its address did not resolve", self.name
            )
            return
        try:
            await self._prepare_at_once(destination, attempt)
        except OutputNotReady as reason:
            _LOGGER.info("Device %s: not probed: %s", self.name, reason)

    @override
    async def find_sub_virtuals(self) -> list[SubVirtual]:
        """A virtual for each WLED segment (create_segments), when the
        device has more than one segment or is a matrix."""
        _LOGGER.debug("Doing post creation things for WLED...")
        sub_virtuals: list[SubVirtual] = []
        if self.wled is None:
            return sub_virtuals  # not probed: the device did not answer
        if self.config.create_segments or self._ledfx.config.create_segments:
            segments = await self.wled.get_segments()
            isMatrix = segments[0].get("stopY", 0) > 0
            if len(segments) > 1 or isMatrix:
                for seg in segments:
                    if seg["stop"] - seg["start"] > 0:
                        name = seg.get("n", f"Seg-{seg['id']}")
                        rows = seg.get("stopY", 1)
                        if not rows > 1:
                            sub_virtuals.append(
                                SubVirtual(
                                    name=name,
                                    icon_name=None,
                                    pixel_ranges=[
                                        (seg["start"], rows * (seg["stop"] - 1))
                                    ],
                                    rows=rows,
                                )
                            )
        return sub_virtuals
