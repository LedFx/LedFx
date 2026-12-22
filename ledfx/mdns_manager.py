"""Finding WLEDs by mDNS. find_wleds only reports them; discover_wled_devices,
which v1 and scan_on_startup use, adds each one. Both search the same way."""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Literal

from typing_extensions import TypedDict
from zeroconf import IPVersion, ServiceStateChange, Zeroconf
from zeroconf.asyncio import (
    AsyncServiceBrowser,
    AsyncServiceInfo,
    AsyncZeroconf,
)

from ledfx.configuration.fields import DeviceIdStr
from ledfx.devices.addresses import Host, address_text, look_up, normalise_host
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.errors import Unavailable
from ledfx.events import Event
from ledfx.loop_thread import start_on_loop
from ledfx.names import reported_name
from ledfx.utils import WLED

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

WLED_SERVICE = "_wled._tcp.local."
# How long find_wleds listens. WLEDs answer the first query within a second or
# so; zeroconf asks twice more in this time, for an answer that was lost.
WLED_SEARCH_S = 5.0
# How long a WLED that was seen has to say which host it is on.
HOST_REPLY_TIMEOUT_MS = 3000


class WLEDConfigToAdd(TypedDict):
    """All that adding a WLED takes: it fills in the rest itself."""

    ip_address: Host


@dataclass(frozen=True)
class WLEDHost:
    """Where a WLED is: its host name, and the addresses it gave for that name
    (none when that answer was lost). When nothing can look up its host name,
    name is its first address."""

    name: Host
    addresses: tuple[IPv4Address, ...]

    @property
    def reachable_at(self) -> Host:
        """Its first address, or its host name when it gave no address."""
        return address_text(self.addresses[0]) if self.addresses else self.name


@dataclass(frozen=True)
class FoundWLED:
    """A WLED on the network. To add it, create a device with this type and
    config."""

    type: Literal["wled"]
    name: str
    # Its IP address, or its host name when it gave no address.
    address: Host
    config: WLEDConfigToAdd
    # The device LedFx had at that address when the WLED was found.
    device_id: DeviceIdStr | None


def browse_for_wleds(
    zeroconf: AsyncZeroconf, on_seen: Callable[[str], object]
) -> AsyncServiceBrowser:
    """Call on_seen, on the loop, with the service name of each WLED that
    appears, until the browser is cancelled."""

    def service_changed(
        zeroconf: Zeroconf,
        service_type: str,
        name: str,
        state_change: ServiceStateChange,
    ) -> None:
        _LOGGER.debug(
            "Service %s of type %s state changed: %s", name, service_type, state_change
        )
        if state_change is ServiceStateChange.Added:
            on_seen(name)

    return AsyncServiceBrowser(
        zeroconf.zeroconf, [WLED_SERVICE], handlers=[service_changed]
    )


async def read_wled_host(zeroconf: AsyncZeroconf, service_name: str) -> WLEDHost | None:
    """Ask the WLED seen as service_name which host it is on. None when it
    does not say, or gives only a name that LedFx cannot send to."""
    info = AsyncServiceInfo(WLED_SERVICE, service_name)
    # async_request returns False on timeout. An SRV record alone still sets
    # info.server, and that host name can be resolved without mDNS's address.
    await info.async_request(zeroconf.zeroconf, HOST_REPLY_TIMEOUT_MS)
    if not info.server:
        return None
    addresses = tuple(
        IPv4Address(address) for address in info.parsed_addresses(IPVersion.V4Only)
    )
    try:
        name = normalise_host(info.server)
    except ValueError as reason:
        # WLED lets a user save such a name, for one with a space at its end.
        if not addresses:
            _LOGGER.warning(
                "Can't use the WLED %r: it gave no IPv4 address, and its host name %s",
                service_name,
                reason,
            )
            return None
        name = address_text(addresses[0])
        _LOGGER.warning(
            "Using the address %s of the WLED %r: its host name %s. "
            "If that address changes, LedFx loses it. Correct the mDNS name "
            "in the WLED's WiFi settings.",
            name,
            service_name,
            reason,
        )
    _LOGGER.info("Found WLED device: %s", name)
    return WLEDHost(name, addresses)


