"""What LedFx found on the network, and doesn't use yet. It listens and searches by
itself while it runs, and adds nothing: people do."""

import asyncio
import hashlib
import logging
from collections.abc import Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Literal

from zeroconf import BadTypeInNameException
from zeroconf.asyncio import AsyncServiceInfo

from ledfx.configuration.models import IgnoredFind
from ledfx.errors import NotFound, Unavailable, ensure_writable
from ledfx.events import Event, Resource, ResourceChangedEvent
from ledfx.finding import (
    Announcement,
    Finder,
    FoundKind,
    NextStep,
    Seen,
    can_be_a_device,
    moved_device,
)
from ledfx.loop_thread import assert_loop_thread, log_failure_of
from ledfx.mdns import Hearer, card_of_each_address
from ledfx.names import reported_name
from ledfx.utils import runs_in_container

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.devices import Device

_LOGGER = logging.getLogger(__name__)

# The first search waits until LedFx has connected to its devices: a search for
# some of them uses the port that those answer to.
FIRST_SEARCH_AFTER_S = 10.0
SEARCH_EVERY_S = 600.0
# When the network can't be searched, the next try. It may come up later.
TRY_AGAIN_AFTER_S = 60.0
# How often it looks whether this computer came onto another network. That asks the
# operating system only.
LOOK_AT_NETWORKS_EVERY_S = 60.0
# How long each question by mDNS listens for answers.
MDNS_SEARCH_S = 3.0
# After so many searches in a row that it didn't answer, it leaves the list.
SEARCHES_UNTIL_GONE = 3
# Anybody on the network can announce things, as many and as long as they like.
MOST_FOUND = 200
MOST_ANNOUNCED = 2 * MOST_FOUND
MOST_ID_LENGTH = 128

# What the list can say about itself. The reason stands beside it.
ListState = Literal["starting", "listening", "off", "offline", "failed"]

NO_NETWORK = "This computer is on no network now. LedFx searches once it is"
IN_A_CONTAINER = (
    "LedFx runs in a container, and has heard nothing yet. Unless the container "
    "uses its host's network, LedFx can't hear the devices on yours"
)


@dataclass(frozen=True)
class Found:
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
    reason: str | None
    # Whether LedFx searches at this moment, besides listening.
    searching: bool


@dataclass
class _Entry:
    type: str
    seen: Seen
    # Searches in a row that it didn't answer.
    missed: int = 0


