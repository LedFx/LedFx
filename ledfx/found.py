"""What LedFx found on the network, and doesn't use yet. It listens and searches by
itself while it runs, and adds nothing: people do."""

import asyncio
import hashlib
import logging
from collections import defaultdict
from collections.abc import Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass, replace
from functools import partial
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Literal

from zeroconf import BadTypeInNameException
from zeroconf.asyncio import AsyncServiceInfo

from ledfx.configuration.models import IgnoredFind
from ledfx.errors import LedFxError, NotFound, Unavailable, ensure_writable
from ledfx.events import DeviceCreatedEvent, Event, Resource, ResourceChangedEvent
from ledfx.finding import (
    Announcement,
    Finder,
    FoundKind,
    NextStep,
    Seen,
    can_be_a_device,
    devices_for,
    is_at,
    learn_hardware_id,
    moved_devices,
)
from ledfx.log_records import Named
from ledfx.loop_thread import assert_loop_thread, log_failure_of
from ledfx.mdns import Hearer, card_of_each_address
from ledfx.messages import Message, Sentence, Told
from ledfx.names import reported_name
from ledfx.udp_search import AnswersGoElsewhere
from ledfx.utils import runs_in_container

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.devices import Device

_LOGGER = logging.getLogger(__name__)

SEARCH_EVERY_S = 600.0
# How long a search waits at most for LedFx's own devices of the type to connect, or
# to fail (Finder.lets_devices_connect_first). Nearly all do much sooner.
CONNECTING_TAKES_AT_MOST_S = 10.0
# When the network can't be searched, the next try. It may come up later.
TRY_AGAIN_AFTER_S = 60.0
# How often it looks whether this computer came onto another network. That asks the
# operating system only.
LOOK_AT_NETWORKS_EVERY_S = 60.0
# How long each question by mDNS listens for answers.
MDNS_SEARCH_S = 3.0
# How often a light's old address is asked before LedFx takes the new one.
QUESTIONS_TO_OLD_ADDRESS = 3
# Between them: the light may be starting, or out of reach for a moment.
PAUSE_BETWEEN_QUESTIONS_S = 5.0
# After so many searches in a row that it didn't answer, it leaves the list.
SEARCHES_UNTIL_GONE = 3
# Anybody on the network can announce things, as many and as long as they like.
MOST_FOUND = 200
MOST_ANNOUNCED = 2 * MOST_FOUND
MOST_ID_LENGTH = 128

# What the list can say about itself. The reason stands beside it.
ListState = Literal["starting", "listening", "off", "offline", "failed"]

OFFLINE = Message("ledfx_is_offline", "LedFx was started with --offline.")
NO_NETWORK = Message(
    "network_missing",
    "This computer isn't connected to a network. LedFx will search once it is.",
)
IN_A_CONTAINER = Message(
    "network_hidden_by_container",
    "LedFx is running in a container and hasn't heard from any devices yet. Unless the "
    "container uses its host's network, LedFx can't hear the devices on your network.",
)
# The types by name, such as "Govee, LIFX".
PORT_IN_USE = Sentence(
    "devices_not_found_port_in_use",
    "LedFx can't look for these devices because another program is using the port they "
    "reply to: {types}.",
)
NOT_SEARCHED = Sentence(
    "devices_not_searched",
    "LedFx can't look for these devices right now: {types}. See the log for details.",
)


@dataclass(frozen=True)
class FoundDevice:
    """One entry of the list."""

    # Its type and what identifies it: also the same at another address.
    key: str
    kind: FoundKind
    type: str
    name: str
    # Its IP address. Null for a Launchpad, and for one that is ignored and that
    # LedFx doesn't hear now.
    address: str | None
    next_step: NextStep
    # For a device the config to create it with, for a hub its address and port.
    # Null when LedFx doesn't hear it now, and when it has a device for it.
    add: Mapping[str, str | int] | None
    # The device LedFx has for it, which is offline: the light is at another address
    # now. Null for all that LedFx doesn't have.
    device_id: str | None
    # How many devices a hub has. Null when it doesn't say, and for a device.
    device_count: int | None
    ignored: bool


