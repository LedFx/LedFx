import asyncio
import ipaddress
import logging
from concurrent.futures import Executor
from ipaddress import IPv4Address
from typing import Annotated, Literal, Self

import numpy as np
from ledfx_senders import E131Sender
from ledfx_senders.e131 import ChannelLayout
from numpy.typing import NDArray
from pydantic import Field, model_validator
from typing_extensions import override

from ledfx.configuration.fields import X_REQUIRED, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import AddressLookupDevice, Device
from ledfx.devices.addresses import Host, OptionalHost, address_text
from ledfx.devices.native_packet import ConnectionlessOutput
from ledfx.devices.output_supervisor import (
    FrameDropped,
    OpenAttempt,
    OutputUnsupported,
)

_LOGGER = logging.getLogger(__name__)


class E131Output:
    """An E1.31 sender, and the task that services it every 0.25 s while
    it is open (sACN sync and keepalive packets). Loop only, except send."""

    def __init__(
        self,
        sender: E131Sender,
        loop: asyncio.AbstractEventLoop,
        executor: Executor | None,
        device_name: str,
    ) -> None:
        self.sender = sender
        self._loop = loop
        self._executor = executor
        self._device_name = device_name
        # The service call running in the executor, if any.
        self._service_call: asyncio.Future[None] | None = None
        # Whether the last service call failed: only the first failure in a
        # row is a warning. Loop only.
        self._service_failing = False
        self._service_task: asyncio.Task[None] | None = None

    def start_service(self) -> None:
        """Service the sender every 0.25 s until stop_service. Loop only."""
        self._service_task = self._loop.create_task(
            self._service_every_quarter_second()
        )

    def send(self, frame: NDArray[np.generic]) -> None:
        # A render already in flight may have the previous pixel count.
        if frame.size != self.sender.layout.channel_count:
            _LOGGER.warning("Dropping stale E1.31 frame for %s", self._device_name)
            raise FrameDropped(f"rendered for {frame.size} channels")
        self.sender.send(frame)

    def close(self) -> None:
        self.sender.close()

    async def stop_service(self) -> None:
        """Stop servicing the sender, and wait for a service call already
        running in the executor: cancelling cannot stop it, and the sender
        must not close under it."""
        if self._service_task is not None:
            self._service_task.cancel()
        running = self._service_call
        if running is not None:
            await asyncio.wait({running})

    async def _service_every_quarter_second(self) -> None:
        while True:
            await asyncio.sleep(0.25)
            self._service_call = self._loop.run_in_executor(
                self._executor, self.sender.service
            )
            self._service_call.add_done_callback(self._service_done)
            try:
                await asyncio.shield(self._service_call)
            except OSError:
                pass  # _service_done logs it.
            self._service_call = None

    def _service_done(self, call: asyncio.Future[None]) -> None:
        """Log a failed service call: a warning for the first in a row, then
        debug, and info once one works again. Loop only."""
        if call.cancelled():
            return
        error = call.exception()
        if error is None:
            if self._service_failing:
                self._service_failing = False
                _LOGGER.info("E1.31 maintenance works again for %s", self._device_name)
            return
        _LOGGER.log(
            logging.DEBUG if self._service_failing else logging.WARNING,
            "E1.31 maintenance failed for %s: %s",
            self._device_name,
            error,
        )
        self._service_failing = True


