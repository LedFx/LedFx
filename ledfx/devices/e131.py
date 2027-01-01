import asyncio
import ipaddress
import logging
from collections.abc import Sequence
from contextlib import suppress
from ipaddress import IPv4Address
from typing import Annotated, Literal, Protocol

import numpy as np
from ledfx_senders import E131Sender, SharedE131Sender
from ledfx_senders.e131 import ChannelLayout, E131Destinations, E131Part
from ledfx_senders.e131_packet import DEFAULT_PORT
from numpy.typing import NDArray
from pydantic import Field, ValidationInfo, field_validator
from typing_extensions import override

from ledfx.configuration.fields import (
    X_REQUIRED,
    InForms,
    OneOf,
    OutputSetting,
    RequiredWhen,
)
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
    AddressLookupDevice,
    Device,
)
from ledfx.devices.addresses import Host, OptionalHost, address_text
from ledfx.devices.context import DeviceContext
from ledfx.devices.native_packet import ConnectionlessOutput
from ledfx.devices.output_supervisor import (
    FrameDropped,
    OpenAttempt,
    OutputUnsupported,
)
from ledfx.devices.shared_universes import SharedOutput
from ledfx.devices.universes import UniverseUse
from ledfx.devices.utils.rgbw_conversion import RGB_MAPPING, WHITE_FUNCS_MAPPING
from ledfx.errors import RefusedConfig
from ledfx.loop_thread import wait_despite_cancel
from ledfx.messages import BadValue, Message
from ledfx.utils import check_if_ip_is_broadcast

_LOGGER = logging.getLogger(__name__)


class ServicedSender(Protocol):
    def service(self) -> None: ...

    def close(self) -> None: ...


class E131Service:
    """The task that services an E1.31 sender every 0.25 s while it is open (sACN sync
    and keepalive packets). Loop only."""

    def __init__(
        self, sender: ServicedSender, context: DeviceContext, device_name: str
    ) -> None:
        self._serviced = sender
        self._context = context
        self._device_name = device_name
        # Whether the last service call failed: only the first failure in a
        # row is a warning. Loop only.
        self._service_failing = False
        self._service_task: asyncio.Task[None] | None = None

    def start_service(self) -> None:
        """Service the sender every 0.25 s until stop_service. Loop only."""
        self._service_task = self._context.loop.create_task(
            self._service_every_quarter_second()
        )

    async def stop_service(self) -> None:
        """Stop servicing the sender, and wait for a service call already
        running in the executor: cancelling cannot stop it, and the sender
        must not close under it (run_blocking waits for it).

        A caller cancelled while it waits (at shutdown, when the call
        outlasts the wait for the device) never gets to its own close: the
        sender is closed here, once the call has returned."""
        service_task = self._service_task
        if service_task is None:
            return
        service_task.cancel()
        try:
            await wait_despite_cancel(service_task)
        except asyncio.CancelledError:
            self._serviced.close()
            raise

    async def _service_every_quarter_second(self) -> None:
        while True:
            await asyncio.sleep(0.25)
            try:
                await self._context.run_blocking(self._serviced.service)
            except OSError as error:
                self._log_service_failure(error)
            else:
                self._log_service_working()

    def _log_service_working(self) -> None:
        """Log a service call that worked after one that failed. Loop only."""
        if self._service_failing:
            self._service_failing = False
            _LOGGER.info("E1.31 maintenance works again for %s", self._device_name)

    def _log_service_failure(self, error: OSError) -> None:
        """Log a failed service call: a warning for the first in a row, then
        debug. Loop only."""
        _LOGGER.log(
            logging.DEBUG if self._service_failing else logging.WARNING,
            "E1.31 maintenance failed for %s: %s",
            self._device_name,
            error,
        )
        self._service_failing = True


class E131Output(E131Service):
    """The E1.31 sender of a WLED, with its service. Loop only, except send."""

    def __init__(
        self, sender: E131Sender, context: DeviceContext, device_name: str
    ) -> None:
        super().__init__(sender, context, device_name)
        self.sender = sender

    def send(self, frame: NDArray[np.generic]) -> None:
        # A render already in flight may have the previous pixel count.
        if frame.size != self.sender.layout.channel_count:
            _LOGGER.warning("Dropping stale E1.31 frame for %s", self._device_name)
            raise FrameDropped(f"rendered for {frame.size} channels")
        self.sender.send(frame)

    def close(self) -> None:
        self.sender.close()


