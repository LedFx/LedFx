"""What a search for MQTT brokers and Home Assistant says of those that answer."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from ipaddress import IPv4Address

import pytest
from zeroconf.asyncio import AsyncServiceInfo

from ledfx.errors import Unavailable
from ledfx.finding import NETWORK_NOT_SEARCHED
from ledfx.mdns import Mdns
from ledfx.mqtt_discovery import (
    BROKER_SERVICE,
    HOME_ASSISTANT_SERVICE,
    FoundBroker,
    FoundHomeAssistant,
    find_mqtt,
)
from tests.test_utilities.fake_mdns import Advertised, FakeMdns

MDNS = Mdns([BROKER_SERVICE, HOME_ASSISTANT_SERVICE])
BROKER = Advertised(
    f"Mosquitto on nas.{BROKER_SERVICE}",
    "nas.local.",
    IPv4Address("192.0.2.5"),
    port=1884,
)
# As Home Assistant's own code fills it in.
HOME_ASSISTANT = Advertised(
    f"Our house.{HOME_ASSISTANT_SERVICE}",
    "0123abcd.local.",
    IPv4Address("192.0.2.6"),
    port=8123,
    properties={
        "location_name": "Our house",
        "uuid": "0123abcd",
        "version": "2026.12.1",
        "external_url": "https://secret.example.com",
        "internal_url": "http://192.0.2.6:8123",
        "base_url": "https://secret.example.com",
    },
)


async def search(
    monkeypatch: pytest.MonkeyPatch, *services: Advertised
) -> list[FoundBroker | FoundHomeAssistant]:
    mdns = FakeMdns(*services)
    mdns.install(monkeypatch)
    found: list[FoundBroker | FoundHomeAssistant] = []
    await find_mqtt(MDNS, found, seconds=0.05)
    assert (mdns.open_browsers, mdns.open_zeroconfs) == (0, 0)
    return sorted(found, key=lambda one: one.address)


async def test_it_reports_brokers_and_home_assistant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert await search(monkeypatch, HOME_ASSISTANT, BROKER) == [
        FoundBroker("broker", "Mosquitto on nas", "192.0.2.5", 1884),
        FoundHomeAssistant(
            "home_assistant", "Our house", "192.0.2.6", "http://192.0.2.6:8123"
        ),
    ]


async def test_a_broker_that_says_little_has_the_usual_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bare = replace(BROKER, address=None, port=None)
    assert await search(monkeypatch, bare) == [
        FoundBroker("broker", "Mosquitto on nas", "nas.local", 1883)
    ]


@pytest.mark.parametrize(
    "sent",
    [
        None,
        "",
        "javascript:alert(1)",
        "http://",
        "http://[broken",
        "http://home.local/\n",
        "http://home.example@192.0.2.9/",
    ],
)
async def test_it_offers_no_link_that_a_browser_should_not_open(
    monkeypatch: pytest.MonkeyPatch, sent: str | None
) -> None:
    odd = replace(HOME_ASSISTANT, properties={"internal_url": sent})
    assert await search(monkeypatch, odd) == [
        FoundHomeAssistant("home_assistant", "Our house", "192.0.2.6", None)
    ]


async def test_it_says_when_the_network_can_not_be_searched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_network() -> None:
        raise OSError(101, "Network is unreachable")

    monkeypatch.setattr("ledfx.mdns.AsyncZeroconf", no_network)
    with pytest.raises(Unavailable, match="Network is unreachable"):
        await find_mqtt(MDNS, [], seconds=0.05)


async def test_it_ends_once_both_searches_have(monkeypatch: pytest.MonkeyPatch) -> None:
    """Also when the first fails: what the other finds is part of the result."""
    ended: list[str] = []

    async def search_one(
        service_type: str,
        seconds: float,
        on_found: Callable[[AsyncServiceInfo], Awaitable[None]],
    ) -> None:
        if service_type == BROKER_SERVICE:
            raise Unavailable(
                "Searching the network", "no network", told=NETWORK_NOT_SEARCHED
            )
        await asyncio.sleep(0.01)
        ended.append(service_type)

    monkeypatch.setattr(MDNS, "search", search_one)
    with pytest.raises(Unavailable, match="no network"):
        await find_mqtt(MDNS, [], seconds=0.05)
    assert ended == [HOME_ASSISTANT_SERVICE]


async def test_a_cancelled_search_ends_once_both_have_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = asyncio.Event()
    closed: list[str] = []

    async def search_one(
        service_type: str,
        seconds: float,
        on_found: Callable[[AsyncServiceInfo], Awaitable[None]],
    ) -> None:
        try:
            started.set()
            await asyncio.Event().wait()
        finally:
            # Closing its sockets takes one longer than the other.
            await asyncio.sleep(0.01 if service_type == HOME_ASSISTANT_SERVICE else 0)
            closed.append(service_type)

    monkeypatch.setattr(MDNS, "search", search_one)
    search = asyncio.create_task(find_mqtt(MDNS, [], seconds=5))
    await started.wait()
    await asyncio.sleep(0)
    search.cancel()
    with pytest.raises(asyncio.CancelledError):
        await search
    assert closed == [BROKER_SERVICE, HOME_ASSISTANT_SERVICE]
