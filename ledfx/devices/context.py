"""What a device may use of the core: DeviceContext.

The core builds one DeviceContext and the DeviceManager hands it to every
device it creates, in place of the core itself. It holds its parts, so a
test builds a real one (tests/test_utilities/device_context.py) instead of
a mock of the whole core.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from concurrent.futures import Executor
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Protocol, TypeVar, TypeVarTuple

from led_protocols.artnet import ArtNetLayout
from led_protocols.e131 import ChannelLayout

from ledfx.configuration.hubs import own_settings
from ledfx.configuration.models import DeviceEntry, LedFxConfig
from ledfx.configuration.plugin import PluginConfig
from ledfx.devices.addresses import Host, look_up
from ledfx.devices.shared_universes import SharedUniverses
from ledfx.events import Events
from ledfx.loop_thread import wait_despite_cancel

if TYPE_CHECKING:
    from ledfx.virtuals import Virtual

_LOGGER = logging.getLogger(__name__)

# The result and the arguments of a call run_blocking runs.
_T = TypeVar("_T")
_Args = TypeVarTuple("_Args")


class DeviceSettings(Protocol):
    """The global settings devices read. Read at each use, not copied: an
    API config update or an import changes them while devices run."""

    @property
    def flush_on_deactivate(self) -> bool:
        """Whether a device sends a black frame when its last virtual stops."""
        ...

    @property
    def create_segments(self) -> bool:
        """WLED's default for making a virtual of each of its segments."""
        ...

    @property
    def openrgb_create_segments(self) -> bool:
        """OpenRGB's default for making a virtual of each of its zones."""
        ...


class DeviceVirtuals(Protocol):
    """The one VirtualManager lookup a device makes: the virtuals that have
    segments on it, by id."""

    def get(self, virtual_id: str, /) -> Virtual | None:
        """The virtual with this id, or None. Safe from any thread."""
        ...


class DeviceEntries(Protocol):
    """The config store, as far as a device writes its own stored entry."""

    replaced: bool
    """Whether an import or a reset has replaced the config: LedFx runs on the new
    one only after its restart."""

    def device_entry(self, id: str) -> DeviceEntry | None:
        """The stored entry of the device with this id, or None."""
        ...

    def request_save(self) -> None:
        """Schedule a save. Safe from any thread."""
        ...


class KnownLights(Protocol):
    """What LedFx knows of the lights in the network, by what tells each from the
    others of its type (DeviceEntry.hardware_id)."""

    async def is_another_light(
        self, type_id: str, device_id: str, hardware_id: str, answers: str
    ) -> bool:
        """Whether answers, who answers at the address of this device, is another
        light than the device's own. If not, that got a new board. Loop only."""
        ...

    def ids_beside(self, device_id: str) -> frozenset[str]:
        """The hardware_id of each other device behind the same hub. Loop only."""
        ...

    def is_anothers(
        self, type_id: str, device_id: str, hardware_id: str | None, address: str
    ) -> bool:
        """Whether the light that last answered a search at this address is the one of
        another device. Only of a type that LedFx can't ask who it is
        (Finder.only_a_search_tells). Loop only."""
        ...

    def has_left(
        self, type_id: str, device_id: str, hardware_id: str | None, address: str
    ) -> bool:
        """Whether this address isn't the device's own light's any more: that is
        elsewhere, or another device uses the address. Loop only."""
        ...


class _HasConfig(Protocol):
    @property
    def config(self) -> LedFxConfig: ...


class CoreSettings:
    """DeviceSettings read from the core's config at each use: an import
    or a reset replaces the core's config object."""

    def __init__(self, core: _HasConfig) -> None:
        self._core = core

    @property
    def flush_on_deactivate(self) -> bool:
        return self._core.config.flush_on_deactivate

    @property
    def create_segments(self) -> bool:
        return self._core.config.create_segments

    @property
    def openrgb_create_segments(self) -> bool:
        return self._core.config.openrgb_create_segments


