"""The hubs that LedFx has: the bridges and servers that its devices are behind.
How config.json has them is in ledfx.configuration.hubs.

LedFx asks each hub once a minute whether it is there. A Hue bridge that has
another address by now is followed there once it has proved to be the same one:
until then nobody at that address gets its login."""

import asyncio
import logging
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import TYPE_CHECKING

from ledfx.configuration.fields import DeviceId
from ledfx.configuration.hubs import HUB_NAMES
from ledfx.configuration.models import HubEntry, HubLogin, HubType
from ledfx.devices import Device
from ledfx.devices.addresses import address_text
from ledfx.devices.hue import HueDevice
from ledfx.errors import Conflict, InUse, Invalid, NeedsPairing, NotFound, NotReady
from ledfx.hue_bridge import (
    ANOTHER_BRIDGE,
    BridgeAccess,
    BridgeIdentity,
    HubTrouble,
    identity_at,
    looked_up,
    not_accepted,
    takes_login,
)
from ledfx.ids import IdKind, new_id
from ledfx.loop_thread import assert_loop_thread, start_on_loop
from ledfx.messages import Message, Sentence
from ledfx.names import NAME_IN_BODY, ensure_unique_name, first_free_name, name_and_id
from ledfx.trouble import NO_ANSWER, Trouble, TroubleCode, trouble_after_failure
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


@dataclass(frozen=True)
class HubKind:
    """What people read about hubs of one type."""

    name: str
    # What to call one in a sentence.
    word: str
    # What a device behind it says while it can't be used.
    not_usable: Sentence
    # What people get from it, in one sentence.
    summary: str
    # What to say, and to do, when it has no devices to offer.
    nothing_behind: str


HUB_KINDS: Mapping[HubType, HubKind] = {
    "hue": HubKind(
        name=HUB_NAMES["hue"],
        word="bridge",
        not_usable=Sentence(
            "device_bridge_not_usable",
            "This device's bridge, \"{name}\", can't be used right now.",
        ),
        summary="Controls the lights in your Philips Hue entertainment areas.",
        nothing_behind="This bridge has no entertainment area. Make one in the Hue"
        " app, under Settings, Entertainment areas.",
    ),
    "openrgb": HubKind(
        name=HUB_NAMES["openrgb"],
        word="server",
        not_usable=Sentence(
            "device_server_not_usable",
            "This device's server, \"{name}\", can't be used right now.",
        ),
        summary="Lights up the RGB parts of a computer that runs OpenRGB.",
        nothing_behind="OpenRGB hasn't found any devices on its computer. Look for "
        "them in OpenRGB on that computer first.",
    ),
}


@dataclass(frozen=True)
class _Answer:
    """How a hub was when it was last asked."""

    hub: HubEntry
    trouble: Trouble | None