class ZeroConfRunner:
    """Searches for WLEDs by mDNS. Loop only.

    Attributes:
        aiobrowser, aiozc: the search that adds what it finds; it stays open.
    """

    def __init__(self, ledfx: "LedFxCore") -> None:
        self.aiobrowser: AsyncServiceBrowser | None = None
        self.aiozc: AsyncZeroconf | None = None
        self._closing: set[asyncio.Task[None]] = set()
        self._ledfx = ledfx

        def on_shutdown(e: Event) -> None:
            start_on_loop(self._ledfx.loop, self.async_close())

        self._ledfx.events.add_listener(on_shutdown, Event.LEDFX_SHUTDOWN)

    async def find_wleds(self, found: list[FoundWLED]) -> None:
        """Search for WLED_SEARCH_S, and append each WLED to found as soon as
        it has answered. Adds no device. Raises Unavailable when the network
        can't be searched."""
        try:
            zeroconf = AsyncZeroconf()
        except OSError as error:
            raise Unavailable("Searching the network", str(error)) from error

        reported: set[Host] = set()

        async def report(service_name: str) -> None:
            try:
                host = await read_wled_host(zeroconf, service_name)
                if host is None:
                    return
                wled = await self._describe(host)
            except Exception:
                # Whatever one WLED answers, the others are still reported.
                _LOGGER.exception("Leaving out the WLED %r", service_name)
                return
            # One WLED can be seen under two service names, or twice.
            if host.name not in reported:
                reported.add(host.name)
                found.append(wled)

        # Left in reverse: the browsing stops, the WLEDs already seen are
        # reported, and only then does zeroconf, which that needs, close.
        async with (
            zeroconf,
            asyncio.TaskGroup() as reports,
            browse_for_wleds(
                zeroconf, on_seen=lambda name: reports.create_task(report(name))
            ),
        ):
            await asyncio.sleep(WLED_SEARCH_S)

    async def _describe(self, host: WLEDHost) -> FoundWLED:
        name, config = await asyncio.gather(
            self._name_of(host), self._config_to_add(host)
        )
        existing = self._ledfx.devices.registered_device_at(host.name, *host.addresses)
        return FoundWLED(
            type="wled",
            name=name,
            address=host.reachable_at,
            config=config,
            device_id=None if existing is None else DeviceIdStr(existing.id),
        )

    @staticmethod
    async def _name_of(host: WLEDHost) -> str:
        """The name the WLED reports, or its host name when it reports none."""
        try:
            name = (await WLED(host.reachable_at).get_config())["name"]
        except (ValueError, KeyError, TypeError) as reason:
            _LOGGER.debug("The WLED at %s gave no name: %r", host.name, reason)
            return host.name
        return reported_name(name, otherwise=host.name)

    async def _config_to_add(self, host: WLEDHost) -> WLEDConfigToAdd:
        """The WLED by its host name, which a new address does not change, or
        by its address when LedFx cannot resolve that name: names ending in
        .local need mDNS in the operating system, and a container has none."""
        if host.addresses:
            try:
                await look_up(host.name, self._ledfx.thread_executor)
            except OutputNotReady as reason:
                _LOGGER.info(
                    "Using the WLED's address %s: %s", host.reachable_at, reason
                )
                return {"ip_address": host.reachable_at}
        return {"ip_address": host.name}

    async def discover_wled_devices(self) -> None:
        """Search for WLEDs, and add each one that LedFx does not have.
        The search stays open until the next one or the shutdown, so a WLED
        that starts later is added too."""
        previous = self.aiobrowser, self.aiozc
        self.aiozc = zeroconf = AsyncZeroconf()
        _LOGGER.info("Browsing for WLED devices...")
        self.aiobrowser = browse_for_wleds(
            zeroconf,
            on_seen=lambda name: start_on_loop(
                self._ledfx.loop, self.add_wled_device(zeroconf, name)
            ),
        )
        # Close the previous scan's instance, or its sockets and thread leak.
        # It is swapped out before the await so overlapping scans can't leak
        # one, and the close is its own task so cancelling this scan can't
        # cut it short.
        task = asyncio.ensure_future(self._close(*previous))
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)
        await asyncio.shield(task)

    async def add_wled_device(self, zeroconf: AsyncZeroconf, service_name: str) -> None:
        """Add the WLED seen as service_name. One LedFx already has, or one it
        cannot reach, raises ValueError: that is no error here."""
        host = await read_wled_host(zeroconf, service_name)
        if host is None:
            return
        config = await self._config_to_add(host)
        devices = self._ledfx.devices
        # By its address too, if that fails by its host name: some names resolve
        # only now and then, or to another machine.
        for ip_address in dict.fromkeys((config["ip_address"], host.reachable_at)):
            try:
                # LedFx may have it by its host name, which nothing matches to an
                # address while it does not resolve, or by another of its
                # addresses.
                for address in host.addresses:
                    devices.check_shared_address(
                        "wled", {"ip_address": host.name}, address
                    )
                await devices.add_new_device("wled", {"ip_address": ip_address})
                return
            except ValueError as reason:
                _LOGGER.debug("Not adding the WLED at %s: %s", ip_address, reason)

    async def async_close(self) -> None:
        """Close the search that adds what it finds."""
        await self._close(self.aiobrowser, self.aiozc)
        if self._closing:
            await asyncio.gather(*self._closing, return_exceptions=True)

    @staticmethod
    async def _close(
        aiobrowser: AsyncServiceBrowser | None, aiozc: AsyncZeroconf | None
    ) -> None:
        if aiobrowser and aiozc:
            _LOGGER.debug("Closing zeroconf listener.")
            try:
                await aiobrowser.async_cancel()
            finally:
                await aiozc.async_close()
            _LOGGER.debug("Zeroconf closed.")
