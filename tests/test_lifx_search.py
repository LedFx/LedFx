"""Searching for LIFX devices: LifxSearch, which v1 and v2 share, and
find_lifx_devices, which v2 searches with. The goldens of v1's find_lifx cover
what a search asks and reports."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field, replace
from functools import partial
from ipaddress import IPv6Address
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from lifx import LifxTimeoutError
from typing_extensions import override

from ledfx import lifx_discovery
from ledfx.errors import Unavailable
from ledfx.finding import NETWORK_NOT_SEARCHED
from ledfx.lifx_discovery import (
    LIFX_SERVICE,
    FoundLIFX,
    LifxSearch,
    Method,
    SeenLifx,
    find_lifx_devices,
)
from ledfx.mdns import Mdns
from ledfx.udp_search import ask_through
from tests import conftest
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.device_core import core_with_devices
from tests.test_utilities.fake_lifx_network import (
    FakeBulb,
    FakeLifxNetwork,
    Light,
    MatrixLight,
    announced,
    service_reply,
)
from tests.test_utilities.skipping_loop import run_skipping

# Every address is loopback: no test here may reach a device.
LAMP = Light("d073d5000001", "127.0.0.2", "Lamp")
TILE = MatrixLight("d073d5000002", "127.0.0.3", "Tile")
MDNS = Mdns([LIFX_SERVICE])


async def serial_of(seen: SeenLifx) -> str:
    return seen.serial


async def search_both(timeout: float) -> list[lifx_discovery.Scan[str]]:
    search = LifxSearch(MDNS, serial_of).run(("mdns", "udp"), timeout, "127.0.0.1")
    return await asyncio.wait_for(search, 2)


async def test_both_methods_run_at_once() -> None:
    udp_started = asyncio.Event()

    async def mdns(found: list[str], *_: object) -> None:
        await udp_started.wait()  # would never finish if udp ran after it
        found.append("m")

    async def udp(found: list[str], *_: object) -> None:
        udp_started.set()
        found.append("u")

    with (
        patch.object(LifxSearch, "_scan_mdns", side_effect=mdns),
        patch.object(LifxSearch, "_scan_udp", side_effect=udp),
    ):
        scans = await search_both(timeout=1)
    assert [scan.found for scan in scans] == [["m"], ["u"]]


async def test_a_scan_that_takes_too_long_is_stopped() -> None:
    mdns_cancelled = asyncio.Event()

    async def mdns(found: list[str], *_: object) -> None:
        found.append("m")  # not reported: what it was doing with it is cut off
        try:
            await asyncio.Event().wait()
        finally:
            mdns_cancelled.set()

    async def udp(found: list[str], *_: object) -> None:
        found.append("u")

    with (
        patch.object(LifxSearch, "_scan_mdns", side_effect=mdns),
        patch.object(LifxSearch, "_scan_udp", side_effect=udp),
        patch.object(lifx_discovery, "SCAN_GRACE", 0),
    ):
        scans = await search_both(timeout=0.05)
    assert [scan.found for scan in scans] == [[], ["u"]]
    assert mdns_cancelled.is_set()


async def test_a_scan_that_breaks_does_not_lose_what_the_other_found() -> None:
    async def mdns(*_: object) -> None:
        raise RuntimeError("add_new_device blew up")

    async def udp(found: list[str], *_: object) -> None:
        found.append("u")

    with (
        patch.object(LifxSearch, "_scan_mdns", side_effect=mdns),
        patch.object(LifxSearch, "_scan_udp", side_effect=udp),
    ):
        [by_mdns, by_udp] = await search_both(timeout=1)
    assert isinstance(by_mdns.error, RuntimeError)
    assert (by_udp.found, by_udp.error) == (["u"], None)


@pytest.mark.parametrize("cancelled_in", ["get_label", "on_seen"])
async def test_a_device_is_closed_when_its_scan_is_cancelled(cancelled_in: str) -> None:
    device = MagicMock(serial="d073d5000001", ip="127.0.0.2")
    device.get_label = AsyncMock(return_value="Lamp")
    device.close = AsyncMock()
    on_seen = AsyncMock()
    stopped = device.get_label if cancelled_in == "get_label" else on_seen
    stopped.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await LifxSearch(MDNS, on_seen)._report(device, "udp", [])
    device.close.assert_awaited_once()


@pytest.fixture
async def core(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    monkeypatch.setattr(lifx_discovery, "BROADCAST_SEARCH_S", 1)
    settings: dict[str, object] = {"lifx_broadcast_address": "127.0.0.255"}
    async with core_with_devices(monkeypatch, settings) as fake:
        yield fake


AddBulb = Callable[[str, dict[str, object]], None]


@pytest.fixture
def add_bulb(core: MagicMock) -> AddBulb:
    def add(id: str, config: dict[str, object]) -> None:
        core.devices.create(
            id=id,
            type="lifx",
            config={"name": id, **config},
            context=context_of_core(core),
        )

    return add


async def test_a_cancelled_search_ends_once_its_scans_have_closed() -> None:
    searching = asyncio.Event()
    closed: list[Method] = []

    def scan(method: Method) -> Callable[..., Awaitable[None]]:
        async def scan_until_cancelled(*_: object) -> None:
            try:
                searching.set()
                await asyncio.Event().wait()
            finally:
                await asyncio.sleep(0.01)  # closing a socket, say
                closed.append(method)

        return scan_until_cancelled

    with (
        patch.object(LifxSearch, "_scan_mdns", side_effect=scan("mdns")),
        patch.object(LifxSearch, "_scan_udp", side_effect=scan("udp")),
    ):
        search = asyncio.create_task(search_both(timeout=1))
        await searching.wait()
        search.cancel()
        with pytest.raises(asyncio.CancelledError):
            await search
    assert sorted(closed) == ["mdns", "udp"]


async def test_a_cancelled_search_closes_mdns_and_the_device_it_was_asking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = asyncio.Event()

    class Silent(Light):
        @override
        async def get_label(self) -> str:
            asked.set()
            await asyncio.Event().wait()
            return ""

    silent = Silent("d073d5000008", "127.0.0.8", None)
    network = FakeLifxNetwork(by_broadcast=[], by_mdns=[silent])
    network.install(monkeypatch, lifx_discovery)
    search = asyncio.create_task(
        LifxSearch(MDNS, serial_of).run(("mdns",), 1, "127.0.0.1")
    )
    await asyncio.wait_for(asked.wait(), 2)
    search.cancel()
    with pytest.raises(asyncio.CancelledError):
        await search
    assert (silent.closed, network.mdns.open_zeroconfs) == (1, 0)


async def test_a_device_that_cannot_be_added_does_not_cost_the_others(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LedFx sends to IPv4 addresses only."""
    ipv6_only = Light("d073d5000009", "fd00::9", "Thread lamp")
    network = FakeLifxNetwork(by_broadcast=[], by_mdns=[ipv6_only, TILE])
    network.install(monkeypatch, lifx_discovery)
    found: list[FoundLIFX] = []
    await find_lifx_devices(core, found)
    assert [device.name for device in found] == ["Tile"]


