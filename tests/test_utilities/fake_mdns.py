"""mDNS answers without a network: stands in for zeroconf in ledfx.mdns."""

import asyncio
import socket
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv6Address
from typing import Literal
from unittest.mock import MagicMock

import ifaddr
import pytest
from zeroconf import (
    DNSOutgoing,
    DNSPointer,
    InterfaceChoice,
    IPVersion,
    RecordUpdate,
    RecordUpdateListener,
    ServiceInfo,
    current_time_millis,
    service_type_name,
)
from zeroconf.const import _CLASS_IN, _TYPE_PTR

import ledfx.mdns


@dataclass(frozen=True)
class Advertised:
    """A service on the network. Without a server, it is seen but never says
    which host it is on. A server without an address is one whose address
    records were lost."""

    name: str
    server: str | None
    address: IPv4Address | IPv6Address | None = None
    second_address: IPv4Address | IPv6Address | None = None
    port: int | None = None
    network: str = "home"
    # What its TXT record says.
    properties: Mapping[str | bytes, str | bytes | None] = field(default_factory=dict)


def resolve_only(
    monkeypatch: pytest.MonkeyPatch, address_of: Mapping[str, str]
) -> None:
    """Make LedFx resolve these host names, and no others: the network is not
    asked. In a container that is so for every name ending in .local."""

    def getaddrinfo(host: str, *args: object) -> object:
        if host not in address_of:
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        return [(socket.AF_INET, socket.SOCK_DGRAM, 17, "", (address_of[host], 0))]

    monkeypatch.setattr("ledfx.devices.addresses.socket.getaddrinfo", getaddrinfo)


class FakeMdns:
    """The services that answer, and what is open."""

    def __init__(self, *services: Advertised) -> None:
        self.services = {service.name: service for service in services}
        self.open_browsers = 0
        self.open_zeroconfs = 0
        self.opened = 0  # how many times
        self.questions: list[str] = []  # the service types asked for
        # Those this computer is on now, and those the listener's sockets are on:
        # by this computer's address there, on which network card.
        self.networks = {"home": 1}
        self.joined: dict[str, int] = {}
        self._listeners: list[RecordUpdateListener] = []

    def appear(self, service: Advertised) -> None:
        """It announces itself, unasked."""
        self.services[service.name] = service
        self._announce(service.name, ttl_s=4500)

    def leave(self, name: str) -> None:
        """It says that it goes."""
        del self.services[name]
        self._announce(name, ttl_s=0)

    async def until_closed(self) -> None:
        """Wait until nobody listens. That takes a few turns of the loop."""
        async with asyncio.timeout(5):
            while self.open_browsers or self.open_zeroconfs:
                await asyncio.sleep(0.001)

    def _announce(self, name: str, ttl_s: int) -> None:
        service = self.services.get(name)
        if service is not None and not self._hears(service.network):
            return
        service_type = name.partition(".")[2]
        record = DNSPointer(service_type, _TYPE_PTR, _CLASS_IN, ttl_s, name)
        for listener in tuple(self._listeners):
            listener.async_update_records(
                MagicMock(), current_time_millis(), [RecordUpdate(record)]
            )

    def _hears(self, network: str) -> bool:
        """A socket on a card that has gone is deaf, also when another card has
        its address now."""
        card = self.networks.get(network)
        return card is not None and self.joined.get(network) == card

    def _adapters(self) -> list[ifaddr.Adapter]:
        return [
            ifaddr.Adapter(f"card{card}", f"card{card}", [ifaddr.IP(ip, 24, ip)], card)
            for ip, card in self.networks.items()
        ]

    def _answer(self, service_type: str) -> None:
        """Each service of this type answers, goes and comes back."""
        for name in tuple(self.services):
            if name.partition(".")[2] == service_type:
                for ttl_s in (4500, 4500, 0, 4500):
                    self._announce(name, ttl_s)

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Make LedFx listen here instead of on the network."""
        fake = self

        class Zeroconf:
            """AsyncZeroconf, and the Zeroconf inside it."""

            def __init__(self) -> None:
                fake.open_zeroconfs += 1
                fake.opened += 1
                fake.joined = dict(fake.networks)
                self.zeroconf = self
                loop = asyncio.get_running_loop()
                self._started: asyncio.Future[None] = loop.create_future()
                loop.call_soon(self._start)

            def _start(self) -> None:
                if not self._started.done():
                    self._started.set_result(None)

            async def async_wait_for_start(self) -> None:
                """As in zeroconf, this cancels the start itself when the task
                that waits for it is cancelled."""
                await self._started

            def async_add_listener(
                self, listener: RecordUpdateListener, question: None
            ) -> None:
                fake._listeners.append(listener)

            def async_send(self, question: DNSOutgoing) -> None:
                assert fake.open_zeroconfs > 0, "asked after the search was closed"
                for asked in question.questions:
                    fake.questions.append(asked.name)
                    asyncio.get_running_loop().call_soon(fake._answer, asked.name)

            async def async_update_interfaces(
                self, interfaces: list[str] | Literal[InterfaceChoice.All]
            ) -> None:
                """As in zeroconf, an address that it has already stays as it is."""
                assert fake.open_zeroconfs > 0, "joined after the search was closed"
                fake.joined = {
                    address: fake.joined.get(address, card)
                    for address, card in fake.networks.items()
                    if interfaces is InterfaceChoice.All or address in interfaces
                }

            async def async_close(self) -> None:
                # Raises when the start was cancelled: it then stays open.
                await self._started
                fake.open_zeroconfs -= 1
                fake._listeners.clear()

        class ServiceBrowser:
            """AsyncServiceBrowser, which asks by itself now and then."""

            def __init__(
                self,
                zeroconf: Zeroconf,
                service_types: list[str],
                handlers: list[Callable[..., None]],
            ) -> None:
                fake.open_browsers += 1

            async def async_cancel(self) -> None:
                fake.open_browsers -= 1

        class AskedService:
            """AsyncServiceInfo: what a service answers when it is asked. It
            takes no name that DNS does not allow."""

            def __init__(self, service_type: str, name: str) -> None:
                service_type_name(name, strict=False)
                self.name = name
                self._service = fake.services[name]
                self.server: str | None = None
                self.port: int | None = None
                self.decoded_properties: dict[str, str | None] = {}

            async def async_request(self, zeroconf: Zeroconf, timeout: float) -> bool:
                assert fake.open_zeroconfs > 0, "asked after the search was closed"
                await asyncio.sleep(0)
                service = self._service
                self.server = service.server
                self.port = service.port
                # As zeroconf reads them from the network.
                record = ServiceInfo(
                    "_x._tcp.local.",
                    "x._x._tcp.local.",
                    properties=dict(service.properties),
                )
                self.decoded_properties = record.decoded_properties
                return self._service.address is not None

            def parsed_addresses(self, version: IPVersion = IPVersion.All) -> list[str]:
                service = self._service
                return [
                    str(address)
                    for address in (service.address, service.second_address)
                    if address is not None
                    and (address.version == 4 or version is not IPVersion.V4Only)
                ]

        monkeypatch.setattr(ifaddr, "get_adapters", self._adapters)
        monkeypatch.setattr(ledfx.mdns, "AsyncZeroconf", Zeroconf)
        monkeypatch.setattr(ledfx.mdns, "AsyncServiceBrowser", ServiceBrowser)
        monkeypatch.setattr(ledfx.mdns, "AsyncServiceInfo", AskedService)