@dataclass(frozen=True)
class FoundState:
    state: ListState
    # Why it is so, in plain words. Null when all is well.
    reason: Told | None
    # Whether LedFx searches at this moment, besides listening.
    searching: bool


@dataclass
class _Entry:
    type: str
    seen: Seen
    # Searches in a row that it didn't answer.
    missed: int = 0


@dataclass(frozen=True)
class _Announced:
    said: object
    # Its entry, and what was read.
    key: str
    seen: Seen


class FoundList:
    """Loop only."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        self._entries: dict[str, _Entry] = {}
        # What each announced service said last, by its name.
        self._announced: dict[str, _Announced] = {}
        self._reading: set[asyncio.Task[None]] = set()
        # What said goodbye since the last search for its type began: a look-up of it
        # can still be running.
        self._gone: set[str] = set()
        # Who answered the search that runs for a type, by key, and at which addresses.
        self._answered: defaultdict[str, dict[str, set[str]]] = defaultdict(dict)
        # One search for a type at a time: they share what answered.
        self._search_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        # The looks that run for lights that got another address, by key.
        self._following: dict[str, asyncio.Task[None]] = {}
        # Those it has looked for since the last search of all.
        self._looked_for: set[str] = set()
        # The lights that then answered only at another address than LedFx has.
        self._moved: set[str] = set()
        self._has_heard = False
        self._listening: asyncio.Task[None] | None = None
        self._state: ListState = "starting"
        self._reason: Told | None = None
        self._searching = False
        # What the last notice was about: another is sent only when it changed.
        self._told_of: object = None
        # Those it hears by, by type.
        self._hearers: dict[str, Hearer] = {}
        # This computer's addresses and their network cards, at the last look.
        self._networks: frozenset[tuple[str, int | None]] = frozenset()
        # Why the last search for a type failed, by its name.
        self._failed: dict[str, Unavailable] = {}
        # The reasons that the log has: a search repeats, and so do they.
        self._logged: set[str] = set()
        ledfx.events.add_listener(self._on_device_created, Event.DEVICE_CREATED)
        for event_type in (
            Event.DEVICES_UPDATED,
            Event.DEVICE_GEOMETRY_CHANGED,
            Event.VIRTUAL_REMOVED,  # a device goes with its own virtual
        ):
            ledfx.events.add_listener(self._on_devices_changed, event_type)
        ledfx.events.add_listener(self._on_settings_changed, Event.BASE_CONFIG_UPDATE)
        ledfx.events.add_listener(self._on_shutdown, Event.LEDFX_SHUTDOWN)

    # ---- the list ----------------------------------------------------------

    def state(self) -> FoundState:
        if self._ledfx.offline_mode:
            return FoundState("offline", OFFLINE, False)
        if not self._ledfx.config.find_devices:
            return FoundState("off", None, False)
        return FoundState(self._state, self._why_it_may_miss(), self._searching)

    def _why_it_may_miss(self) -> Told | None:
        """What keeps it from finding anything, or some of it, for people."""
        if self._state != "listening":
            return self._reason
        if not self._networks:
            return NO_NETWORK
        if not self._has_heard and runs_in_container():
            return IN_A_CONTAINER
        if self._failed:
            all_for_the_port = all(
                isinstance(error, AnswersGoElsewhere) for error in self._failed.values()
            )
            sentence = PORT_IN_USE if all_for_the_port else NOT_SEARCHED
            return sentence(types=", ".join(sorted(self._failed)))
        return None

    def items(self) -> list[FoundDevice]:
        """What LedFx doesn't have, by name, what it has at an old address, and all
        that is ignored."""
        ignored = self._ledfx.config.ignored_found
        finders = self._finders()
        items: list[FoundDevice] = []
        names: list[str] = []
        for key, entry in self._entries.items():
            finder = finders[entry.type]
            moved = self._moved_device(key, entry)
            if moved is None and finder.is_in_use(self._ledfx, entry.seen):
                continue
            to_add = None if moved is not None else dict(entry.seen.to_add)
            if to_add is not None and "name" in to_add:
                name = self._ledfx.devices.first_free_name(
                    entry.seen.name, also_taken=names
                )
                names.append(name)
                to_add["name"] = name
            items.append(
                FoundDevice(
                    key=key,
                    kind=finder.kind,
                    type=entry.type,
                    name=entry.seen.name,
                    address=entry.seen.address,
                    next_step=finder.next_step if moved is None else "change_address",
                    add=to_add,
                    device_id=None if moved is None else moved.id,
                    device_count=entry.seen.device_count,
                    ignored=key in ignored,
                )
            )
        items += [
            FoundDevice(
                key=key,
                kind=finders[one.type].kind,
                type=one.type,
                name=one.name,
                address=None,
                next_step=finders[one.type].next_step,
                add=None,
                device_id=None,
                device_count=None,
                ignored=True,
            )
            for key, one in ignored.items()
            if key not in self._entries and one.type in finders
        ]
        return sorted(items, key=lambda item: (item.name.casefold(), item.key))

    def _moved_device(self, key: str, entry: _Entry) -> "Device | None":
        """The device whose light got another address, or the first of them. LedFx
        knows that of a device that is offline, and of one that it has looked for."""
        for device in moved_devices(self._ledfx, entry.type, entry.seen):
            if not device.online or key in self._moved:
                return device
        return None

    def get_or_raise(self, key: str) -> FoundDevice:
        for item in self.items():
            if item.key == key:
                return item
        raise NotFound("Found device", key)

    def ignore(self, key: str, ignored: bool) -> FoundDevice:
        """Leave it out of what people are offered, also after a restart, or
        bring it back. Raises NotFound, and SafeMode in safe mode."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        item = self.get_or_raise(key)
        stored = self._ledfx.config.ignored_found
        if ignored:
            stored[key] = IgnoredFind(type=item.type, name=item.name)
        else:
            stored.pop(key, None)
        self._ledfx.config_store.request_save()
        self._tell()
        return replace(item, ignored=ignored)

    # ---- what the searches find --------------------------------------------

    def note(self, type_id: str, seen: Seen) -> str | None:
        """Something of this type answered, or announced itself. Returns its
        key, or None for one that isn't kept."""
        assert_loop_thread(self._ledfx.loop)
        if not self._can_be_there(type_id, seen.address):
            _LOGGER.debug("Leaving out %s %r at %s", type_id, seen.id, seen.address)
            return None
        key = _key_of(type_id, seen.id)
        known = self._entries.get(key)
        if known is None and len(self._entries) >= MOST_FOUND:
            return None
        name = reported_name(seen.name, otherwise=seen.id or type_id)
        if known is not None and known.seen.said_its_name and not seen.said_its_name:
            seen = replace(seen, name=known.seen.name, said_its_name=True)
        else:
            seen = replace(seen, name=name)
        self._has_answered(type_id, key, seen)
        self._entries[key] = _Entry(type_id, seen)
        self._tell()
        self._follow_lights()
        return key

    def _has_answered(self, type_id: str, key: str, seen: Seen) -> None:
        addresses = self._answered[type_id].setdefault(key, set())
        addresses.update(seen.addresses)
        if seen.address is not None:
            addresses.add(seen.address)

    def _can_be_there(self, type_id: str, address: str | None) -> bool:
        if address is None or self._finders()[type_id].is_on_this_computer:
            return True
        return can_be_a_device(address)

    def lists(self, type_id: str, seen_id: str) -> bool:
        """Whether a search found the one with this id (Seen.id), lately."""
        return _key_of(type_id, seen_id) in self._entries

    def forget(self, type_id: str, seen_id: str) -> None:
        """Leave out what was noted under an id that turned out to be another's
        too."""
        assert_loop_thread(self._ledfx.loop)
        key = _key_of(type_id, seen_id)
        if key in self._entries:
            self._forget(key)

    def _forget(self, key: str) -> None:
        """It leaves the list, and comes back as soon as it announces itself."""
        entry = self._entries.pop(key)
        self._moved.discard(key)
        hearer = self._hearers.get(entry.type)
        for name in self._names_of(key):
            del self._announced[name]
            if hearer is not None:
                hearer.forget(name)

    def _names_of(self, key: str) -> list[str]:
        """The services it announced: more than one after it got a new name."""
        return [name for name, one in self._announced.items() if one.key == key]

    def hubs_changed(self) -> None:
        """One that LedFx has leaves the list, and one that it lost comes back."""
        assert_loop_thread(self._ledfx.loop)
        self._tell()

    # ---- listening and searching -------------------------------------------

    def start(self) -> None:
        """Listen and search until stop, if the settings say so."""
        assert_loop_thread(self._ledfx.loop)
        if self._ledfx.offline_mode or not self._ledfx.config.find_devices:
            return
        if self._listening is None:
            self._state, self._reason = "starting", None
            self._listening = asyncio.create_task(self._run())
            log_failure_of(self._listening)

    def stop(self) -> None:
        if self._listening is not None:
            self._listening.cancel()
            self._listening = None
        for task in (*self._following.values(), *self._reading):
            task.cancel()
        self._searching = False

    async def _run(self) -> None:
        while True:
            try:
                await self._listen_and_search()
            except Unavailable as error:
                self._log_once(f"Can't look for devices: {error.reason}")
                self._state, self._reason = "failed", error.told
                self._tell()
                await self._search(on_this_computer=True)
            await asyncio.sleep(TRY_AGAIN_AFTER_S)

    async def _listen_and_search(self) -> None:
        """Until cancelled. Raises Unavailable when it can't listen."""
        mdns = self._ledfx.mdns
        async with mdns.listening():
            self._came_onto_a_network()  # before the state says that there is none
            self._state, self._reason = "listening", None
            self._logged.clear()
            async with AsyncExitStack() as hearers:
                for type_id, announcement in self._announcements().items():
                    self._hearers[type_id] = await hearers.enter_async_context(
                        mdns.hearing(
                            announcement.service_type,
                            on_heard=partial(self._on_heard, type_id, announcement),
                            on_gone=self._on_gone,
                        )
                    )
                while True:
                    await self._search()
                    await self._wait_for_the_next_search()

    async def _wait_for_the_next_search(self) -> None:
        """Shorter when this computer comes onto another network: LedFx may have
        started before the Wi-Fi was there."""
        loop = asyncio.get_running_loop()
        next_search = loop.time() + SEARCH_EVERY_S
        while (left := next_search - loop.time()) > 0:
            await asyncio.sleep(min(left, LOOK_AT_NETWORKS_EVERY_S))
            if self._came_onto_a_network():
                return

    def _came_onto_a_network(self) -> bool:
        """Whether this computer has an address that it didn't have at the last
        look, or has it on another network card."""
        before = self._networks
        try:
            cards = card_of_each_address()
        except OSError as error:
            self._log_once(f"Can't list this computer's networks: {error}")
            return False
        self._networks = frozenset(
            (address, card)
            for address, card in cards.items()
            if not address.startswith("127.")
        )
        is_new = bool(self._networks - before)
        if is_new:
            self._failed.clear()  # that was without it
        self._tell()
        return is_new

    async def _search(self, *, on_this_computer: bool = False) -> None:
        """Ask for all types at the same time, with a small packet or two for each.
        What didn't answer for a while leaves the list. With on_this_computer, only
        for the types that need no network: OpenRGB, and what is attached."""
        self._searching = True
        self._looked_for.clear()
        self._tell()
        try:
            async with asyncio.TaskGroup() as searches:
                for type_id, finder in self._finders().items():
                    if not (on_this_computer and finder.needs_the_network):
                        searches.create_task(self._search_for_type(type_id, finder))
        finally:
            self._searching = False
            self._tell()
        self._leave_anothers_lights()
        self._follow_lights()

    async def _search_for_type(self, type_id: str, finder: Finder) -> None:
        """Its part of a search of all. A fault with one type is none with the
        others."""
        name = self._ledfx.devices.classes()[type_id].NAME
        try:
            if finder.lets_devices_connect_first:
                await self._let_devices_connect(type_id)
            answered = await self._who_answers(type_id, finder)
        except Unavailable as error:
            self._failed[name] = error
            self._log_once(f"Can't look for {name} devices: {error.reason}")
        except Exception:
            _LOGGER.exception("The search for %s devices failed", type_id)
        else:
            self._failed.pop(name, None)
            self._count_missed(type_id, answered)

    async def _let_devices_connect(self, type_id: str) -> None:
        """Until none of LedFx's devices of this type is connecting: each has, or it
        failed and waits to try again."""
        await asyncio.gather(
            *(
                device.wait_until_output_settles(CONNECTING_TAKES_AT_MOST_S)
                for device in self._ledfx.devices.values()
                if device.type == type_id
            )
        )

    async def _who_answers(self, type_id: str, finder: Finder) -> dict[str, set[str]]:
        """The addresses of each that answers a search for this type, by key."""
        async with self._search_locks[type_id]:
            answered: dict[str, set[str]] = {}
            self._answered[type_id] = answered
            await self._search_for(type_id, finder)
            return answered

    async def _search_for(self, type_id: str, finder: Finder) -> None:
        announcement = finder.announcement
        if announcement is not None:
            self._gone = {
                name
                for name in self._gone
                if not name.endswith(announcement.service_type)
            }
            await self._ledfx.mdns.search(
                announcement.service_type,
                MDNS_SEARCH_S,
                partial(self._read, type_id, announcement),
            )
        if finder.search is not None:
            await finder.search(self._ledfx)

    def _count_missed(self, type_id: str, answered: Mapping[str, set[str]]) -> None:
        for key, entry in tuple(self._entries.items()):
            if entry.type != type_id:
                continue
            entry.missed = 0 if key in answered else entry.missed + 1
            if entry.missed >= SEARCHES_UNTIL_GONE:
                self._forget(key)

    def _on_heard(self, type_id: str, announcement: Announcement, name: str) -> None:
        """A service announced itself, or answered."""
        self._gone.discard(name)
        if name in self._announced:
            return  # a search reads what it says now
        if len(self._reading) >= MOST_FOUND:
            hearer = self._hearers.get(type_id)
            if hearer is not None:
                hearer.forget(name)  # so its next announcement counts
            return
        reading = asyncio.create_task(self._ask_and_read(type_id, announcement, name))
        self._reading.add(reading)
        reading.add_done_callback(self._reading.discard)
        log_failure_of(reading)

    async def _ask_and_read(
        self, type_id: str, announcement: Announcement, name: str
    ) -> None:
        try:
            info = await self._ledfx.mdns.host_of(announcement.service_type, name)
        except (Unavailable, BadTypeInNameException) as error:
            _LOGGER.debug("Leaving out %r: %s", Named(name), error)
            return
        if info is not None:
            await self._read(type_id, announcement, info)

    async def _read(
        self, type_id: str, announcement: Announcement, info: AsyncServiceInfo
    ) -> None:
        self._has_heard = True
        if info.name in self._gone:
            return
        if announcement.heard is not None:
            announcement.heard(self._ledfx, info)
        said = (
            info.server,
            info.parsed_addresses(),
            info.port,
            info.decoded_properties,
        )
        before = self._announced.get(info.name)
        if before is not None and before.said == said and before.key in self._entries:
            self._has_answered(type_id, before.key, before.seen)
            return
        seen = await announcement.read(info)
        key = None if seen is None else self.note(type_id, seen)
        if seen is not None and key is not None:
            if len(self._announced) >= MOST_ANNOUNCED:
                # One light can have two names, not hundreds: the oldest goes.
                del self._announced[next(iter(self._announced))]
            self._announced[info.name] = _Announced(said, key, seen)

    def _on_gone(self, name: str) -> None:
        """A service said that it goes."""
        if len(self._gone) < MOST_ANNOUNCED:
            self._gone.add(name)
        gone = self._announced.pop(name, None)
        # One that got a new name says goodbye to the old one.
        if (
            gone is not None
            and gone.key in self._entries
            and not self._names_of(gone.key)
        ):
            self._forget(gone.key)
            self._tell()

    # ---- lights that got another address -----------------------------------

    def _follow_lights(self) -> None:
        """Look again for each light that turned up at another address than LedFx
        has for it, and give its device the new one."""
        if self._listening is None:
            return
        for key, entry in self._entries.items():
            if key in self._looked_for or key in self._following:
                continue
            devices = moved_devices(self._ledfx, entry.type, entry.seen)
            if not devices:
                continue
            self._looked_for.add(key)
            # One for each light, so that none waits for another's pauses.
            look = asyncio.create_task(self._look_again_and_follow(key, entry, devices))
            self._following[key] = look
            look.add_done_callback(partial(self._has_looked, key))
            log_failure_of(look)

    def _has_looked(self, key: str, look: asyncio.Task[None]) -> None:
        del self._following[key]
        # A search that ended meanwhile left this light out.
        self._follow_lights()

    async def _look_again_and_follow(
        self, key: str, entry: _Entry, devices: "list[Device]"
    ) -> None:
        """Whether LedFx shows the device as online doesn't count: it only sends to
        some lights, and doesn't notice that they are gone."""
        before = _stored_address(devices[0])  # and that of the others
        address = await self._new_address(key, entry, devices[0])
        seen = replace(entry.seen, address=address, addresses=())
        # Somebody may have changed or deleted a device meanwhile.
        if (
            address
            and _stored_address(devices[0]) == before
            and moved_devices(self._ledfx, entry.type, seen) == devices
        ):
            self._moved.add(key)
            if self._may_follow(entry.type, devices[0]) and self._move_all(
                devices, address
            ):
                self._moved.discard(key)
        else:
            self._moved.discard(key)
        self._tell()

    async def _new_address(
        self, key: str, entry: _Entry, device: "Device"
    ) -> str | None:
        """Where the light is now. None if it still answers at the address that LedFx
        has, or doesn't answer, or if two answer as this light. An announcement can
        be old, or a lie, and an answer can get lost: so ask all again, and then the
        old address by itself."""
        who_is_at = self._finders()[entry.type].who_is_at
        addresses: set[str] = set()
        try:
            for _ in range(2 if who_is_at is None else 1):
                answered = await self._who_answers(
                    entry.type, self._finders()[entry.type]
                )
                addresses |= answered.get(key, set())
        except Unavailable as error:
            _LOGGER.debug("Can't look for %s again: %s", key, error)
            return None
        old = _address_in_use(device)
        if old in addresses:
            return None
        if len(addresses) > 1:
            self._log_once(
                f"{entry.seen.name} answers at more than one address "
                f"({', '.join(sorted(addresses))}), so LedFx follows none"
            )
        if len(addresses) != 1:
            return None
        listed = self._entries.get(key)
        if who_is_at is not None:
            for question in range(QUESTIONS_TO_OLD_ADDRESS):
                if question:
                    await asyncio.sleep(PAUSE_BETWEEN_QUESTIONS_S)
                answers = await who_is_at(self._ledfx, old)
                if answers == entry.seen.id:
                    return None
                if answers is not None:  # another light has that address now
                    break
        address = addresses.pop()
        now = self._entries.get(key)
        # Only what it announced since the search counts: else a light with an old
        # announcement beside the new one would be looked for without end.
        if (
            now is not None
            and now is not listed
            and address not in (now.seen.address, *now.seen.addresses)
        ):
            self._looked_for.discard(key)  # look again, for the newer address
            return None
        return address

    def _may_follow(self, type_id: str, device: "Device") -> bool:
        """Not a device that somebody gave a name in place of the address: only the
        look-up of that may have failed."""
        return (
            self._finders()[type_id].is_followed
            and _is_ip_address(_stored_address(device))
            and not self._ledfx.config_store.read_only
        )

    def ids_beside(self, device_id: str) -> frozenset[str]:
        """See KnownLights."""
        assert_loop_thread(self._ledfx.loop)
        own = self._ledfx.config_store.device_entry(device_id)
        if own is None or own.hub_id is None:
            return frozenset()
        return frozenset(
            entry.hardware_id
            for entry in self._ledfx.config.devices
            if entry.hub_id == own.hub_id
            and entry.id != device_id
            and entry.hardware_id is not None
        )

    async def is_another_light(
        self, type_id: str, device_id: str, hardware_id: str, answers: str
    ) -> bool:
        """See KnownLights. It is another one when LedFx has a device for that, or
        when the device's own light is at another address."""
        assert_loop_thread(self._ledfx.loop)
        if any(
            device.id != device_id
            for device in devices_for(self._ledfx, type_id, answers)
        ):
            return True
        device = self._ledfx.devices.get(device_id)
        key = _key_of(type_id, hardware_id)
        if device is None:
            return False
        entry = self._entries.get(key)
        if entry is not None and not is_at(device, entry.seen):
            return True
        if self._ledfx.offline_mode or not self._ledfx.config.find_devices:
            return False
        try:
            answered = await self._who_answers(type_id, self._finders()[type_id])
        except Unavailable:
            return False
        entry = self._entries.get(key)
        return key in answered and entry is not None and not is_at(device, entry.seen)

    def is_anothers(
        self, type_id: str, device_id: str, hardware_id: str | None, address: str
    ) -> bool:
        """See KnownLights. False when two answered there equally lately."""
        assert_loop_thread(self._ledfx.loop)
        finder = self._finders().get(type_id)
        if finder is None or not finder.only_a_search_tells:
            return False
        there = [
            entry
            for entry in self._entries.values()
            if entry.type == type_id and entry.seen.address == address
        ]
        latest = min((entry.missed for entry in there), default=0)
        match [entry.seen.id for entry in there if entry.missed == latest]:
            case [light] if light != hardware_id:
                return any(
                    device.id != device_id
                    for device in devices_for(self._ledfx, type_id, light)
                )
        return False

    def has_left(
        self, type_id: str, device_id: str, hardware_id: str | None, address: str
    ) -> bool:
        """See KnownLights."""
        if self.is_anothers(type_id, device_id, hardware_id, address):
            return True
        if any(
            device.id != device_id
            and device.is_active()
            and not self._is_kept_off(device, address)
            for device in self._ledfx.devices.devices_at(address, IPv4Address(address))
        ):
            return True
        if hardware_id is None:
            return False
        own = self._entries.get(_key_of(type_id, hardware_id))
        return own is not None and own.seen.address != address

    def _is_kept_off(self, device: "Device", address: str) -> bool:
        """Whether a device has this address, but the light of another one is there:
        then it doesn't send to it."""
        return device.hardware_id is not None and self.is_anothers(
            device.type, device.id, device.hardware_id, address
        )

    def _leave_anothers_lights(self) -> None:
        """Have no device send to the light of another one."""
        for device in tuple(self._ledfx.devices.values()):
            device.leave_anothers_light()

    def _learn_id_of(self, device: "Device") -> None:
        """Of one that was just added. Not of one that got another address: that can
        be newer than the list, and then the list has another light there."""
        for entry in self._entries.values():
            address = entry.seen.address
            if (
                entry.type == device.type
                and entry.missed == 0
                and address is not None
                and self._finders()[entry.type].only_a_search_tells
                and self._ledfx.devices.registered_device_at(
                    address, IPv4Address(address)
                )
                is device
            ):
                learn_hardware_id(self._ledfx, entry.type, entry.seen)

    def _move_all(self, devices: "list[Device]", address: str) -> bool:
        """Whether LedFx uses the new address for each of them now."""
        have_moved = [self._move(device, address) for device in devices]
        return all(have_moved)

    def _move(self, device: "Device", address: str) -> bool:
        """Whether LedFx uses the new address now."""
        before = _stored_address(device)
        try:
            self._ledfx.devices.follow_to(device, address)
        except (LedFxError, ValueError) as error:
            _LOGGER.warning("Can't use %s at %s: %s", device.log_name, address, error)
            return False
        _LOGGER.info(
            "%s moved from %s to %s. LedFx uses the new address",
            device.log_name,
            before,
            address,
        )
        return True

    # ---- who else has a say ------------------------------------------------

    def _finders(self) -> dict[str, Finder]:
        return finders_of(self._ledfx.devices.classes())

    def _announcements(self) -> dict[str, Announcement]:
        return {
            type_id: finder.announcement
            for type_id, finder in self._finders().items()
            if finder.announcement is not None
        }

    def _on_device_created(self, event: DeviceCreatedEvent) -> None:
        for device in tuple(self._ledfx.devices.values()):
            if device.name == event.device_name:
                self._learn_id_of(device)
        self._on_devices_changed(event)

    def _on_devices_changed(self, event: Event) -> None:
        self._tell()
        self._follow_lights()

    def _on_settings_changed(self, event: Event) -> None:
        if self._ledfx.config.find_devices:
            self.start()
        elif self._listening is not None:
            self.stop()
            self._entries.clear()
            self._announced.clear()
            self._moved.clear()
            self._failed.clear()
        self._tell()

    def _on_shutdown(self, event: Event) -> None:
        self.stop()

    def _tell(self) -> None:
        """Tell who follows the list, if it changed."""
        shown = (self.state(), self.items())
        if shown != self._told_of:
            self._told_of = shown
            self._ledfx.events.fire_event(
                ResourceChangedEvent(Resource.FOUND_DEVICE, None)
            )

    def _log_once(self, message: str) -> None:
        if message not in self._logged:
            self._logged.add(message)
            _LOGGER.warning("%s", message)