class E131Device(AddressLookupDevice[ConnectionlessOutput[E131Output]]):
    """E1.31 (sACN) device support: unicast to an address, or multicast to
    each universe's sACN group."""

    class Config(Device.Config):
        transmission: Annotated[Literal["unicast", "multicast"], OutputSetting()] = (
            Field(
                "unicast",
                description=(
                    "Unicast sends to ip_address; multicast sends each universe to "
                    "its sACN multicast group"
                ),
            )
        )
        ip_address: Annotated[OptionalHost, OutputSetting()] = Field(
            None, description="Hostname or IP address of the device (unicast only)"
        )
        pixel_count: Annotated[int, OutputSetting()] = Field(
            1,
            description="Number of individual pixels",
            ge=1,
            json_schema_extra={X_REQUIRED: True},
        )
        universe: Annotated[int, OutputSetting()] = Field(
            1, description="DMX universe for the device", ge=1
        )
        universe_size: Annotated[int, OutputSetting()] = Field(
            510, description="Size of each DMX universe", ge=1
        )
        channel_offset: Annotated[int, OutputSetting()] = Field(
            0, description="Channel offset within the DMX universe", ge=0
        )
        packet_priority: Annotated[int, OutputSetting()] = Field(
            100,
            description="Priority given to the sACN packets for this device",
            ge=0,
            le=200,
        )

        @model_validator(mode="after")
        def _address_suits_transmission(self) -> Self:
            if self.transmission == "unicast":
                check_unicast_address(self.ip_address)
            return self

        @override
        def multicast_universes(self) -> frozenset[int]:
            if self.transmission != "multicast":
                return frozenset()
            return frozenset(channel_layout(self).universes)

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)
        self._device_type = "e131"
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
    ) -> ConnectionlessOutput[E131Output]:
        """Unicast: send to destination. A host name that resolves to an
        sACN group is refused, as that group typed in is."""
        if is_sacn_group(destination):
            raise OutputUnsupported(not_unicast_message(destination))
        return self._sender_output(destination)

    @override
    async def _connect_without_address(
        self, attempt: OpenAttempt
    ) -> ConnectionlessOutput[E131Output]:
        """Multicast: send each universe to its sACN group, with no lookup."""
        return self._sender_output(None)

    def _sender_output(
        self, destination: IPv4Address | None
    ) -> ConnectionlessOutput[E131Output]:
        """The output that sends through _make_sender(destination). Loop
        only."""
        # Built from the config under device_lock: a config update changes
        # it under the same lock.
        with self.device_lock:
            sender = self._make_sender(destination)
        return ConnectionlessOutput(sender, self._supervisor, self.name)

    def _make_sender(self, destination: IPv4Address | None) -> E131Output:
        """Build the serviced sender to destination, or with None to each
        universe's multicast group: as NativePacketDevice._make_sender,
        the sender the output wraps. Called with device_lock held."""
        return start_e131_output(
            e131_sender(self.config, destination, self.name),
            self._ledfx.loop,
            self._ledfx.thread_executor,
            self.name,
        )

    @override
    async def _disconnect(self, output: ConnectionlessOutput[E131Output]) -> None:
        await output.sender.stop_service()
        output.close()


# sACN's per-universe multicast groups: universe u is 239.255.(u >> 8).(u & 255).
SACN_GROUPS = ipaddress.IPv4Network("239.255.0.0/16")


def check_unicast_address(address: Host | None) -> None:
    """Raise ValueError unless address suits unicast: it is set, and it
    is not one of sACN's multicast groups, which transmission
    "multicast" sends to. Unicast sends to one address, which may be a
    fixed multicast group outside them."""
    if address is None:
        raise ValueError("unicast needs an ip_address")
    if address == "multicast" or is_sacn_group(address):
        raise ValueError(not_unicast_message(address))


def not_unicast_message(address: Host | IPv4Address) -> str:
    return (
        f'{address} is not a unicast address: set transmission "multicast" '
        "to send each universe to its sACN multicast group"
    )


def is_sacn_group(address: Host | IPv4Address) -> bool:
    """Whether address is one of sACN's per-universe multicast groups."""
    try:
        return ipaddress.ip_address(address) in SACN_GROUPS
    except ValueError:
        return False  # a host name


# Shared with WLED, which streams E1.31 to a WLED device.


def channel_layout(config: E131Device.Config) -> ChannelLayout:
    """The universes and channels config spans. Raises ValueError for a
    layout E1.31 cannot address."""
    return ChannelLayout(
        config.pixel_count * 3,
        config.universe,
        config.universe_size,
        config.channel_offset,
    )


def e131_sender(
    config: E131Device.Config, destination: IPv4Address | None, source_name: str
) -> E131Sender:
    """A sender to destination, or with None to each universe's sACN
    multicast group. The one call into ledfx-senders' E1.31 API: when
    LedFx pins the release with E131Sender.unicast and .multicast
    (ledfx-senders #49), this is the place that changes."""
    if destination is None:
        target = "multicast"
    else:
        target = address_text(destination)
    return E131Sender(
        channel_layout(config),
        destination=target,
        source_name=source_name,
        priority=config.packet_priority,
    )


def start_e131_output(
    sender: E131Sender,
    loop: asyncio.AbstractEventLoop,
    executor: Executor | None,
    device_name: str,
) -> E131Output:
    """The output for sender, serviced every 0.25 s until it stops. Loop
    only."""
    output = E131Output(sender, loop, executor, device_name)
    output.start_service()
    return output
