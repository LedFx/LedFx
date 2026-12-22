"""Searching the network by mDNS, for WLEDs (here), for Sendspin servers
(ledfx.sendspin.discovery) and for MQTT brokers (ledfx.mqtt_discovery).
find_wleds only reports the WLEDs; discover_wled_devices, which v1 and
scan_on_startup use, adds each one."""

import asyncio
import ipaddress
import logging
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Literal

from typing_extensions import TypedDict
from zeroconf import (
    IPVersion,
    NotRunningException,
    ServiceStateChange,
    Zeroconf,
)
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
# How long a service that was seen has to say which host it is on.
HOST_REPLY_TIMEOUT_MS = 3000
# As much of a service's name as is shown, and as v2 accepts for a name.
MAX_NAME_LENGTH = 128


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


def browse(
    zeroconf: AsyncZeroconf, service_type: str, on_seen: Callable[[str], object]
) -> AsyncServiceBrowser:
    """Call on_seen, on the loop, with the name of each service of this type
    that appears, until the browser is cancelled."""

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
        zeroconf.zeroconf, [service_type], handlers=[service_changed]
    )


async def ask_service(
    zeroconf: AsyncZeroconf, service_type: str, service_name: str
) -> AsyncServiceInfo | None:
    """Ask a service that was seen which host it is on. None when it does not
    say."""
    info = AsyncServiceInfo(service_type, service_name)
    # async_request returns False on timeout. An SRV record alone still sets
    # info.server, and that host name can be resolved without mDNS's address.
    await info.async_request(zeroconf.zeroconf, HOST_REPLY_TIMEOUT_MS)
    return info if info.server else None


def _take_note_of_its_error(ended: asyncio.Future[None]) -> None:
    """Else asyncio logs the error, when who waited for it was cancelled."""
    if not ended.cancelled():
        ended.exception()


async def search_network(
    service_type: str,
    seconds: float,
    on_found: Callable[[AsyncServiceInfo], Awaitable[None]],
) -> None:
    """Search for this many seconds, and call on_found once with each service
    that says which host it is on, as soon as it has. Ends when the last
    on_found has. Raises Unavailable when the network can't be searched."""
    try:
        zeroconf = AsyncZeroconf()
    except OSError as error:
        raise Unavailable("Searching the network", str(error)) from error

    reported: set[str] = set()

    async def ask_and_report(service_name: str) -> None:
        try:
            info = await ask_service(zeroconf, service_type, service_name)
            if info is None or service_name in reported:
                return
            reported.add(service_name)
            await on_found(info)
        except Exception:
            # Whatever one service answers, the others are still reported.
            _LOGGER.exception("Leaving out %r", service_name)

    async with zeroconf:
        # Whoever is cancelled while waiting for this start cancels it for all,
        # and zeroconf then never closes its sockets. So the browser, which waits
        # for it too, comes after it.
        start = asyncio.ensure_future(zeroconf.zeroconf.async_wait_for_start())
        start.add_done_callback(_take_note_of_its_error)
        try:
            await asyncio.wait([start])  # which a cancel does not pass on to it
            start.result()
        except NotRunningException as error:
            raise Unavailable("Searching the network", "mDNS did not start") from error
        # Left in reverse: the browsing stops, the services already seen are
        # reported, and only then does zeroconf, which that needs, close.
        async with (
            asyncio.TaskGroup() as reports,
            browse(
                zeroconf,
                service_type,
                on_seen=lambda name: reports.create_task(ask_and_report(name)),
            ),
        ):
            await asyncio.sleep(seconds)


def address_of_service(info: AsyncServiceInfo) -> str:
    """The first address that is good outside the service's own network link, or
    its first one, or its host name when it gave none."""
    addresses = info.parsed_addresses()
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if not ip.is_link_local and not ip.is_unspecified:
            return address
    return addresses[0] if addresses else str(info.server).rstrip(".")


def name_of_service(
    info: AsyncServiceInfo, service_type: str, name_property: str
) -> str:
    """The name a service gives itself in this property of its TXT record, or
    its mDNS instance name when it sends none that can be shown. zeroconf puts
    "\ufffd" where the bytes sent aren't UTF-8."""
    name = (info.decoded_properties.get(name_property) or "").strip()
    unusable = "\ufffd" in name or any(unicodedata.category(c) == "Cc" for c in name)
    if not name or unusable:
        return info.name.removesuffix(f".{service_type}").strip(".")
    return name[:MAX_NAME_LENGTH].strip()


def read_wled_host(info: AsyncServiceInfo) -> WLEDHost | None:
    """The host that a WLED says it is on. None when it gives only a name that
    LedFx cannot send to."""
    addresses = tuple(
        IPv4Address(address) for address in info.parsed_addresses(IPVersion.V4Only)
    )
    try:
        name = normalise_host(str(info.server))
    except ValueError as reason:
        # WLED lets a user save such a name, for one with a space at its end.
        if not addresses:
            _LOGGER.warning(
                "Can't use the WLED %r: it gave no IPv4 address, and its host name %s",
                info.name,
                reason,
            )
            return None
        name = address_text(addresses[0])
        _LOGGER.warning(
            "Using the address %s of the WLED %r: its host name %s. "
            "If that address changes, LedFx loses it. Correct the mDNS name "
            "in the WLED's WiFi settings.",
            name,
            info.name,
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
        reported: set[Host] = set()

        async def report(info: AsyncServiceInfo) -> None:
            host = read_wled_host(info)
            if host is None:
                return
            wled = await self._describe(host)
            # One WLED can be seen under two service names.
            if host.name not in reported:
                reported.add(host.name)
                found.append(wled)

        await search_network(WLED_SERVICE, WLED_SEARCH_S, report)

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
            device_id=None if existing is None else existing.id,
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
        self.aiobrowser = browse(
            zeroconf,
            WLED_SERVICE,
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
        info = await ask_service(zeroconf, WLED_SERVICE, service_name)
        host = None if info is None else read_wled_host(info)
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
