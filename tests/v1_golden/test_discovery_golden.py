"""v1 goldens for discovery: /api/find_devices finds and adds WLEDs.

Recorded before finding was split from adding; every later change must keep
these bytes. Each golden ends with the device entries LedFx stored. Regenerate
with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q
"""

import asyncio
import copy
import socket
from collections.abc import AsyncIterator
from dataclasses import replace
from ipaddress import IPv4Address
from unittest.mock import MagicMock

import pytest

import ledfx.utils
from ledfx import mdns_manager
from ledfx.api.find_devices import FindDevicesEndpoint
from ledfx.configuration.models import DeviceEntry
from ledfx.ids import IdKind, is_id
from ledfx.mdns_manager import WLEDHost, ZeroConfRunner
from ledfx.utils import WLED
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.device_core import core_with_devices
from tests.test_utilities.fake_mdns import Advertised, FakeMdns, resolve_only
from tests.v1_golden.harness import (
    Raw,
    Step,
    build_app,
    check,
    golden_names,
    replay,
    updating,
)

FIND = "/api/find_devices"

# Every address is loopback: no test here may reach a device.
KITCHEN = Advertised(
    "WLED-Kitchen._wled._tcp.local.", "Kitchen.test.", IPv4Address("127.0.0.2")
)
# Found by its host name alone.
PORCH = Advertised("WLED-Porch._wled._tcp.local.", "porch.test.")
# Seen, but it never says which host it is on.
SHY = Advertised("WLED-Shy._wled._tcp.local.", None)
# Not a WLED, so the search doesn't ask for it.
PRINTER = Advertised("Printer._http._tcp.local.", "printer.test.")

ADDRESS_OF_HOST = {"kitchen.test": "127.0.0.2", "porch.test": "127.0.0.3"}
NAME_OF_ADDRESS = {"127.0.0.2": "Kitchen", "127.0.0.3": "Porch"}

SCENARIOS: dict[str, list[Step]] = {
    "find_devices_get": [("GET", FIND, None)],
    "find_devices_post": [
        ("POST", FIND, {}),
        ("POST", FIND, {"name_to_icon": None}),
        ("POST", FIND, Raw("not json")),
        ("POST", FIND, [1, 2]),
        ("PUT", FIND, None),
        ("POST", FIND, {"name_to_icon": {"kit": "mdi:knife"}}),
    ],
}


def fake_getaddrinfo(host: str, *args: object, **kwargs: object) -> object:
    return [(socket.AF_INET, socket.SOCK_DGRAM, 17, "", (ADDRESS_OF_HOST[host], 0))]


async def fake_get_config(self: WLED) -> dict[str, object]:
    return {
        "brand": "WLED",
        "name": NAME_OF_ADDRESS[self.ip_address],
        "mac": "aabbccddeeff",
        "vid": 2304090,
        "leds": {"count": 30, "rgbw": False},
    }