def _key_of(type_id: str, id: str) -> str:
    """Of a limited length, and still another one for each id."""
    key = f"{type_id}_{id}" if id else type_id
    if len(key) <= MOST_ID_LENGTH:
        return key
    digest = hashlib.sha256(id.encode()).hexdigest()[:16]
    return f"{key[: MOST_ID_LENGTH - 17]}_{digest}"


def _stored_address(device: "Device") -> str:
    """Its IP address or host name, as somebody gave it."""
    return str(getattr(device.config, "ip_address", ""))


def _address_in_use(device: "Device") -> str:
    """Where LedFx sends to: what its host name resolved to, if it has one."""
    destination = getattr(device, "destination", None)
    return _stored_address(device) if destination is None else str(destination)


def _is_ip_address(host: str) -> bool:
    try:
        IPv4Address(host)
    except ValueError:
        return False
    return True


def finders_of(classes: Mapping[str, type["Device"]]) -> dict[str, Finder]:
    """How LedFx finds devices, by type. Not for a type that it can't find."""
    return {
        type_id: device_class.FINDER
        for type_id, device_class in classes.items()
        if device_class.FINDER is not None
    }


def announced_by_devices(classes: Mapping[str, type["Device"]]) -> list[str]:
    """The mDNS service types that devices announce."""
    return [
        finder.announcement.service_type
        for finder in finders_of(classes).values()
        if finder.announcement is not None
    ]
