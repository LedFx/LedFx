"""The hubs that LedFx has: the bridges and servers that its devices are behind.
How config.json has them is in ledfx.configuration.hubs.

LedFx asks each hub once a minute whether it is there. A Hue bridge that has
another address by now is followed there once it has proved to be the same one:
until then nobody at that address gets its login."""

import asyncio
import logging
from collections.abc import Sequence
from ipaddress import IPv4Address
from typing import TYPE_CHECKING

from ledfx.configuration.models import HubEntry, HubType
from ledfx.devices.addresses import address_text, look_up
from ledfx.devices.hue import HueDevice
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.hue_bridge import BridgeIdentity, HubTrouble, identity_at, takes_login
from ledfx.loop_thread import assert_loop_thread, start_on_loop
from ledfx.names import name_and_id
from ledfx.trouble import Trouble, TroubleCode, trouble_after_failure
from ledfx.utils import is_this_computer

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

SECONDS_BETWEEN_CHECKS = 60.0
# After an address where the bridge was announced, and was not. Anybody in the
# network can announce anything.
SECONDS_BEFORE_ANOTHER_ADDRESS = 10.0
_MOST_ADDRESSES = 4
_CONNECT_S = 5.0


class HubManager:
    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        # By the hub's id. A hub that is not in it was not asked yet.
        self._troubles: dict[str, Trouble | None] = {}
        # The hubs that are looked for at another address now, or were just now.
        self._looked_for: set[str] = set()
        self._told_new_certificate: set[str] = set()

    def start(self) -> None:
        """Ask the hubs whether they are there, now and once a minute. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        # First, so that an error in one check doesn't end them all.
        self._ledfx.loop.call_later(SECONDS_BETWEEN_CHECKS, self.start)
        if self._ledfx.config.hubs:
            start_on_loop(self._ledfx.loop, self.check_all())

    async def check_all(self) -> None:
        """Ask every hub whether it is there. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        hubs = list(self._ledfx.config.hubs)
        self._troubles = {
            hub.id: self._troubles[hub.id] for hub in hubs if hub.id in self._troubles
        }
        await asyncio.gather(*(self._check(hub) for hub in hubs))

    def trouble_of(self, hub_id: str) -> Trouble | None:
        """Why a hub can't be used, or None when all is well or nothing is known
        yet. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        return self._troubles.get(hub_id)

    def at(self, hub_type: HubType, address: IPv4Address, port: int) -> list[HubEntry]:
        """The hubs of this type at an address and port, where a bridge or server
        was found, say. LedFx can have two logins at one bridge: those are two
        hubs. One that is stored by its host name is there when a device behind
        it has looked the name up. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        # Its addresses are all one place.
        is_here = _is_here(str(address))
        return [
            hub
            for hub in self._ledfx.config.hubs
            if hub.type == hub_type
            and hub.port == port
            and any(
                place == str(address) or (is_here and _is_here(place))
                for place in self._places(hub)
            )
        ]

    def bridge_announced(
        self, bridge_id: str, addresses: Sequence[IPv4Address]
    ) -> None:
        """A Hue bridge says in the network that it is at these addresses. When it is
        one that LedFx no longer finds where it was, LedFx looks whether that is true.
        Loop only."""
        assert_loop_thread(self._ledfx.loop)
        announced = [address_text(address) for address in addresses[:_MOST_ADDRESSES]]
        for hub in self._ledfx.config.hubs:
            others = [address for address in announced if address != hub.address]
            if (
                others
                and hub.bridge_id == bridge_id.lower()
                and _is_address(hub.address)
                and hub.id not in self._looked_for
            ):
                self._looked_for.add(hub.id)
                start_on_loop(self._ledfx.loop, self._look_for(hub, others))

    # ---- one hub ----
    async def _check(self, hub: HubEntry) -> None:
        address = hub.address
        try:
            await self._ask(hub)
        except HubTrouble as trouble:
            before = self._troubles.get(hub.id)
            now = trouble_after_failure(before, trouble.reason, trouble.code)
        else:
            now = None
        if self._has(hub) and hub.address == address:
            self._troubles[hub.id] = now

    async def _ask(self, hub: HubEntry) -> None:
        """Raises HubTrouble when the hub can't be used."""
        try:
            address = address_text(await look_up(hub.address))
        except OutputNotReady as error:
            raise HubTrouble(
                "Its address could not be found", TroubleCode.UNKNOWN_HOST
            ) from error
        if hub.type == "openrgb":
            await _connect(address, hub.port)
            return
        stored_address, login = hub.address, hub.login
        identity = await identity_at(address, hub.port)
        if hub.bridge_id not in (None, identity.bridge_id):
            raise HubTrouble(
                "Another Hue bridge answers at its address",
                TroubleCode.NOT_THIS_SERVICE,
            )
        if login is None or not login.username:
            raise HubTrouble("It is not paired with LedFx", TroubleCode.WRONG_LOGIN)
        if hub.certificate not in (None, identity.certificate):
            if hub.was_followed:
                raise HubTrouble(
                    "Another device answers at its address",
                    TroubleCode.NOT_THIS_SERVICE,
                )
            self._tell_new_certificate(hub)
            return
        if not await takes_login(
            address,
            hub.port,
            username=login.username,
            certificate=identity.certificate,
        ):
            raise HubTrouble(
                "It no longer accepts LedFx: pair it again", TroubleCode.WRONG_LOGIN
            )
        unchanged = (hub.address, hub.login) == (stored_address, login)
        is_new = None in (hub.bridge_id, hub.certificate)
        if is_new and unchanged and self._has(hub):
            # Only now: a bridge that doesn't know the login may be another one,
            # and the login must never follow that one.
            hub.bridge_id = identity.bridge_id
            hub.certificate = identity.certificate
            self._ledfx.config_store.request_save()

    def _tell_new_certificate(self, hub: HubEntry) -> None:
        if hub.id not in self._told_new_certificate:
            self._told_new_certificate.add(hub.id)
            _LOGGER.warning(
                "%s has another certificate than before. LedFx goes on using it at"
                " its address, but would not follow it to another one.",
                name_and_id(hub.name, hub.id),
            )

    async def _look_for(self, hub: HubEntry, addresses: Sequence[str]) -> None:
        before = hub.address
        try:
            # Now, as the bridge can have moved since the last time.
            await self._check(hub)
            if self._troubles.get(hub.id) is None:
                return
            for there in addresses:
                is_there = await self._is_at(hub, there)
                if hub.address != before or not self._has(hub):
                    return
                if is_there:
                    self._move(hub, there, hub.certificate or "")
                    return
        finally:
            self._ledfx.loop.call_later(
                SECONDS_BEFORE_ANOTHER_ADDRESS, self._looked_for.discard, hub.id
            )

    async def _is_at(self, hub: HubEntry, address: str) -> bool:
        """Whether the bridge that hub had is at address."""
        try:
            identity = await identity_at(address, hub.port)
        except HubTrouble as trouble:
            _LOGGER.info(
                "%s was announced at %s, and is not there: %s",
                name_and_id(hub.name, hub.id),
                address,
                trouble.reason,
            )
            return False
        return identity == BridgeIdentity(hub.bridge_id or "", hub.certificate or "")

    def _move(self, hub: HubEntry, address: str, certificate: str) -> None:
        """The hub is at address now, with every device behind it. Whoever was
        there just now can pass a bridge's answers on, and stop doing so later: so
        from now on every request asks for the certificate."""
        _LOGGER.info(
            "%s has moved from %s to %s",
            name_and_id(hub.name, hub.id),
            hub.address,
            address,
        )
        hub.address = address
        hub.found_at = address
        self._troubles[hub.id] = None
        self._ledfx.config_store.request_save()
        for entry in list(self._ledfx.config.devices):
            device = self._ledfx.devices.get(entry.id)
            if entry.hub_id == hub.id and isinstance(device, HueDevice):
                device.bridge_moved(address, certificate)

    def _has(self, hub: HubEntry) -> bool:
        """Whether hub is still one of LedFx's: a wait may lie in between. None is
        once an import has replaced the config."""
        return (
            not self._ledfx.stopping
            and not self._ledfx.config_store.replaced
            and any(own is hub for own in self._ledfx.config.hubs)
        )

    def _places(self, hub: HubEntry) -> set[str]:
        """What it is stored by, and what its devices looked that up as."""
        devices = self._ledfx.devices
        behind = [
            devices.get(entry.id)
            for entry in self._ledfx.config.devices
            if entry.hub_id == hub.id
        ]
        return {hub.address} | {
            str(address)
            for device in behind
            if device is not None
            for address in devices.destinations_of(device)
        }


def _is_here(host: str) -> bool:
    """Whether host is this computer: by localhost, a loopback address, or an address
    that it has in a network."""
    if host == "localhost":
        return True
    try:
        return is_this_computer(IPv4Address(host))
    except ValueError:  # a name
        return False


async def _connect(address: str, port: int) -> None:
    try:
        async with asyncio.timeout(_CONNECT_S):
            _reader, writer = await asyncio.open_connection(address, port)
    except (TimeoutError, OSError) as error:
        raise HubTrouble(
            "Nothing answers at its address", TroubleCode.NO_ANSWER
        ) from error
    writer.close()


def _is_address(host: str) -> bool:
    try:
        IPv4Address(host)
    except ValueError:  # a name: whoever runs the network says where it is
        return False
    return True