async def test_it_reports_each_device_and_adds_none(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    network = FakeLifxNetwork(by_broadcast=[LAMP], by_mdns=[TILE, TILE, LAMP])
    network.install(monkeypatch, lifx_discovery)
    found: list[FoundLIFX] = []
    await find_lifx_devices(core, found)
    assert found == [
        FoundLIFX(
            type="lifx",
            name="Tile",
            address="127.0.0.3",
            config={"name": "Tile", "ip_address": "127.0.0.3"},
            device_id=None,
        ),
        FoundLIFX(
            type="lifx",
            name="Lamp",
            address="127.0.0.2",
            config={"name": "Lamp", "ip_address": "127.0.0.2"},
            device_id=None,
        ),
    ]
    assert core.config.devices == []
    assert set(network.broadcasts) == {("127.0.0.255", 56700)}


async def test_two_that_answer_with_one_serial_number_are_reported_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """v1 adds what it reports. Only the found list hears of the second."""
    twin = Light(LAMP.serial, "127.0.0.9", "Lamp")
    FakeLifxNetwork(by_broadcast=[LAMP, twin]).install(monkeypatch, lifx_discovery)
    [scan] = await LifxSearch(MDNS, serial_of).run(("udp",), 1, "127.0.0.1")
    assert scan.found == [LAMP.serial]


async def test_a_device_found_by_an_ipv6_address_first_is_not_lost(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    network = FakeLifxNetwork(
        by_broadcast=[LAMP], by_mdns=[Light(LAMP.serial, "fd00::2", "Lamp")]
    )
    network.install(monkeypatch, lifx_discovery)
    found: list[FoundLIFX] = []
    await find_lifx_devices(core, found)
    assert [device.address for device in found] == [LAMP.ip]


async def test_a_device_that_did_not_answer_after_the_broadcast_is_asked_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Once mDNS hears it: an answer can get lost."""
    network = FakeLifxNetwork(by_broadcast=[LAMP])
    network.install(monkeypatch, lifx_discovery)
    asked: list[str] = []

    async def answers_the_second_time(ip: str, port: int) -> FakeBulb:
        asked.append(ip)
        if len(asked) == 1:
            network.mdns.appear(announced(LAMP))
            raise LifxTimeoutError("no answer")
        return LAMP

    monkeypatch.setattr(lifx_discovery, "find_by_ip", answers_the_second_time)
    [by_mdns, by_udp] = await search_both(timeout=0.1)
    assert (by_mdns.found, by_udp.found) == ([LAMP.serial], [])


@pytest.mark.parametrize("address", [None, IPv6Address("fe80::1")])
async def test_a_device_without_an_address_ledfx_can_use_is_left_out(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    address: IPv6Address | None,
) -> None:
    network = FakeLifxNetwork(by_broadcast=[])
    network.install(monkeypatch, lifx_discovery)
    network.mdns.appear(replace(announced(LAMP), address=address))
    [by_mdns, _] = await search_both(timeout=0.1)
    assert (by_mdns.found, network.asked) == ([], [])
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


async def test_a_device_is_asked_at_the_port_it_announces(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    network = FakeLifxNetwork(by_broadcast=[TILE])
    network.install(monkeypatch, lifx_discovery)
    network.mdns.appear(replace(announced(LAMP), port=56799))
    await search_both(timeout=0.1)
    assert sorted(network.asked) == [(LAMP.ip, 56799), (TILE.ip, 56700)]


async def test_mdns_listens_no_longer_than_it_has_to(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The broadcast's half goes on for as long as v1 is told."""
    FakeLifxNetwork(by_broadcast=[]).install(monkeypatch, lifx_discovery)
    monkeypatch.setattr(lifx_discovery, "LIFX_MDNS_SEARCH_S", 0.01)
    search = LifxSearch(MDNS, serial_of).run(("mdns",), 60, "127.0.0.1")
    [by_mdns] = await asyncio.wait_for(search, 5)
    assert by_mdns.error is None


async def test_another_bulb_that_had_its_address_is_not_the_one_found(
    core: MagicMock, add_bulb: AddBulb, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The router gave this one the address that LedFx has for that one."""
    add_bulb("hall", {"ip_address": LAMP.ip, "serial": "d073d5000007"})
    FakeLifxNetwork(by_broadcast=[LAMP]).install(monkeypatch, lifx_discovery)
    found: list[FoundLIFX] = []
    await find_lifx_devices(core, found)
    assert [device.device_id for device in found] == [None]


async def test_v1_gets_a_label_as_the_bulb_gave_it_and_v2_one_to_show(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    spaced = Light("d073d5000006", "127.0.0.6", " Lamp ")
    FakeLifxNetwork(by_broadcast=[spaced]).install(monkeypatch, lifx_discovery)

    async def label_of(seen: SeenLifx) -> str:
        return seen.label

    [scan] = await LifxSearch(MDNS, label_of).run(("udp",), 0.1, "127.0.0.1")
    assert scan.found == [" Lamp "]
    found: list[FoundLIFX] = []
    await find_lifx_devices(core, found)
    assert [device.name for device in found] == ["Lamp"]


@pytest.mark.parametrize(
    "config",
    [
        {"ip_address": "127.0.0.9", "serial": LAMP.serial},
        {"ip_address": LAMP.ip},
    ],
    ids=["serial", "address"],
)
async def test_it_names_the_device_ledfx_has_for_it(
    core: MagicMock,
    add_bulb: AddBulb,
    monkeypatch: pytest.MonkeyPatch,
    config: dict[str, object],
) -> None:
    """By its serial, as its address can change, or else by its address."""
    add_bulb("hall", config)
    FakeLifxNetwork(by_broadcast=[LAMP, TILE]).install(monkeypatch, lifx_discovery)
    found: list[FoundLIFX] = []
    await find_lifx_devices(core, found)
    assert {bulb.name: bulb.device_id for bulb in found} == {
        "Lamp": "hall",
        "Tile": None,
    }


async def test_each_found_device_can_be_added_by_the_name_it_comes_with(
    core: MagicMock, add_bulb: AddBulb, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bulbs keep the label they were sold with, and LedFx takes a name once."""
    bulbs: list[FakeBulb] = [
        Light(f"d073d500001{n}", f"127.0.0.1{n}", "Lamp") for n in range(3)
    ]
    add_bulb("Lamp", {"ip_address": bulbs[0].ip})
    FakeLifxNetwork(by_broadcast=bulbs).install(monkeypatch, lifx_discovery)
    found: list[FoundLIFX] = []
    await find_lifx_devices(core, found)
    assert [bulb.name for bulb in found] == ["Lamp"] * 3
    assert {bulb.address: bulb.config["name"] for bulb in found} == {
        "127.0.0.10": "Lamp",  # the one LedFx has
        "127.0.0.11": "Lamp (2)",
        "127.0.0.12": "Lamp (3)",
    }


@dataclass
class SearchInTime:
    """What a search found, and the seconds that passed until each and until its end."""

    found_after: dict[str, float] = field(default_factory=dict[str, float])
    ended_after: float = 0


def search_in_time(
    monkeypatch: pytest.MonkeyPatch,
    answers_after: dict[str, float],
    asking_takes: float = 0,
) -> SearchInTime:
    """Search among lamps that answer the broadcast after so many seconds, by their
    labels. Each then takes asking_takes seconds to say who it is."""
    lamps = {
        f"127.0.1.{n}": Light(f"d073d50001{n:02x}", f"127.0.1.{n}", label)
        for n, label in enumerate(answers_after, start=1)
    }
    waiting = [
        (after, service_reply(lamp), lamp.ip)
        for after, lamp in zip(answers_after.values(), lamps.values(), strict=True)
    ]

    async def next_packet() -> tuple[bytes, str]:
        await asyncio.sleep(0)  # as read_packet
        if not waiting:
            await asyncio.Event().wait()
        after, packet, ip = waiting[0]
        await asyncio.sleep(max(0, after - asyncio.get_running_loop().time()))
        del waiting[0]
        return packet, ip

    async def find_by_ip(ip: str, port: int) -> FakeBulb:
        await asyncio.sleep(asking_takes)
        return lamps[ip]

    FakeLifxNetwork(by_broadcast=[]).install(monkeypatch, lifx_discovery)
    ask_here = partial(ask_through, MagicMock(), next_packet)
    monkeypatch.setattr(lifx_discovery, "ask_the_network", ask_here)
    monkeypatch.setattr(lifx_discovery, "find_by_ip", find_by_ip)
    result = SearchInTime()

    class Found(list[FoundLIFX]):
        @override
        def append(self, lamp: FoundLIFX) -> None:
            super().append(lamp)
            result.found_after[lamp.name] = asyncio.get_running_loop().time()

    async def search() -> None:
        # A new config has 30 seconds, which only v1 waits.
        async with core_with_devices(monkeypatch) as core:
            await find_lifx_devices(core, Found())
            result.ended_after = asyncio.get_running_loop().time()

    run_skipping(search())
    return result


@pytest.mark.parametrize("answers_after", [{}, {"At once": 0.0}, {"Slow": 3.0}])
def test_a_search_shows_each_as_it_answers_and_ends_after_five_seconds(
    monkeypatch: pytest.MonkeyPatch, answers_after: dict[str, float]
) -> None:
    search = search_in_time(monkeypatch, answers_after)
    assert search.found_after == pytest.approx(answers_after, abs=0.01)
    assert search.ended_after == pytest.approx(5, abs=0.01)


def test_each_that_answered_is_asked_also_when_that_takes_longer_than_the_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lamps = {f"Lamp {n}": 0.0 for n in range(20)}
    search = search_in_time(monkeypatch, lamps, asking_takes=0.3)
    assert search.found_after.keys() == lamps.keys()
    assert search.ended_after == pytest.approx(20 * 0.3, abs=0.01)


async def test_a_fault_of_ledfx_is_not_blamed_on_the_network(core: MagicMock) -> None:
    broken = AsyncMock(side_effect=RuntimeError("a bug"))
    with (
        patch.object(LifxSearch, "_scan_mdns", broken),
        patch.object(LifxSearch, "_scan_udp", broken),
        pytest.raises(RuntimeError, match="a bug"),
    ):
        await find_lifx_devices(core, [])


async def test_a_search_works_while_one_method_does(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    network = FakeLifxNetwork(by_broadcast=[LAMP], by_mdns=[TILE])
    network.broadcast_error = OSError("Network is unreachable")
    network.install(monkeypatch, lifx_discovery)
    found: list[FoundLIFX] = []
    await find_lifx_devices(core, found)
    assert [bulb.name for bulb in found] == ["Tile"]


async def test_a_search_fails_when_no_method_works(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    network = FakeLifxNetwork(by_broadcast=[LAMP])
    network.broadcast_error = network.mdns_error = OSError("Network is unreachable")
    network.install(monkeypatch, lifx_discovery)
    with pytest.raises(Unavailable, match="Network is unreachable"):
        await find_lifx_devices(core, [])
    # It is no fault of LedFx.
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []


async def test_a_search_fails_when_one_method_fails_and_the_other_never_ends(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def never_ends(*_: object) -> None:
        await asyncio.Event().wait()

    network = FakeLifxNetwork(by_broadcast=[LAMP])
    network.mdns_error = OSError("Network is unreachable")
    network.install(monkeypatch, lifx_discovery)
    with (
        patch.object(LifxSearch, "_scan_udp", side_effect=never_ends),
        patch.object(lifx_discovery, "SCAN_GRACE", -0.95),  # of the 1 s it takes
        pytest.raises(Unavailable, match="unreachable; udp took too long"),
    ):
        await find_lifx_devices(core, [])


async def test_a_search_that_found_something_did_not_fail(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    network = FakeLifxNetwork(by_broadcast=[LAMP], by_mdns=[TILE])
    network.broadcast_error = OSError("Network is unreachable")
    network.install(monkeypatch, lifx_discovery)
    search = core.mdns.search

    async def breaks_off(*args: object) -> None:
        await search(*args)
        raise Unavailable(
            "Searching the network",
            "Network is unreachable",
            told=NETWORK_NOT_SEARCHED,
        )

    monkeypatch.setattr(core.mdns, "search", breaks_off)
    found: list[FoundLIFX] = []
    await find_lifx_devices(core, found)
    assert [bulb.name for bulb in found] == ["Tile"]


@pytest.mark.usefixtures("live_ledfx")
async def test_a_device_added_by_its_address_alone_is_asked_what_it_is(
    core: MagicMock,
) -> None:
    """So a search need not say, and v2 has no lookup of one address. The
    emulator answers here, on a port of its own."""
    await core.devices.add_new_device(
        "lifx",
        {
            "name": "Ceiling",
            "ip_address": "127.0.0.1",
            "port": conftest.lifx_emulator_port,
        },
    )
    [stored] = core.config.devices
    config = stored.model_dump()["config"]
    assert config["serial"] == conftest.LIFX_TEST_SERIAL
    assert (config["lifx_type"], config["pixel_count"]) == ("matrix", 64)