@pytest.fixture
async def core(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    """A fake core on the running loop with the real device and virtual
    managers and the real WLED search, on a network with two WLEDs."""
    FakeMdns(KITCHEN, PORCH, SHY, PRINTER).install(monkeypatch, mdns_manager)
    monkeypatch.setattr("ledfx.devices.addresses.socket.getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(WLED, "get_config", fake_get_config)
    # Setting the icons replaces this for every later test.
    monkeypatch.setattr(ledfx.utils, "name_to_icon", {})
    async with core_with_devices(monkeypatch) as fake:
        fake.zeroconf = ZeroConfRunner(fake)
        yield fake
        await fake.zeroconf.async_close()


def device_name(entry: DeviceEntry) -> str:
    return str(entry.config["name"])


async def devices_stored(core: MagicMock, count: int) -> list[DeviceEntry]:
    """The stored device entries, by name, once there are count of them."""
    async with asyncio.timeout(5):
        while len(core.config.devices) < count:
            await asyncio.sleep(0.01)
    return sorted(copy.deepcopy(core.config.devices), key=device_name)


def without_id(entry: DeviceEntry) -> dict[str, object]:
    """entry as a golden shows it. WLEDs found together are added in no fixed
    order, so which of them gets which id differs from run to run."""
    assert is_id(IdKind.DEVICE, entry.id)
    return entry.model_dump(mode="json", exclude={"id"})


async def replay_find(core: MagicMock, steps: list[Step]) -> list[object]:
    return await replay(build_app(core, (FindDevicesEndpoint,)), steps)


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_v1_find_devices_is_unchanged(name: str, core: MagicMock) -> None:
    records = await replay_find(core, SCENARIOS[name])
    stored = await devices_stored(core, 2)
    records.append({"stored": [without_id(entry) for entry in stored]})
    check("discovery", name, records)


async def test_v1_find_devices_adds_nothing_twice(core: MagicMock) -> None:
    await replay_find(core, [("GET", FIND, None)])
    found_first = await devices_stored(core, 2)
    await replay_find(core, [("GET", FIND, None)])
    await asyncio.sleep(0.1)
    assert await devices_stored(core, 2) == found_first


async def test_v1_adds_a_wled_by_its_address_when_its_name_does_not_resolve(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not the porch's, which gave no address."""
    resolve_only(monkeypatch, {})
    await replay_find(core, [("GET", FIND, None)])
    await devices_stored(core, 1)
    await replay_find(core, [("GET", FIND, None)])
    await asyncio.sleep(0.1)
    addresses = [entry.config["ip_address"] for entry in core.config.devices]
    assert addresses == ["127.0.0.2"]


@pytest.mark.parametrize("resolves_first", [True, False])
async def test_v1_adds_a_wled_once_whether_or_not_its_name_resolves(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, resolves_first: bool
) -> None:
    """First under one, then found under the other: LedFx has it already."""
    address_of = {"kitchen.test": "127.0.0.2"}
    FakeMdns(KITCHEN).install(monkeypatch, mdns_manager)
    resolve_only(monkeypatch, address_of if resolves_first else {})
    await replay_find(core, [("GET", FIND, None)])
    added_first = await devices_stored(core, 1)
    [device] = core.devices.values()
    # As after a restart: what its name once resolved to is not known.
    device._destination = None
    resolve_only(monkeypatch, {} if resolves_first else address_of)
    await replay_find(core, [("GET", FIND, None)])
    await asyncio.sleep(0.1)
    assert await devices_stored(core, 1) == added_first


async def test_v1_adds_a_wled_by_its_address_when_adding_it_by_name_fails(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The name resolves for the search, and a moment later no more."""
    address_of = {"kitchen.test": "127.0.0.2"}
    choose_config = ZeroConfRunner._config_to_add

    async def choose_then_forget(runner: ZeroConfRunner, host: WLEDHost) -> object:
        config = await choose_config(runner, host)
        address_of.clear()
        return config

    monkeypatch.setattr(ZeroConfRunner, "_config_to_add", choose_then_forget)
    resolve_only(monkeypatch, address_of)
    # Seen once: a second time, the search would use its address at once.
    async with mdns_manager.AsyncZeroconf() as zeroconf:
        await core.zeroconf.add_wled_device(zeroconf, KITCHEN.name)
    [entry] = core.config.devices
    assert entry.config["ip_address"] == "127.0.0.2"


async def test_v1_adds_a_wled_whose_name_leads_to_another_wled(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A router may still give the name an address that another WLED has now."""
    FakeMdns(KITCHEN).install(monkeypatch, mdns_manager)
    resolve_only(monkeypatch, {"kitchen.test": "127.0.0.3"})
    core.devices.create(
        id="porch",
        type="wled",
        config={"name": "Porch", "ip_address": "127.0.0.3"},
        context=context_of_core(core),
    )
    await replay_find(core, [("GET", FIND, None)])
    await devices_stored(core, 1)
    await replay_find(core, [("GET", FIND, None)])
    await asyncio.sleep(0.1)
    [entry] = core.config.devices  # added once, by its own address
    assert entry.config["ip_address"] == "127.0.0.2"


async def test_v1_adds_no_wled_that_it_has_at_another_of_its_addresses(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    kitchen = replace(KITCHEN, second_address=IPv4Address("127.0.0.9"))
    FakeMdns(kitchen).install(monkeypatch, mdns_manager)
    resolve_only(monkeypatch, {})
    core.devices.create(
        id="old-lamp",
        type="wled",
        config={"name": "Old lamp", "ip_address": "127.0.0.9"},
        context=context_of_core(core),
    )
    await replay_find(core, [("GET", FIND, None)])
    await asyncio.sleep(0.1)
    assert core.config.devices == []  # nothing was added


def test_every_golden_has_a_scenario() -> None:
    if not updating():
        assert golden_names("discovery") == set(SCENARIOS)
