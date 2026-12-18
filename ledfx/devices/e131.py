import asyncio
import logging
from concurrent.futures import Executor
from ipaddress import IPv4Address
from typing import Annotated

import numpy as np
from ledfx_senders import E131Sender
from ledfx_senders.e131 import ChannelLayout
from numpy.typing import NDArray
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import X_REQUIRED, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import NetworkedDevice
from ledfx.devices.addresses import address_text
from ledfx.devices.native_packet import ConnectionlessOutput, NativePacketDevice
from ledfx.devices.output_supervisor import OpenAttempt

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
            return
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
        if error is not None:
            _LOGGER.warning(
                "E1.31 maintenance failed for %s: %s", self._device_name, error
            )


class E131Device(NativePacketDevice[E131Output]):
    """E1.31 device support"""

    class Config(NetworkedDevice.Config):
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
    def config_updated(self, config: object) -> None:
        super().config_updated(config)
        self._set_channel_layout()

    # TEMPORARY, until the design for multicast in E1.31's config lands
    # (see the device lifecycle ledger): the keyword "multicast" in
    # ip_address is not an address. It skips the lookup, and E131Sender
    # gets the keyword, which sends each universe to its own sACN group.
    @override
    def _needs_lookup(self, address: str) -> bool:
        """Multicast is a fixed sACN group, not an address to look up."""
        return address.lower() != "multicast"

    @override
    async def _open_output(
        self, attempt: OpenAttempt
    ) -> ConnectionlessOutput[E131Output]:
        with self.device_lock:
            address = self.config.ip_address
        if self._needs_lookup(address):
            return await super()._open_output(attempt)
        return self._connect_to_multicast()

    def _connect_to_multicast(self) -> ConnectionlessOutput[E131Output]:
        """The output to each universe's sACN multicast group."""
        with self.device_lock:
            self._validate_configuration()
            output = start_e131_output(
                e131_multicast_sender(self.config, self.name),
                self._ledfx.loop,
                self._ledfx.thread_executor,
                self.name,
            )
        return ConnectionlessOutput(
            output, self._supervisor.report_reachable, self.name
        )

    @override
    def _make_sender(self, destination: IPv4Address) -> E131Output:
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
    config: E131Device.Config, destination: IPv4Address, source_name: str
) -> E131Sender:
    return E131Sender(
        channel_layout(config),
        destination=address_text(destination),
        source_name=source_name,
        priority=config.packet_priority,
    )


def e131_multicast_sender(config: E131Device.Config, source_name: str) -> E131Sender:
    """A sender to each universe's sACN multicast group. TEMPORARY: see
    E131Device._needs_lookup."""
    return E131Sender(
        channel_layout(config),
        destination="multicast",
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