class HubManager:
    """An entry in the config never gets another address, port, login or bridge: a
    new entry with the same id takes its place. So who has waited sees whether the
    hub is still the one that it was (_has, ensure_still), and an answer never
    counts for another."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        # By the hub's id.
        self._answers: dict[str, _Answer] = {}
        self._is_started = False
        # The hubs that are looked for at another address now, or were just now.
        self._looked_for: set[str] = set()

    def start(self) -> None:
        """Ask the hubs whether they are there, now and once a minute. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        self._is_started = True
        # First, so that an error in one check doesn't end them all.
        self._ledfx.loop.call_later(SECONDS_BETWEEN_CHECKS, self.start)
        if self._ledfx.config.hubs:
            start_on_loop(self._ledfx.loop, self.check_all())

    async def check_all(self) -> None:
        """Ask every hub whether it is there. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        hubs = list(self._ledfx.config.hubs)
        ids = {hub.id for hub in hubs}
        self._answers = {id: self._answers[id] for id in self._answers.keys() & ids}
        await asyncio.gather(*(self._check(hub) for hub in hubs))

    def check_changed(self) -> None:
        """After a change of the devices: each keeps to the bridge that its hub knows,
        and a hub that is new, or has another address or login than when it was asked,
        is asked now. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        for hub in self._ledfx.config.hubs:
            self._keep_devices_to(hub)
        if not self._is_started:
            return
        for hub in self._ledfx.config.hubs:
            if self._answer_of(hub.id) is None:
                start_on_loop(self._ledfx.loop, self._check(hub))

    def trouble_of(self, hub_id: str) -> Trouble | None:
        """Why a hub can't be used, or None when all is well or nothing is known
        yet. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        answer = self._answer_of(hub_id)
        return None if answer is None else answer.trouble

    def id_for_device(self, device_id: str) -> str | None:
        """The hub that a device is behind, or None. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        entry = self._ledfx.config_store.device_entry(device_id)
        return None if entry is None else entry.hub_id

    def trouble_for_devices(self, hub_id: str) -> Trouble | None:
        """What each device behind a hub shows while that can't be used: which one it
        is. The hub says the rest, once for all of them. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        trouble = self.trouble_of(hub_id)
        if trouble is None:
            return None
        hub = self.get_or_raise(hub_id)
        return Trouble(
            HUB_KINDS[hub.type].not_usable(name=hub.name),
            trouble.since,
            TroubleCode.HUB,
        )

    def is_online(self, hub_id: str) -> bool:
        """Whether the hub was there, and usable, when it was last asked. Loop
        only."""
        assert_loop_thread(self._ledfx.loop)
        answer = self._answer_of(hub_id)
        return answer is not None and answer.trouble is None

    def all(self) -> list[HubEntry]:
        """Loop only."""
        assert_loop_thread(self._ledfx.loop)
        return list(self._ledfx.config.hubs)

    def get_or_raise(self, hub_id: str) -> HubEntry:
        """Loop only."""
        assert_loop_thread(self._ledfx.loop)
        for hub in self._ledfx.config.hubs:
            if hub.id == hub_id:
                return hub
        raise NotFound("Hub", hub_id)

    def device_ids_behind(self, hub_id: str) -> list[str]:
        """Also those that LedFx could not load. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        return [e.id for e in self._ledfx.config.devices if e.hub_id == hub_id]

    # ---- changes that a client asks for ----
    async def add_server(self, address: str, port: int, name: str | None) -> HubEntry:
        """Add an OpenRGB server, also one that does not answer. Raises InUse when
        LedFx has it, or the name. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        self._refuse_known_server(address, port)
        names = {hub.id: hub.name for hub in self._ledfx.config.hubs}
        if name is None:
            name = first_free_name(HUB_NAMES["openrgb"], names.values())
        ensure_unique_name("hub", name, names, loc=NAME_IN_BODY)
        hub = HubEntry(
            id=new_id(IdKind.HUB, taken=names),
            type="openrgb",
            name=name,
            address=address,
            port=port,
            login=None,
        )
        self._ledfx.config.hubs.append(hub)
        self._changed()
        await self._check(hub)
        return self._as_it_is_now(hub)

    async def change(
        self, hub_id: str, *, name: str | None, address: str, port: int
    ) -> HubEntry:
        """Give a hub another name, address or port: all of it or nothing. Every
        device behind it goes along. A Hue bridge has to be the same one: raises
        NeedsPairing for another, whose login LedFx does not have, NotReady when
        nobody answers there, and Conflict when the hub was changed meanwhile. Loop
        only."""
        assert_loop_thread(self._ledfx.loop)
        hub = self.get_or_raise(hub_id)
        is_elsewhere = (address, port) != (hub.address, hub.port)
        certificate = ""
        if is_elsewhere and hub.type == "hue":
            if port != hub.port:
                raise Invalid(
                    Message(
                        "hue_bridge_port_fixed", "A Hue bridge can't use another port"
                    ),
                    loc=("body", "port"),
                )
            certificate = await self._certificate_of_same(hub, address)
            self.ensure_still(hub)
        if name is not None:
            names = {other.id: other.name for other in self._ledfx.config.hubs}
            ensure_unique_name("hub", name, names, hub_id, loc=NAME_IN_BODY)
        if is_elsewhere and hub.type == "openrgb":
            self._refuse_known_server(address, port, moving=hub)
        if name is not None:
            hub.name = name
        if is_elsewhere:
            if hub.type == "hue":
                hub = self._move(hub, address, certificate)
            else:
                hub = self._move_server(hub, address, port)
        self._changed()
        if is_elsewhere:
            await self._check(hub)
        return self._as_it_is_now(hub)

    def _as_it_is_now(self, hub: HubEntry) -> HubEntry:
        """Somebody else can have changed it during a wait, and what LedFx knows of a
        hub is of its present entry."""
        for own in self._ledfx.config.hubs:
            if own.id == hub.id:
                return own
        return hub

    def remove(self, hub_id: str, *, with_devices: bool) -> None:
        """Forget a hub, and its login. Raises InUse while a device is behind it,
        unless those are to go too. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        hub = self.get_or_raise(hub_id)
        behind = self.device_ids_behind(hub_id)
        if behind and not with_devices:
            raise InUse(
                Message(
                    "hub_has_devices",
                    '"{name}" still has devices. Remove them first, or remove them '
                    "along with it.",
                    name=hub.name,
                ),
                "device",
                behind[0],
            )
        for device_id in behind:
            # One can have gone with the one before it.
            if device_id in self.device_ids_behind(hub_id):
                self._ledfx.virtuals.remove_device(DeviceId(device_id))
        self._ledfx.config_store.drop_unused_hubs([hub_id])
        self._tell()

    @contextmanager
    def dropping_those_left_empty(self) -> Generator[None, None, None]:
        """For v1, which knows no hubs: one goes with the last device that is
        removed inside this. Nobody could remove it, or its login, there. Loop
        only."""
        assert_loop_thread(self._ledfx.loop)
        in_use = {e.hub_id for e in self._ledfx.config.devices if e.hub_id is not None}
        try:
            yield
        finally:
            self._ledfx.config_store.drop_unused_hubs(in_use)
            self._tell()

    def _refuse_known_server(
        self, address: str, port: int, *, moving: HubEntry | None = None
    ) -> None:
        for hub in self._ledfx.config.hubs:
            if hub is moving or (hub.type, hub.port) != ("openrgb", port):
                continue
            if self._is_at_place(hub, address):
                raise InUse(
                    Message(
                        "openrgb_server_address_taken",
                        '"{name}" is already at this address and port',
                        name=hub.name,
                    ),
                    "hub",
                    hub.id,
                    loc=("body", "address"),
                )

    async def _certificate_of_same(self, hub: HubEntry, address: str) -> str:
        """The certificate of hub's bridge, once it has answered at address."""
        pair_again = NeedsPairing(
            Message(
                "hue_bridge_not_recognised",
                "LedFx can't confirm that this is the same bridge. Pair with the one "
                "at {address}.",
                address=address,
            )
        )
        if hub.bridge_id is None or hub.certificate is None:
            raise pair_again
        try:
            found = await identity_at(await looked_up(address), hub.port)
        except HubTrouble as trouble:
            if trouble.code is TroubleCode.NOT_THIS_SERVICE:
                raise pair_again from trouble
            raise NotReady(trouble.told) from trouble
        if found != BridgeIdentity(hub.bridge_id, hub.certificate):
            raise pair_again
        return hub.certificate

    def _move_server(self, hub: HubEntry, address: str, port: int) -> HubEntry:
        hub = self._replace(hub, address=address, port=port)
        for device in self._devices_behind(hub):
            device.update_config({"ip_address": address, "port": port}, runtime=True)
        return hub

    def _replace(self, hub: HubEntry, **changes: object) -> HubEntry:
        now = hub.model_copy(update=changes)
        self._ledfx.config.hubs = [
            now if own is hub else own for own in self._ledfx.config.hubs
        ]
        return now

    def ensure_still(self, hub: HubEntry) -> None:
        """After a wait: raises NotReady when what runs has no say any more, NotFound
        when hub is gone, and Conflict when it is another by now. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        ensure_not_restarting(self._ledfx)
        if self.get_or_raise(hub.id) is not hub:
            raise Conflict(
                Message(
                    "hub_changed_meanwhile",
                    '"{name}" changed in the meantime. Try again.',
                    name=hub.name,
                )
            )

    def _changed(self) -> None:
        self._ledfx.config_store.request_save()
        self._tell()

    def _tell(self) -> None:
        """A client may show something else now."""
        self._ledfx.derived_changes.look_soon()
        self._ledfx.found.hubs_changed()

    def _devices_behind(self, hub: HubEntry) -> list[Device]:
        """Those that are loaded."""
        devices = [self._ledfx.devices.get(i) for i in self.device_ids_behind(hub.id)]
        return [device for device in devices if device is not None]

    def at(self, hub_type: HubType, address: IPv4Address, port: int) -> list[HubEntry]:
        """The hubs of this type at an address and port, where a bridge or server
        was found, say. LedFx can have two logins at one bridge: those are two
        hubs. One that is stored by its host name is there when a device behind
        it has looked the name up. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        return [
            hub
            for hub in self._ledfx.config.hubs
            if (hub.type, hub.port) == (hub_type, port)
            and self._is_at_place(hub, str(address))
        ]

    def _is_at_place(self, hub: HubEntry, host: str) -> bool:
        """Whether hub is stored by host, or known to be there. The addresses of this
        computer are all one place."""
        places = self._places(hub)
        return host in places or (_is_here(host) and any(map(_is_here, places)))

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
        try:
            await self._ask(hub)
        except HubTrouble as trouble:
            self._note(hub, trouble)
        else:
            self._note(hub, None)

    def _note(self, hub: HubEntry, trouble: HubTrouble | None) -> None:
        """What a hub has just answered, or why it didn't."""
        now = None
        if trouble is not None:
            before = self.trouble_of(hub.id)
            now = trouble_after_failure(before, trouble.told, trouble.code)
        if self._has(hub):
            self._answers[hub.id] = _Answer(hub, now)
            self._ledfx.derived_changes.look_soon()

    def refusal(self, hub: HubEntry, trouble: HubTrouble) -> NeedsPairing | NotReady:
        """What to answer to who wants something of a hub that can't be used. The hub
        shows its trouble from now on. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        self._note(hub, trouble)
        return _refusal(hub, trouble)

    def answered(self, hub: HubEntry) -> None:
        """A hub has just done what was asked of it: it is online again. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        self._note(hub, None)

    async def ensure_usable(self, hub: HubEntry) -> None:
        """Ask a hub before something is done with it: raises NeedsPairing when its
        bridge doesn't accept LedFx, and NotReady when it can't be used otherwise.
        Loop only."""
        assert_loop_thread(self._ledfx.loop)
        try:
            await self._ask(hub)
        except HubTrouble as trouble:
            raise self.refusal(hub, trouble) from trouble
        self.answered(hub)

    async def _ask(self, hub: HubEntry) -> None:
        """Raises HubTrouble when the hub can't be used."""
        if hub.type == "openrgb":
            await _connect(await looked_up(hub.address), hub.port)
        else:
            await self.access_to(hub)

    async def access_to(self, hub: HubEntry) -> BridgeAccess:
        """How to ask the bridge of a Hue hub, which has just accepted the login.
        Raises HubTrouble when it can't be used. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        address = await looked_up(hub.address)
        login = hub.login
        identity = await identity_at(address, hub.port)
        if hub.bridge_id not in (None, identity.bridge_id):
            raise _another_bridge()
        if login is None or not login.username:
            raise HubTrouble(
                Message(
                    "hue_bridge_not_paired", "LedFx is not paired with the Hue bridge."
                ),
                TroubleCode.WRONG_LOGIN,
            )
        if hub.certificate not in (None, identity.certificate):
            raise _another_bridge()
        access = BridgeAccess(
            host=hub.address,
            address=IPv4Address(address),
            certificate=identity.certificate,
            username=login.username,
            clientkey=login.clientkey,
            application_id=None,
        )
        if not await takes_login(access, hub.port):
            raise not_accepted()
        is_new = None in (hub.bridge_id, hub.certificate)
        if is_new and self._has(hub):
            # Only now: a bridge that doesn't know the login may be another one,
            # and the login must never follow that one.
            hub.bridge_id = identity.bridge_id
            hub.certificate = identity.certificate
            self._ledfx.config_store.request_save()
            self._keep_devices_to(hub)
        return access

    def _keep_devices_to(self, hub: HubEntry) -> None:
        for device in self._devices_behind(hub):
            device.keep_to(hub)

    async def _look_for(self, hub: HubEntry, addresses: Sequence[str]) -> None:
        try:
            # Now, as the bridge can have moved since the last time.
            await self._check(hub)
            if self.trouble_of(hub.id) is None:
                return
            for there in addresses:
                is_there = await self._is_at(hub, there)
                if not self._has(hub):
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
                trouble.told,
            )
            return False
        return identity == BridgeIdentity(hub.bridge_id or "", hub.certificate or "")

    def paired(
        self,
        bridge: BridgeIdentity,
        login: HubLogin,
        address: str,
        port: int,
        *,
        name: str | None,
        hub: HubEntry | None,
    ) -> HubEntry:
        """Store the login that a bridge at address has just made, for every device
        behind it. It is for hub as it was before the wait, whichever bridge that had,
        or else for the one that LedFx has for the bridge, or a new one. Raises what
        ensure_still does. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        ensure_not_restarting(self._ledfx)
        if hub is None:
            hub = self._hub_for(bridge, address)
        else:
            self.ensure_still(hub)
        is_another = hub is not None and hub.bridge_id not in (None, bridge.bridge_id)
        others = [own.name for own in self._ledfx.config.hubs if own is not hub]
        if hub is None:
            hub = HubEntry(
                id=new_id(IdKind.HUB, taken={own.id for own in self.all()}),
                type="hue",
                name=first_free_name(name or bridge.name or HUB_NAMES["hue"], others),
                address=address,
                port=port,
            )
            self._ledfx.config.hubs.append(hub)
        elif name is not None:
            hub.name = first_free_name(name, others)
        hub = self._replace(
            hub,
            address=address,
            port=port,
            login=login,
            bridge_id=bridge.bridge_id,
            certificate=bridge.certificate,
        )
        self._answers[hub.id] = _Answer(hub, None)
        self._forget_application_ids(hub)
        for device in self._devices_behind(hub):
            if isinstance(device, HueDevice):
                device.bridge_paired(
                    address, bridge.certificate, login, is_another=is_another
                )
        self._changed()
        return hub

    def share_login_of(self, device: Device) -> None:
        """When its bridge has just made a new login for device, give it to every
        device behind the same hub. They may all have asked for one: the first that
        is ready decides. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        entry = self._ledfx.config_store.device_entry(device.id)
        if entry is None or not isinstance(device, HueDevice):
            return
        settings = device.config.as_dict()
        login = HubLogin.model_validate(
            {name: settings.get(name) for name in HubLogin.model_fields}
        )
        for hub in self._ledfx.config.hubs:
            if hub.id != entry.hub_id:
                continue
            if hub.login == login or not self._has(hub):
                return
            hub = self._replace(hub, login=login)
            self._forget_application_ids(hub)
            for other in self._devices_behind(hub):
                if other is not device:
                    other.update_config(login.model_dump(), runtime=True)
            self._changed()

    def _forget_application_ids(self, hub: HubEntry) -> None:
        """They belong to the login that the hub had. A running device forgets its
        own; this is for one that is not loaded."""
        for entry in self._ledfx.config.devices:
            if entry.hub_id == hub.id:
                entry.config.pop("hue_application_id", None)

    def _hub_for(self, bridge: BridgeIdentity, address: str) -> HubEntry | None:
        """LedFx can have two logins at one bridge: the hub at address goes first.
        One there that never reached its bridge counts as well."""
        here = [
            hub
            for hub in self._ledfx.config.hubs
            if hub.type == "hue"
            and hub.address == address
            and hub.bridge_id in (None, bridge.bridge_id)
        ]
        elsewhere = [
            hub
            for hub in self._ledfx.config.hubs
            if hub.bridge_id == bridge.bridge_id and hub.address != address
        ]
        return next(iter([*here, *elsewhere]), None)

    def _move(self, hub: HubEntry, address: str, certificate: str) -> HubEntry:
        """The hub is at address now, with every device behind it. Whoever was
        there just now can pass a bridge's answers on, and stop doing so later: so
        from now on every request asks for the certificate."""
        _LOGGER.info(
            "%s has moved from %s to %s",
            name_and_id(hub.name, hub.id),
            hub.address,
            address,
        )
        hub = self._replace(hub, address=address)
        self._answers[hub.id] = _Answer(hub, None)
        for device in self._devices_behind(hub):
            if isinstance(device, HueDevice):
                device.bridge_moved(address, certificate)
        self._changed()
        return hub

    def _has(self, hub: HubEntry) -> bool:
        """Whether hub is still one of LedFx's: a wait may lie in between. None is
        once an import has replaced the config."""
        return (
            not self._ledfx.stopping
            and not self._ledfx.config_store.replaced
            and any(own is hub for own in self._ledfx.config.hubs)
        )

    def _answer_of(self, hub_id: str) -> _Answer | None:
        """None when hub was not asked yet, or is another since."""
        answer = self._answers.get(hub_id)
        if answer is None or all(
            own is not answer.hub for own in self._ledfx.config.hubs
        ):
            return None
        return answer

    def _places(self, hub: HubEntry) -> set[str]:
        """What it is stored by, and what its devices looked that up as."""
        return {hub.address} | {
            str(address)
            for device in self._devices_behind(hub)
            for address in self._ledfx.devices.destinations_of(device)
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


def _refusal(hub: HubEntry, trouble: HubTrouble) -> NeedsPairing | NotReady:
    if trouble.code is TroubleCode.WRONG_LOGIN:
        return NeedsPairing(trouble.told)
    # The log says which hub it was.
    return NotReady(trouble.told, with_ids=f'"{hub.name}": {trouble.told}')


def ensure_not_restarting(ledfx: "LedFxCore") -> None:
    """Raise NotReady when what runs has no say any more: LedFx stops, or an import
    or a reset has replaced the config. For a change after a wait."""
    if ledfx.stopping or ledfx.config_store.replaced:
        raise NotReady(
            Message(
                "ledfx_is_restarting", "LedFx is restarting. Try again when it's back."
            )
        )


def _another_bridge() -> HubTrouble:
    return HubTrouble(
        ANOTHER_BRIDGE,
        TroubleCode.WRONG_LOGIN,  # LedFx has none for this one
    )


async def _connect(address: str, port: int) -> None:
    try:
        async with asyncio.timeout(_CONNECT_S):
            _reader, writer = await asyncio.open_connection(address, port)
    except (TimeoutError, OSError) as error:
        raise HubTrouble(NO_ANSWER(address=address), TroubleCode.NO_ANSWER) from error
    writer.close()


def _is_address(host: str) -> bool:
    try:
        IPv4Address(host)
    except ValueError:  # a name: whoever runs the network says where it is
        return False
    return True