class DeviceContext:
    """What a device may use of the core. Built once by the core, and
    shared by every device."""

    def __init__(
        self,
        events: Events,
        loop: asyncio.AbstractEventLoop,
        executor: Executor | None,
        settings: DeviceSettings,
        virtuals: DeviceVirtuals,
        entries: DeviceEntries,
        lights: KnownLights,
    ) -> None:
        self._events = events
        self._loop = loop
        # None is the loop's default executor.
        self._executor = executor
        self._settings = settings
        self._virtuals = virtuals
        self._entries = entries
        self._lights = lights
        self._artnet_senders = SharedUniverses[ArtNetLayout](loop, self.run_blocking)
        self._sacn_senders = SharedUniverses[ChannelLayout](loop, self.run_blocking)

    @property
    def events(self) -> Events:
        """The event bus, to fire device events. Safe from any thread."""
        return self._events

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        """The event loop, for the device's background tasks and to hand
        work to it from another thread."""
        return self._loop

    @property
    def settings(self) -> DeviceSettings:
        """The global settings devices read."""
        return self._settings

    @property
    def lights(self) -> KnownLights:
        """Which light is which, for a device that finds another one."""
        return self._lights

    @property
    def artnet_senders(self) -> SharedUniverses[ArtNetLayout]:
        """The senders that Art-Net devices share. Loop only."""
        return self._artnet_senders

    @property
    def sacn_senders(self) -> SharedUniverses[ChannelLayout]:
        """The senders that sACN devices share. Loop only."""
        return self._sacn_senders

    @property
    def virtuals(self) -> DeviceVirtuals:
        """The virtuals, to find those the device feeds."""
        return self._virtuals

    async def run_blocking(
        self,
        function: Callable[[*_Args], _T],
        *args: *_Args,
        discard: Callable[[_T], None] | None = None,
    ) -> _T:
        """Run function(*args) in the executor, and return its result. A
        waiter cancelled meanwhile still waits for the call to finish, then
        is cancelled: the call may change the device (start a stream, open
        a port), and what runs after the cancel must see that. A cancelled
        waiter ends cancelled however the call ends: an error the call
        raises then is logged at debug, not raised, so the cancel is not
        lost. Its result is lost: give discard, which also runs in the
        executor, for a result that must be closed (an open port). Loop
        only."""
        call = self._loop.run_in_executor(self._executor, function, *args)
        try:
            await wait_despite_cancel(call)
        except asyncio.CancelledError:
            await self._drop_outcome(call, discard)
            raise
        return call.result()

    async def _drop_outcome(
        self, call: asyncio.Future[_T], discard: Callable[[_T], None] | None
    ) -> None:
        """Deal with a finished call whose waiter was cancelled: log its
        error, or discard its result. Loop only."""
        if call.cancelled():
            return
        error = call.exception()
        if error is not None:
            _LOGGER.debug(
                "A blocking call failed after its waiter was cancelled",
                exc_info=error,
            )
            return
        if discard is None:
            return
        try:
            await self.run_blocking(discard, call.result())
        except Exception:
            _LOGGER.debug(
                "Discarding a cancelled blocking call's result failed", exc_info=True
            )

    def save_device_config(self, device_id: str, config: PluginConfig) -> None:
        """Write config to the device's stored entry, and ask for a save:
        what a device found out itself (a probed pixel count) outlives a
        restart. Nothing is written for a device with no stored entry (one
        being added, before the DeviceManager stores it), nor into a config that
        has replaced the one it runs with."""
        entry = self._entries.device_entry(device_id)
        if entry is not None and not self._entries.replaced:
            # Not what its hub has: the DeviceManager stores that, on the loop.
            entry.config = own_settings(entry, config.as_dict())
            self._entries.request_save()

    def save_hardware_id(self, device_id: str, hardware_id: str | None) -> None:
        """Write what tells the device from others of its type to its stored
        entry, as save_device_config writes its config."""
        entry = self._entries.device_entry(device_id)
        if entry is not None and not self._entries.replaced:
            entry.hardware_id = hardware_id
            self._entries.request_save()

    async def look_up(self, host: Host) -> IPv4Address:
        """What host names now. Raises OutputNotReady if it does not resolve in
        time; unlike run_blocking, the wait stops at the timeout, and the
        resolver call is left to finish on its own thread. Loop only."""
        return await look_up(host)
