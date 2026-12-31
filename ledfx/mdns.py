"""What services on the network announce by mDNS. Mdns is LedFx's one listener:
each kind of search has a service type, and reads its services' answers."""

import asyncio
import ipaddress
import logging
import unicodedata
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Generator,
    Sequence,
)
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field

import ifaddr
from typing_extensions import override
from zeroconf import (
    DNSOutgoing,
    DNSPointer,
    DNSQuestion,
    InterfaceChoice,
    NotRunningException,
    RecordUpdate,
    RecordUpdateListener,
    Zeroconf,
)
from zeroconf.asyncio import (
    AsyncServiceBrowser,
    AsyncServiceInfo,
    AsyncZeroconf,
)
from zeroconf.const import _CLASS_IN, _FLAGS_QR_QUERY, _TYPE_PTR

from ledfx.errors import Unavailable
from ledfx.finding import NETWORK_NOT_SEARCHED
from ledfx.log_records import Named

_LOGGER = logging.getLogger(__name__)

# How long a service that was heard has to say which host it is on.
HOST_REPLY_TIMEOUT_MS = 3000
# A search asks at once, and again after these pauses: Wi-Fi loses questions
# and answers.
PAUSES_BETWEEN_QUESTIONS_S = (1.0, 2.0)
# As much of a service's name as is shown, and as v2 accepts for a name.
MAX_NAME_LENGTH = 128


@dataclass(eq=False)
class Hearer:
    """Somebody who is told of the services of one type, each once."""

    service_type: str
    on_heard: Callable[[str], object]
    on_gone: Callable[[str], object] | None = None
    # The services it was told of, which have not gone since.
    told_of: set[str] = field(default_factory=set)

    def forget(self, name: str) -> None:
        """Tell it of the service again, when that answers or announces itself."""
        self.told_of.discard(name)


class _Announcements(RecordUpdateListener):
    """Tells the hearers which services answer."""

    def __init__(self, hearers: Sequence[Hearer]) -> None:
        self._hearers = hearers

    @override
    def async_update_records(
        self, zc: Zeroconf, now: float, records: list[RecordUpdate]
    ) -> None:
        for update in records:
            if isinstance(update.new, DNSPointer):
                self._tell(
                    service_type=update.new.name.lower(),
                    name=update.new.alias,
                    has_gone=update.new.is_expired(now),
                )

    def _tell(self, service_type: str, name: str, has_gone: bool) -> None:
        for hearer in tuple(self._hearers):
            if hearer.service_type != service_type:
                continue
            if has_gone:
                if name in hearer.told_of:
                    hearer.told_of.remove(name)
                    if hearer.on_gone is not None:
                        hearer.on_gone(name)
            elif name not in hearer.told_of:
                hearer.told_of.add(name)
                hearer.on_heard(name)


def _take_note_of_its_error(ended: asyncio.Task[None]) -> None:
    """Else asyncio logs the error, when who waited for it was cancelled."""
    if not ended.cancelled():
        ended.exception()


class _Connection:
    """The sockets, open, and the browser that keeps asking for the services."""

    def __init__(
        self, service_types: Sequence[str], announcements: _Announcements
    ) -> None:
        self._cards = card_of_each_address()
        self.zeroconf = AsyncZeroconf()
        self.users = 0
        self._is_closed = False
        self._browser: AsyncServiceBrowser | None = None
        # A task of its own. Whoever is cancelled while waiting for zeroconf's
        # start cancels it for all, and zeroconf then never closes its sockets.
        self._start = asyncio.create_task(self._browse(service_types, announcements))
        self._start.add_done_callback(_take_note_of_its_error)
        self._joining: asyncio.Task[None] | None = None

    async def _browse(
        self, service_types: Sequence[str], announcements: _Announcements
    ) -> None:
        await self.zeroconf.zeroconf.async_wait_for_start()
        if self._is_closed:
            return
        self.zeroconf.zeroconf.async_add_listener(announcements, None)
        self._browser = AsyncServiceBrowser(
            self.zeroconf.zeroconf, list(service_types), handlers=[_ignore]
        )

    async def wait_until_started(self) -> None:
        await asyncio.wait([self._start])  # which a cancel does not pass on to it
        self._start.result()

    async def join_new_networks(self) -> None:
        """Hear the networks this computer is on now: one may have come up since
        the sockets opened. A failure is logged: the others are still heard."""
        if self._joining is None or self._joining.done():
            # A task of its own: cancelled halfway, zeroconf leaves a socket open.
            self._joining = asyncio.create_task(self._join())
        await asyncio.wait([self._joining])

    async def _join(self) -> None:
        try:
            cards = card_of_each_address()
            kept = [ip for ip, card in self._cards.items() if cards.get(ip) == card]
            if any(ip in cards and ip not in kept for ip in self._cards):
                # zeroconf goes by the address alone, and would keep the dead
                # sockets of a card that was pulled out and put back.
                await self.zeroconf.async_update_interfaces(kept)
            await self.zeroconf.async_update_interfaces(InterfaceChoice.All)
            self._cards = cards
        except (OSError, RuntimeError) as error:
            _LOGGER.warning("Can't listen on a network that came up: %s", error)

    async def close(self) -> None:
        self._is_closed = True
        try:
            if self._joining is not None:
                await asyncio.wait([self._joining])
            if self._browser is not None:
                await self._browser.async_cancel()
        finally:
            await self.zeroconf.async_close()


