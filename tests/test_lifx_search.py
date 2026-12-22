"""Searching for LIFX devices: LifxSearch, which v1 and v2 share, and
find_lifx_devices, which v2 searches with. The goldens of v1's find_lifx cover
what a search asks and reports."""

import asyncio
from collections.abc import AsyncIterator, Callable
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from ledfx import lifx_discovery
from ledfx.errors import Unavailable
from ledfx.lifx_discovery import (
    FoundLIFX,
    LifxSearch,
    Scan,
    SeenLifx,
    find_lifx_devices,
)
from tests import conftest
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.device_core import core_with_devices
from tests.test_utilities.fake_lifx_network import (
    FakeBulb,
    FakeLifxNetwork,
    Light,
    MatrixLight,
)

# Every address is loopback: no test here may reach a device.
LAMP = Light("d073d5000001", "127.0.0.2", "Lamp")
TILE = MatrixLight("d073d5000002", "127.0.0.3", "Tile")


async def serial_of(seen: SeenLifx) -> str:
    return seen.serial


async def search_both(timeout: float) -> list[lifx_discovery.Scan[str]]:
    search = LifxSearch(serial_of).run(("mdns", "udp"), timeout, "127.0.0.1")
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
        await LifxSearch(on_seen)._report(device, "udp", [])
    device.close.assert_awaited_once()


@pytest.fixture
async def core(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    settings: dict[str, object] = {
        "lifx_broadcast_address": "127.0.0.255",
        "lifx_discovery_timeout": 1,
    }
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


async def test_a_search_takes_as_long_as_the_settings_say(core: MagicMock) -> None:
    core.config.lifx_discovery_timeout = 7
    with patch.object(LifxSearch, "run", AsyncMock(return_value=[Scan("udp")])) as run:
        await find_lifx_devices(core, [])
    run.assert_awaited_once_with(("mdns", "udp"), 7, "127.0.0.255")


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
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    network = FakeLifxNetwork(by_broadcast=[LAMP])
    network.broadcast_error = network.mdns_error = OSError("Network is unreachable")
    network.install(monkeypatch, lifx_discovery)
    with pytest.raises(Unavailable, match="Network is unreachable"):
        await find_lifx_devices(core, [])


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