def _highest_priority(uses: Sequence[UniverseUse[ChannelLayout]]) -> int:
    return max(use.priority for use in uses)


class SharedE131Output(E131Service):
    """A sender for all sACN devices of a group (SharedUniverses), with its service."""

    def __init__(
        self,
        sender: SharedE131Sender,
        context: DeviceContext,
        device_name: str,
        priority: int,
    ) -> None:
        super().__init__(sender, context, device_name)
        self.sender = sender
        self._priority = priority

    def suits(self, uses: Sequence[UniverseUse[ChannelLayout]]) -> bool:
        return self._priority == _highest_priority(uses)

    def add(self, use: UniverseUse[ChannelLayout]) -> E131Part:
        return self.sender.add(use.layout, priority=self._priority)

    def send(self) -> None:
        self.sender.send()

    async def stop(self) -> None:
        await self.stop_service()

    def close(self, blackout: bool) -> None:
        self.sender.close(blackout)


class E131Device(
    AddressLookupDevice[ConnectionlessOutput[SharedOutput[ChannelLayout]]]
):
    """E1.31 (sACN) device support: unicast to an address, or multicast to
    each universe's sACN group."""

    NAME = "E1.31 (sACN)"
    SUMMARY = "Stage lights and LED controllers that support sACN."
    NOT_TOLD = ("pixel_count",)
    # A UDP send never waits.
    SENDS_CAN_WAIT = False

    @property
    @override
    def stays_black(self) -> bool:
        # As for the other packets (NativePacketDevice): it may be a WLED.
        return False

    class Config(Device.Config):
        transmission: Annotated[
            Literal["unicast", "multicast"],
            OutputSetting(),
            InForms(
                title="Send to",
                help="Whether LedFx sends to this device only, or to everything on your "
                "network. Most devices support both.",
                labels={
                    "unicast": "To one address (unicast)",
                    "multicast": "To the whole network (multicast)",
                },
                choice_help={
                    "unicast": "Right for most. You enter the device's address.",
                    "multicast": "Needs no address, but puts more load on your network.",
                },
            ),
        ] = Field(
            "unicast",
            description=(
                "Unicast sends to ip_address; multicast sends each universe to "
                "its sACN multicast group"
            ),
        )
        ip_address: Annotated[
            OptionalHost,
            OutputSetting(),
            RequiredWhen(
                "transmission",
                "unicast",
                Message(
                    "e131_address_missing",
                    'Enter the address of the device, or, under "Send to", choose "To '
                    'the whole network (multicast)".',
                ),
                v1_text="unicast needs an ip_address",
            ),
            InForms(
                title="Address",
                help="The device's IP address or host name. Only needed if LedFx sends to "
                "one address.",
            ),
        ] = Field(
            None, description="Hostname or IP address of the device (unicast only)"
        )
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
        ] = Field(1, description="DMX universe for the device", ge=1)
        universe_size: Annotated[
            int,
            OutputSetting(),
            UNIVERSE_CHANNELS,
        ] = Field(510, description="Size of each DMX universe", ge=1)
        channel_offset: Annotated[
            int,
            OutputSetting(),
            InForms(
                title="Channels to skip",
                help="How many channels of the first universe come before the device. "
                "LedFx sends 0 on them, unless another device uses them. If the device "
                "starts at channel 129, enter 128. For most, it's 0.",
                advanced=True,
            ),
        ] = Field(0, description="Channel offset within the DMX universe", ge=0)
        packet_priority: Annotated[
            int,
            OutputSetting(),
            InForms(
                title="Priority",
                help="If several programs send to the device, it follows the one "
                "with the highest number. 100 is the standard value. If devices share a "
                "universe, LedFx uses the highest of their numbers for all of them.",
                advanced=True,
            ),
        ] = Field(
            100,
            description="Priority given to the sACN packets for this device",
            ge=0,
            le=200,
        )
        pre_amble: Annotated[str, OutputSetting(), CHANNELS_BEFORE_LEDS] = Field(
            "", description="Channel bytes to insert before the RGB data"
        )
        post_amble: Annotated[str, OutputSetting(), CHANNELS_AFTER_LEDS] = Field(
            "", description="Channel bytes to insert after the RGB data"
        )
        pixels_per_device: Annotated[int, OutputSetting(), LEDS_FOR_EACH_DEVICE] = (
            Field(
                0,
                description="How many LEDs each light has. pre_amble and post_amble "
                "are sent for each light. With 0, one light has all LEDs",
                ge=0,
            )
        )
        rgb_order: Annotated[
            str,
            OneOf(RGB_MAPPING),
            OutputSetting(),
            COLOR_ORDER,
        ] = Field("RGB", description="The order in which the LEDs take their colors")
        white_mode: Annotated[
            str,
            OneOf(WHITE_FUNCS_MAPPING.keys()),
            OutputSetting(),
            WHITE_LEDS,
        ] = Field(
            "None",
            description="How white LEDs are lit. With None, LedFx sends no white",
        )

        @field_validator("ip_address")
        @classmethod
        def _suits_transmission(
            cls, address: Host | None, info: ValidationInfo
        ) -> Host | None:
            if address is not None and info.data.get("transmission") == "unicast":
                check_unicast_address(address)
            return address

        @override
        def multicast_universes(self) -> frozenset[int]:
            if self.transmission != "multicast":
                return frozenset()
            return frozenset(channel_layout(self).universes)

        @override
        def universe_use(self) -> UniverseUse[ChannelLayout]:
            layout = channel_layout(self)
            return UniverseUse(
                layout,
                frame_size=layout.channel_count,
                port=DEFAULT_PORT,
                priority=self.packet_priority,
            )

    config = TypedConfig(Config)

    def __init__(self, context: DeviceContext, config: Config) -> None:
        super().__init__(context, config)
        self._set_channel_layout()

    def _set_channel_layout(self) -> None:
        layout = channel_layout(self.config)
        self._set_config_values(
            channel_count=layout.channel_count, universe_end=layout.universes[-1]
        )

    @override
    def config_updated(self, config: Config) -> None:
        super().config_updated(config)
        self._set_channel_layout()

    @override
    def _output_setting_names(self) -> frozenset[str]:
        names = super()._output_setting_names()
        if self.config.transmission == "multicast":
            # Kept for a switch back to unicast, but not sent to: a change
            # to it does not reopen the output.
            return names - {"ip_address"}
        return names

    @property
    @override
    def address(self) -> str | None:
        if self.config.transmission == "unicast":
            return self.config.ip_address
        universes = channel_layout(self.config).universes
        if len(universes) == 1:
            return f"universe {universes[0]}"
        return f"universes {universes[0]}-{universes[-1]}"

    @override
    def _address(self) -> Host | None:
        """The unicast address; multicast needs none."""
        if self.config.transmission == "unicast":
            return self.config.ip_address
        return None

    @override
    def _address_settings(self) -> frozenset[str]:
        return frozenset({"transmission", "ip_address"})

    @override
    async def _connect_to(
        self, destination: IPv4Address, attempt: OpenAttempt
    ) -> ConnectionlessOutput[SharedOutput[ChannelLayout]]:
        """Unicast: send to destination, one receiver. A multicast group is
        refused, typed in or found by looking up a host name."""
        if destination.is_multicast:
            raise OutputUnsupported(
                _not_unicast(destination),
                told=Message(
                    "e131_transmission_not_multicast",
                    "The address of this device is a multicast group, not one device. "
                    'Under "Send to", choose "To the whole network (multicast)".',
                ),
            )
        return self._sender_output(destination)

    @override
    async def _connect_without_address(
        self, attempt: OpenAttempt
    ) -> ConnectionlessOutput[SharedOutput[ChannelLayout]]:
        """Multicast: send each universe to its sACN group, with no lookup."""
        return self._sender_output(None)

    def _sender_output(
        self, destination: IPv4Address | None
    ) -> ConnectionlessOutput[SharedOutput[ChannelLayout]]:
        """The output that sends through _make_sender(destination). Loop
        only."""
        # Built from the config under device_lock: a config update changes
        # it under the same lock.
        with self.device_lock:
            sender = self._make_sender(destination)
        return ConnectionlessOutput(sender, self._supervisor, self.log_name)

    def _make_sender(
        self, destination: IPv4Address | None
    ) -> SharedOutput[ChannelLayout]:
        """The device's part of a serviced sender to destination, or with None
        to each universe's multicast group: as NativePacketDevice._make_sender,
        the sender the output wraps. Called with device_lock held."""
        return self._context.sacn_senders.join(
            destination,
            self.config.universe_use(),
            lambda: self.name,
            lambda: self.log_name,
            lambda uses: self._open_sender(destination, _highest_priority(uses)),
            self._supervisor,
        )

    def _open_sender(
        self, destination: IPv4Address | None, priority: int
    ) -> SharedE131Output:
        sender = SharedE131Sender(_destinations(destination), source_name=self.name)
        output = SharedE131Output(sender, self._context, self.log_name, priority)
        output.start_service()
        return output

    @override
    async def _disconnect(
        self, output: ConnectionlessOutput[SharedOutput[ChannelLayout]]
    ) -> None:
        await output.sender.leave(gives_up=output.gave_up)