@contextmanager
def _without_zeroconfs_errors() -> Generator[None, None, None]:
    """zeroconf logs an error of its own when it can't open its sockets, and raises
    it too. Who listens tells of it: once, however often it tries again."""
    logger = logging.getLogger("zeroconf")

    def is_no_error(record: logging.LogRecord) -> bool:
        return record.levelno < logging.ERROR

    logger.addFilter(is_no_error)
    try:
        yield
    finally:
        logger.removeFilter(is_no_error)


def card_of_each_address() -> dict[str, int | None]:
    """This computer's IPv4 addresses, and the index of the network card that
    each is on. A card that is put back gets a new index."""
    return {
        str(ip.ip): adapter.index
        for adapter in ifaddr.get_adapters()
        for ip in adapter.ips
        if ip.is_IPv4
    }


def _ignore(**_change: object) -> None:
    """The browser asks and remembers; _Announcements hears each answer, also
    of a service that the browser knows already."""


class Mdns:
    """Hears the services of these types. It is open while somebody listens,
    with one set of sockets for all. Loop only."""

    def __init__(self, service_types: Sequence[str]) -> None:
        self._service_types = tuple(service_types)
        self._hearers: list[Hearer] = []
        self._connection: _Connection | None = None
        self._closing: set[asyncio.Task[None]] = set()

    @asynccontextmanager
    async def listening(self) -> AsyncGenerator[_Connection, None]:
        """Listen, at least while the block runs. Raises Unavailable when the
        network can't be searched."""
        connection = self._connection
        if connection is None:
            try:
                with _without_zeroconfs_errors():
                    connection = _Connection(
                        self._service_types, _Announcements(self._hearers)
                    )
            except OSError as error:
                raise Unavailable(
                    "Searching the network", str(error), told=NETWORK_NOT_SEARCHED
                ) from error
            self._connection = connection
        connection.users += 1
        try:
            try:
                await connection.wait_until_started()
            except NotRunningException as error:
                raise Unavailable(
                    "Searching the network",
                    "mDNS did not start",
                    told=NETWORK_NOT_SEARCHED,
                ) from error
            yield connection
        finally:
            connection.users -= 1
            if connection.users == 0:
                self._connection = None
                await self._close(connection)

    async def _close(self, connection: _Connection) -> None:
        """A task of its own, so that a cancel can't cut it short."""
        closing = asyncio.create_task(connection.close())
        self._closing.add(closing)
        closing.add_done_callback(self._closing.discard)
        await asyncio.shield(closing)

    @asynccontextmanager
    async def hearing(
        self,
        service_type: str,
        on_heard: Callable[[str], object],
        on_gone: Callable[[str], object] | None = None,
    ) -> AsyncGenerator[Hearer, None]:
        """While the block runs, call on_heard with the name of each service of
        this type that answers, once until it goes: it says so, or its
        announcement ran out. Then on_gone gets its name. ask() makes those
        answer that are there already. Raises Unavailable as listening."""
        assert service_type in self._service_types
        hearer = Hearer(service_type, on_heard, on_gone)
        async with self.listening():
            self._hearers.append(hearer)
            try:
                yield hearer
            finally:
                self._hearers.remove(hearer)

    async def ask(self, service_type: str, seconds: float) -> None:
        """Ask the services of this type to answer, for this many seconds, also
        on a network that came up lately. Raises Unavailable as listening."""
        loop = asyncio.get_running_loop()
        async with self.listening() as connection:
            await connection.join_new_networks()
            end = loop.time() + seconds
            for pause in (*PAUSES_BETWEEN_QUESTIONS_S, seconds):
                # Without the answers LedFx knows, which would tell the
                # services that gave them to keep quiet.
                question = DNSOutgoing(_FLAGS_QR_QUERY)
                question.add_question(DNSQuestion(service_type, _TYPE_PTR, _CLASS_IN))
                connection.zeroconf.zeroconf.async_send(question)
                left = end - loop.time()
                await asyncio.sleep(min(pause, left))
                if pause >= left:  # a look at the clock could still find some left
                    return

    async def host_of(self, service_type: str, name: str) -> AsyncServiceInfo | None:
        """Ask a service that was heard which host it is on. None when it does
        not say. Raises Unavailable as listening."""
        info = AsyncServiceInfo(service_type, name)
        async with self.listening() as connection:
            # async_request returns False on timeout. An SRV record alone still
            # sets info.server, and that host name can be resolved without
            # mDNS's address.
            await info.async_request(
                connection.zeroconf.zeroconf, HOST_REPLY_TIMEOUT_MS
            )
        return info if info.server else None

    async def search(
        self,
        service_type: str,
        seconds: float,
        on_found: Callable[[AsyncServiceInfo], Awaitable[None]],
    ) -> None:
        """Search for this many seconds, and call on_found once with each
        service that says which host it is on, as soon as it has. Ends when the
        last on_found has. Raises Unavailable as listening."""
        reported: set[str] = set()

        async def ask_and_report(name: str) -> None:
            try:
                info = await self.host_of(service_type, name)
                if info is None or name in reported:
                    return
                reported.add(name)
                await on_found(info)
            except Exception:
                # Whatever one service answers, the others are still reported.
                _LOGGER.exception("Leaving out %r", Named(name))

        # Left in reverse: it hears no more, the services already heard are
        # reported, and only then it closes, unless others listen.
        async with (
            self.listening(),
            asyncio.TaskGroup() as reports,
            self.hearing(
                service_type,
                on_heard=lambda name: reports.create_task(ask_and_report(name)),
            ),
        ):
            await self.ask(service_type, seconds)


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
