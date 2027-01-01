"""Finding WLEDs on the network, by mDNS. find_wleds only reports them;
add_wleds, which only v1's find_devices uses, adds each one."""

import asyncio
import logging
import re
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Literal

from typing_extensions import TypedDict
from zeroconf import IPVersion
from zeroconf.asyncio import AsyncServiceInfo

from ledfx.configuration.fields import DeviceId
from ledfx.devices.addresses import Host, address_text, look_up, normalise_host
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.errors import Unavailable
from ledfx.events import Event
from ledfx.finding import (
    Announcement,
    Finder,
    Seen,
    announced_address,
    announced_addresses,
    devices_for,
    has_device,
)
from ledfx.log_records import Named
from ledfx.loop_thread import log_failure_of, start_on_loop
from ledfx.names import reported_name
from ledfx.utils import WLED

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

WLED_SERVICE = "_wled._tcp.local."
# How long a search listens. WLEDs answer the first question within a second or
# so; it is asked twice more in this time, for an answer that was lost.
WLED_SEARCH_S = 5.0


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
    device_id: DeviceId | None


def mac_or_none(mac: object) -> str | None:
    """A MAC address as WLED tells it, in lower case. None for anything else."""
    if isinstance(mac, str) and re.fullmatch("[0-9a-fA-F]{12}", mac):
        return mac.lower()
    return None


def read_wled_host(info: AsyncServiceInfo) -> WLEDHost | None:
    """The host that a WLED says it is on. None when it gives only a name that
    LedFx cannot send to, or that only mDNS knows and mDNS didn't answer."""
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
                Named(info.name),
                reason,
            )
            return None
        name = address_text(addresses[0])
        _LOGGER.warning(
            "Using the address %s of the WLED %r: its host name %s. "
            "If that address changes, LedFx loses it. Correct the mDNS name "
            "in the WLED's WiFi settings.",
            Named(name),
            Named(info.name),
            reason,
        )
    if not addresses and _only_mdns_knows(name):
        _LOGGER.info(
            "Leaving out the WLED %r: it gave no IPv4 address", Named(info.name)
        )
        return None
    _LOGGER.info("Found WLED device: %s", Named(name))
    return WLEDHost(name, addresses)


def _only_mdns_knows(name: Host) -> bool:
    """Whether the name is one in the own network. The system would ask the name
    server for it too, which may be the internet provider's: looking for devices
    stays in the network."""
    return name.endswith(".local")


async def config_to_add(host: WLEDHost) -> WLEDConfigToAdd:
    """The WLED by its address. By its host name, which a new address does not
    change, if that is one for the name server and the server knows it."""
    if host.addresses:
        if _only_mdns_knows(host.name):
            return {"ip_address": host.reachable_at}
        try:
            await look_up(host.name)
        except OutputNotReady as reason:
            _LOGGER.info("Using the WLED's address %s: %s", host.reachable_at, reason)
            return {"ip_address": host.reachable_at}
    return {"ip_address": host.name}


async def read_announcement(info: AsyncServiceInfo) -> Seen | None:
    """What a WLED says of itself by mDNS, without asking it for more."""
    host = read_wled_host(info)
    address = announced_address(info)
    if host is None or address is None:
        return None
    # Not by its name: anybody can announce one, and LedFx would look it up.
    return _seen(info, host, address, {"ip_address": address})


def _seen(
    info: AsyncServiceInfo,
    host: WLEDHost,
    address: Host,
    config: WLEDConfigToAdd,
    its_name: str | None = None,
) -> Seen:
    announced_name = info.name.removesuffix(f".{WLED_SERVICE}")
    return Seen(
        id=mac_or_none(info.decoded_properties.get("mac")) or host.name,
        name=announced_name if its_name is None else its_name,
        address=address,
        to_add={"ip_address": config["ip_address"]},
        addresses=announced_addresses(info),
        host_name=host.name,
        said_its_name=its_name is not None,
    )


async def _who_is_at(ledfx: "LedFxCore", address: str) -> str | None:
    try:
        return mac_or_none((await WLED(address).get_config()).get("mac"))
    except (ValueError, TypeError):  # no answer, or not a WLED's
        return None


WLED_FINDER = Finder(
    kind="device",
    next_step="add",
    is_in_use=lambda ledfx, seen: has_device(ledfx, "wled", seen),
    announcement=Announcement(WLED_SERVICE, read_announcement),
    who_is_at=_who_is_at,
    is_followed=True,
)


class WLEDDiscovery:
    """Searches for WLEDs. Loop only."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        # The search that adds what it finds, until the next one or the shutdown.
        self._adding: asyncio.Task[None] | None = None
        self._ledfx.events.add_listener(self._on_shutdown, Event.LEDFX_SHUTDOWN)

    def _on_shutdown(self, event: Event) -> None:
        self.stop_adding()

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
            self._ledfx.found.note(
                "wled",
                _seen(info, host, wled.address, wled.config, its_name=wled.name),
            )
            # One WLED can be seen under two service names.
            if host.name not in reported:
                reported.add(host.name)
                found.append(wled)

        await self._ledfx.mdns.search(WLED_SERVICE, WLED_SEARCH_S, report)

    async def _describe(self, host: WLEDHost) -> FoundWLED:
        name, config = await asyncio.gather(self._name_of(host), config_to_add(host))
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
            _LOGGER.debug("The WLED at %s gave no name: %r", Named(host.name), reason)
            return host.name
        return reported_name(name, otherwise=host.name)

    def add_wleds(self) -> None:
        """Search for WLEDs, and add each one that LedFx does not have. It goes
        on until the next time or the shutdown, so a WLED that starts later is
        added too."""
        before = self._adding
        self._adding = asyncio.create_task(self._add_each_wled())
        log_failure_of(self._adding)
        if before is not None:
            before.cancel()

    def stop_adding(self) -> None:
        if self._adding is not None:
            self._adding.cancel()
            self._adding = None

    async def _add_each_wled(self) -> None:
        _LOGGER.info("Browsing for WLED devices...")
        mdns = self._ledfx.mdns
        try:
            async with mdns.hearing(
                WLED_SERVICE,
                on_heard=lambda name: start_on_loop(
                    self._ledfx.loop, self.add_wled_device(name)
                ),
            ):
                await mdns.ask(WLED_SERVICE, WLED_SEARCH_S)
                await asyncio.Event().wait()  # until this is cancelled
        except Unavailable as error:
            _LOGGER.warning("Can't look for WLEDs: %s", error)

    async def add_wled_device(self, service_name: str) -> None:
        """Add the WLED seen as service_name. One LedFx already has, or one it
        cannot reach, raises ValueError: that is no error here."""
        info = await self._ledfx.mdns.host_of(WLED_SERVICE, service_name)
        host = None if info is None else read_wled_host(info)
        if info is None or host is None:
            return
        mac = mac_or_none(info.decoded_properties.get("mac"))
        if mac is not None and (its := devices_for(self._ledfx, "wled", mac)):
            _LOGGER.info(
                "Not adding the WLED at %s: LedFx has it as %r",
                host.reachable_at,
                its[0].name,
            )
            return
        config = await config_to_add(host)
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