def _destinations(destination: IPv4Address | None) -> E131Destinations:
    if destination is None:
        return E131Destinations.multicast()
    if check_if_ip_is_broadcast(address_text(destination)):
        return E131Destinations.broadcast(destination)
    return E131Destinations.unicast(destination)


# sACN's per-universe multicast groups: universe u is 239.255.(u >> 8).(u & 255).
SACN_GROUPS = ipaddress.IPv4Network("239.255.0.0/16")


def check_unicast_address(address: Host) -> None:
    """Raise ValueError if address is one of sACN's multicast groups, which
    transmission "multicast" sends to. Any other multicast group passes here, so that
    a device stored with one still loads, and is refused when its output
    opens (_connect_to)."""
    if address == "multicast" or is_sacn_group(address):
        raise BadValue(not_unicast_message(address), v1_text=_not_unicast(address))


def _not_unicast(address: Host | IPv4Address) -> str:
    """For v1 and the log, which know the setting by its key."""
    return (
        f'{address} is not a unicast address: set transmission "multicast" '
        "to send each universe to its sACN multicast group"
    )


def not_unicast_message(address: Host | IPv4Address) -> Message:
    return Message(
        "e131_address_is_multicast",
        "{address} is a multicast group, not the address of one device. "
        'Under "Send to", choose "To the whole network (multicast)".',
        address=str(address),
    )