class FoundList:
    """Loop only."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        self._entries: dict[str, _Entry] = {}
        # What each announced service said last, and its entry.
        self._announced: dict[str, tuple[object, str]] = {}
        self._reading: set[asyncio.Task[None]] = set()
        # What said goodbye since the last search began: a look-up of it can still
        # be running.
        self._gone: set[str] = set()
        # The keys that answered the search that runs.
        self._answered: set[str] = set()
        self._has_heard = False
        self._listening: asyncio.Task[None] | None = None
        self._state: ListState = "starting"
        self._reason: str | None = None
        self._searching = False
        # What the last notice was about: another is sent only when it changed.
        self._told_of: object = None
        # Those it hears by, by type.
        self._hearers: dict[str, Hearer] = {}
        # This computer's addresses and their network cards, at the last look.
        self._networks: frozenset[tuple[str, int | None]] = frozenset()
        # Why the last search for a type failed, by its name.
        self._failed: dict[str, str] = {}
        # The reasons that the log has: a search repeats, and so do they.
        self._logged: set[str] = set()
        for event_type in (
            Event.DEVICE_CREATED,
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
            return FoundState("offline", "LedFx was started with --offline", False)
        if not self._ledfx.config.find_devices:
            return FoundState("off", None, False)
        return FoundState(self._state, self._why_it_may_miss(), self._searching)

    def _why_it_may_miss(self) -> str | None:
        """What keeps it from finding anything, or some of it, for people."""
        if self._state != "listening":
            return self._reason
        if not self._networks:
            return NO_NETWORK
        if not self._has_heard and runs_in_container():
            return IN_A_CONTAINER
        if self._failed:
            return "; ".join(
                f"LedFx can't look for {name} devices: {reason}"
                for name, reason in self._failed.items()
            )
        return None

    def items(self) -> list[Found]:
        """What LedFx doesn't have, by name, what it has at an old address, and all
        that is ignored."""
        ignored = self._ledfx.config.ignored_found
        finders = self._finders()
        items: list[Found] = []
        names: list[str] = []
        for key, entry in self._entries.items():
            finder = finders[entry.type]
            moved = moved_device(self._ledfx, entry.type, entry.seen)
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
                Found(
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
            Found(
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

    def get_or_raise(self, key: str) -> Found:
        for item in self.items():
            if item.key == key:
                return item
        raise NotFound("Found device", key)

    def ignore(self, key: str, ignored: bool) -> Found:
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
        self._answered.add(key)
        self._entries[key] = _Entry(type_id, seen)
        self._tell()
        return key

    def _can_be_there(self, type_id: str, address: str | None) -> bool:
        if address is None or self._finders()[type_id].is_on_this_computer:
            return True
        return can_be_a_device(address)

    def _forget(self, key: str) -> None:
        """It leaves the list, and comes back as soon as it announces itself."""
        entry = self._entries.pop(key)
        hearer = self._hearers.get(entry.type)
        for name in self._names_of(key):
            del self._announced[name]
            if hearer is not None:
                hearer.forget(name)

    def _names_of(self, key: str) -> list[str]:
        """The services it announced: more than one after it got a new name."""
        return [name for name, (_, its) in self._announced.items() if its == key]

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
        for task in self._reading:
            task.cancel()
        self._searching = False

    async def _run(self) -> None:
        await asyncio.sleep(FIRST_SEARCH_AFTER_S)
        while True:
            try:
                await self._listen_and_search()
            except Unavailable as error:
                self._log_once(f"Can't look for devices: {error.reason}")
                self._state, self._reason = "failed", error.reason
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
        """Ask for each type in turn: that keeps each burst of packets small, as
        the lights may be on the same Wi-Fi. What didn't answer for a while
        leaves the list. With on_this_computer, only for the types that need no
        network: OpenRGB, and what is attached."""
        self._searching = True
        self._tell()
        try:
            for type_id, finder in self._finders().items():
                if on_this_computer and finder.needs_the_network:
                    continue
                name = self._ledfx.devices.classes()[type_id].NAME
                self._answered.clear()
                try:
                    await self._search_for(type_id, finder)
                    self._failed.pop(name, None)
                except Unavailable as error:
                    self._failed[name] = error.reason or str(error)
                    self._log_once(f"Can't look for {name} devices: {error.reason}")
                except Exception:
                    # A fault with one type is none with the others.
                    _LOGGER.exception("The search for %s devices failed", type_id)
                else:
                    self._count_missed(type_id)
        finally:
            self._searching = False
            self._tell()

    async def _search_for(self, type_id: str, finder: Finder) -> None:
        announcement = finder.announcement
        if announcement is not None:
            self._gone.clear()
            await self._ledfx.mdns.search(
                announcement.service_type,
                MDNS_SEARCH_S,
                partial(self._read, type_id, announcement),
            )
        if finder.search is not None:
            await finder.search(self._ledfx)

    def _count_missed(self, type_id: str) -> None:
        for key, entry in tuple(self._entries.items()):
            if entry.type != type_id:
                continue
            entry.missed = 0 if key in self._answered else entry.missed + 1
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
            _LOGGER.debug("Leaving out %r: %s", name, error)
            return
        if info is not None:
            await self._read(type_id, announcement, info)

    async def _read(
        self, type_id: str, announcement: Announcement, info: AsyncServiceInfo
    ) -> None:
        self._has_heard = True
        if info.name in self._gone:
            return
        said = (
            info.server,
            info.parsed_addresses(),
            info.port,
            info.decoded_properties,
        )
        said_before, key = self._announced.get(info.name, (None, None))
        if key is not None and said == said_before and key in self._entries:
            self._answered.add(key)
            return
        seen = await announcement.read(info)
        key = None if seen is None else self.note(type_id, seen)
        if key is not None:
            if len(self._announced) >= MOST_ANNOUNCED:
                # One light can have two names, not hundreds: the oldest goes.
                del self._announced[next(iter(self._announced))]
            self._announced[info.name] = (said, key)

    def _on_gone(self, name: str) -> None:
        """A service said that it goes."""
        if len(self._gone) < MOST_ANNOUNCED:
            self._gone.add(name)
        _, key = self._announced.pop(name, (None, None))
        # One that got a new name says goodbye to the old one.
        if key in self._entries and not self._names_of(key):
            self._forget(key)
            self._tell()

    # ---- who else has a say ------------------------------------------------

    def _finders(self) -> dict[str, Finder]:
        return finders_of(self._ledfx.devices.classes())

    def _announcements(self) -> dict[str, Announcement]:
        return {
            type_id: finder.announcement
            for type_id, finder in self._finders().items()
            if finder.announcement is not None
        }

    def _on_devices_changed(self, event: Event) -> None:
        self._tell()

    def _on_settings_changed(self, event: Event) -> None:
        if self._ledfx.config.find_devices:
            self.start()
        elif self._listening is not None:
            self.stop()
            self._entries.clear()
            self._announced.clear()
            self._failed.clear()
        self._tell()

    def _on_shutdown(self, event: Event) -> None:
        self.stop()

    def _tell(self) -> None:
        """Tell who follows the list, if it changed."""
        shown = (self.state(), self.items())
        if shown != self._told_of:
            self._told_of = shown
            self._ledfx.events.fire_event(ResourceChangedEvent(Resource.FOUND, None))

    def _log_once(self, message: str) -> None:
        if message not in self._logged:
            self._logged.add(message)
            _LOGGER.warning(message)


def _key_of(type_id: str, id: str) -> str:
    """Of a limited length, and still another one for each id."""
    key = f"{type_id}_{id}" if id else type_id
    if len(key) <= MOST_ID_LENGTH:
        return key
    digest = hashlib.sha256(id.encode()).hexdigest()[:16]
    return f"{key[: MOST_ID_LENGTH - 17]}_{digest}"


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