def is_sacn_group(address: Host | IPv4Address) -> bool:
    """Whether address is one of sACN's per-universe multicast groups."""
    try:
        return ipaddress.ip_address(address) in SACN_GROUPS
    except ValueError:
        return False  # a host name


# Shared with WLED, which streams E1.31 to a WLED device.


def channel_layout(config: E131Device.Config) -> ChannelLayout:
    """The universes and channels config spans. Raises RefusedConfig for a
    layout E1.31 cannot address."""
    before = _channel_values(config.pre_amble, "pre_amble")
    after = _channel_values(config.post_amble, "post_amble")
    try:
        return ChannelLayout(
            config.pixel_count * 3,
            config.universe,
            config.universe_size,
            config.channel_offset,
            pixels_per_device=config.pixels_per_device,
            pre_amble=before,
            post_amble=after,
            rgb_order=config.rgb_order,
            white_mode=config.white_mode,
        )
    except ValueError as err:
        # The settings' own limits leave only this one.
        raise RefusedConfig(
            Message(
                "e131_universes_out_of_range", "layout exceeds E1.31 universe range"
            ),
            with_ids=str(err),
        ) from err


def _channel_values(text: str, setting: str) -> bytes:
    """The values in text. Raises RefusedConfig if there is anything else: without it,
    all colors after it would get the wrong channels."""
    values = text.replace(",", " ").split()
    if all(value.isascii() and value.isdecimal() for value in values):
        with suppress(ValueError):
            return bytes(int(value) for value in values)
    raise RefusedConfig(
        Message(
            "e131_channel_values",
            "Enter numbers from 0 to 255, separated by commas.",
        ),
        setting=setting,
    )


def e131_sender(
    config: E131Device.Config, destination: IPv4Address | None, source_name: str
) -> E131Sender:
    """A sender to destination, which can be the broadcast address of one of
    this host's networks, or with None to each universe's sACN multicast
    group."""
    layout = channel_layout(config)
    if destination is None:
        return E131Sender.multicast(
            layout, source_name=source_name, priority=config.packet_priority
        )
    if check_if_ip_is_broadcast(address_text(destination)):
        return E131Sender.broadcast(
            layout,
            destination,
            source_name=source_name,
            priority=config.packet_priority,
        )
    return E131Sender.unicast(
        layout,
        destination,
        source_name=source_name,
        priority=config.packet_priority,
    )


def start_e131_output(
    sender: E131Sender, context: DeviceContext, device_name: str
) -> E131Output:
    """The output for sender, serviced every 0.25 s until it stops. Loop
    only."""
    output = E131Output(sender, context, device_name)
    output.start_service()
    return output
