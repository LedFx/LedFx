"""The found list: what LedFx hears and finds by itself, and what leaves the list."""

import asyncio
import logging
import threading
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp.test_utils import TestClient, TestServer
from openrgb.utils import DeviceType
from zeroconf.asyncio import AsyncServiceInfo

import ledfx.mdns
from ledfx import found as found_module
from ledfx import launchpad_discovery, lifx_discovery, openrgb_discovery, utils
from ledfx.api.config import ConfigEndpoint
from ledfx.configuration.models import DeviceEntry
from ledfx.core import LedFxCore
from ledfx.errors import NotFound, Unavailable
from ledfx.events import (
    BaseConfigUpdateEvent,
    Event,
    LedFxShutdownEvent,
    Resource,
    ResourceChangedEvent,
)
from ledfx.finding import Seen
from ledfx.found import Found, FoundList, FoundState
from ledfx.log_queue import LogQueue
from ledfx.utils import WLED
from ledfx.wled_discovery import WLEDDiscovery
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.device_core import core_with_devices
from tests.test_utilities.fake_lifx_network import FakeLifxNetwork, Light, announced
from tests.test_utilities.fake_mdns import Advertised, FakeMdns, resolve_only
from tests.test_utilities.fake_midi import midi_ports
from tests.test_utilities.fake_openrgb import FakeOpenRGB, ServerDevice
from tests.v1_golden.harness import build_app

# Every address is loopback: no test here may reach a device.
KITCHEN = Advertised(
    "wled-kitchen._wled._tcp.local.",
    "wled-kitchen.local.",
    IPv4Address("127.0.0.2"),
    port=80,
    properties={"mac": "AABBCCDDEEFF"},
)
THE_KITCHEN = "wled_aabbccddeeff"
# As a bridge announces itself (https://developers.meethue.com, and what
# diyHue's BridgeEmulator/services/mdns.py sends).
BRIDGE = Advertised(
    "Hue Bridge - 123456._hue._tcp.local.",
    "001788123456.local.",
    IPv4Address("127.0.0.3"),
    port=443,
    properties={"bridgeid": "001788FFFE123456", "modelid": "BSB002"},
)
THE_BRIDGE = "hue_001788fffe123456"
LAMP = Light("d073d5000001", "127.0.0.4", "Desk lamp")
THE_LAMP = "lifx_d073d5000001"
HAS_MIDI = launchpad_discovery._has_midi  # which the network fixture replaces


@dataclass
class Network:
    mdns: FakeMdns
    lifx: FakeLifxNetwork
    openrgb: FakeOpenRGB


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> Network:
    """An empty network, and a computer with nothing attached."""
    lifx = FakeLifxNetwork(by_broadcast=[])
    lifx.install(monkeypatch, lifx_discovery)
    openrgb = FakeOpenRGB("127.0.0.1", 6742)
    openrgb.install(monkeypatch, openrgb_discovery)
    midi_ports(monkeypatch, [])
    resolve_only(monkeypatch, {"wled-kitchen.local": "127.0.0.2"})
    monkeypatch.setattr(WLED, "get_config", AsyncMock(side_effect=AssertionError))
    monkeypatch.setattr(found_module, "runs_in_container", lambda: False)
    monkeypatch.setattr(launchpad_discovery, "_has_midi", lambda: True)
    # The others stand in for addresses in the network.
    monkeypatch.setattr(utils, "LOOPBACK", IPv4Network("127.0.0.1/32"))
    return Network(lifx.mdns, lifx, openrgb)


@pytest.fixture
async def core(
    monkeypatch: pytest.MonkeyPatch, network: Network
) -> AsyncIterator[MagicMock]:
    monkeypatch.setattr(found_module, "FIRST_SEARCH_AFTER_S", 0)
    monkeypatch.setattr(found_module, "MDNS_SEARCH_S", 0.01)
    monkeypatch.setattr(lifx_discovery, "BROADCAST_SEARCH_S", 0.05)
    async with core_with_devices(monkeypatch) as core:
        core.found = FoundList(core)  # which hears of this core's events
        yield core
        core.found.stop()
        await network.mdns.until_closed()


async def until(happened: Callable[[], object]) -> None:
    async with asyncio.timeout(5):
        while not happened():
            await asyncio.sleep(0.005)


async def searched(core: MagicMock) -> dict[str, Found]:
    """What is listed after one search, by key."""
    await core.found._search()
    return {item.key: item for item in core.found.items()}


def add_device(core: MagicMock, type: str, config: dict[str, object]) -> None:
    core.devices.create(
        id=f"dev-{type}",
        type=type,
        config={"name": f"My {type}", **config},
        context=context_of_core(core),
    )


# ---- what is found ---------------------------------------------------------


async def test_it_lists_what_announces_itself_and_contacts_nothing(
    core: MagicMock, network: Network
) -> None:
    core.found.start()
    await until(lambda: core.found.state().state == "listening")
    await until(lambda: not core.found.state().searching)
    network.lifx.by_mdns.clear()  # a question to it would find nobody
    for service in (KITCHEN, BRIDGE, announced(LAMP)):
        network.mdns.appear(service)
    await until(lambda: len(core.found.items()) == 3)
    bridge, lamp, kitchen = core.found.items()
    assert bridge == Found(
        key=THE_BRIDGE,
        kind="hub",
        type="hue",
        name="Hue Bridge - 123456",
        address="127.0.0.3",
        next_step="pair",
        add={"address": "127.0.0.3", "port": 443},
        device_id=None,
        device_count=None,
        ignored=False,
    )
    assert lamp == Found(
        key=THE_LAMP,
        kind="device",
        type="lifx",
        name="LIFX 000001",
        address="127.0.0.4",
        next_step="add",
        add={"name": "LIFX 000001", "ip_address": "127.0.0.4"},
        device_id=None,
        device_count=None,
        ignored=False,
    )
    assert kitchen == Found(
        key=THE_KITCHEN,
        kind="device",
        type="wled",
        name="wled-kitchen",
        address="127.0.0.2",
        next_step="add",
        add={"ip_address": "127.0.0.2"},
        device_id=None,
        device_count=None,
        ignored=False,
    )
    assert core.config.devices == []


async def test_a_search_finds_what_does_not_announce_itself(
    core: MagicMock, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    network.lifx.by_broadcast.append(LAMP)
    ram = ServerDevice(0, "RAM", DeviceType.DRAM, 8)
    network.openrgb.devices += [
        ram,
        replace(ram, id=1),
        replace(ram, id=2, led_count=0),
    ]
    midi_ports(monkeypatch, ["Launchpad Mk2"])
    items = await searched(core)
    assert set(items) == {THE_LAMP, "openrgb_127.0.0.1_6742", "launchpad"}
    assert items[THE_LAMP].name == "Desk lamp"
    server = items["openrgb_127.0.0.1_6742"]
    assert (server.kind, server.next_step, server.device_count) == ("hub", "choose", 2)
    assert server.add == {"address": "127.0.0.1", "port": 6742}
    launchpad = items["launchpad"]
    assert (launchpad.name, launchpad.address) == ("Launchpad Mk2", None)
    assert launchpad.add == {"name": "Launchpad Mk2", "pixel_count": 81, "rows": 9}


async def test_two_things_with_one_name_can_both_be_added(
    core: MagicMock, network: Network
) -> None:
    add_device(core, "ddp", {"name": "Lamp", "ip_address": "127.0.0.9"})
    network.lifx.by_broadcast += [
        Light(f"d073d500001{n}", f"127.0.0.1{n}", "Lamp") for n in range(2)
    ]
    items = await searched(core)
    names = [item.add["name"] for item in items.values() if item.add is not None]
    assert sorted(map(str, names)) == ["Lamp (2)", "Lamp (3)"]


async def test_a_wled_that_was_asked_keeps_its_own_name(
    core: MagicMock, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A search that a person starts asks it; later announcements tell less."""
    network.mdns.appear(KITCHEN)
    get_config = AsyncMock(return_value={"name": "Kitchen shelf"})
    with monkeypatch.context() as asked:
        asked.setattr(WLED, "get_config", get_config)
        asked.setattr("ledfx.wled_discovery.WLED_SEARCH_S", 0.05)
        await WLEDDiscovery(core).find_wleds([])
    assert (await searched(core))[THE_KITCHEN].name == "Kitchen shelf"


@pytest.mark.parametrize(
    "service",
    [
        replace(KITCHEN, server=None),
        replace(BRIDGE, properties={}),
        replace(BRIDGE, properties={"bridgeid": "../../etc"}),
        replace(BRIDGE, properties={**BRIDGE.properties, "modelid": "BSB001"}),
        replace(BRIDGE, address=None),
        replace(BRIDGE, address=IPv4Address("8.8.8.8")),
        replace(announced(LAMP), properties={"id": "x"}),
    ],
    ids=[
        "no host",
        "no bridge id",
        "a bad bridge id",
        "the first bridge",
        "no address",
        "an address elsewhere",
        "a bad serial",
    ],
)
async def test_what_ledfx_can_not_use_is_left_out(
    core: MagicMock, network: Network, service: Advertised
) -> None:
    network.mdns.appear(service)
    assert await searched(core) == {}


@pytest.mark.parametrize("server", ["wled-kitchen.local.", "wled.example.com."])
async def test_no_name_that_is_announced_is_looked_up(
    core: MagicMock, network: Network, monkeypatch: pytest.MonkeyPatch, server: str
) -> None:
    """Anybody can announce one, and a name server would hear of it."""
    look_up = AsyncMock()
    monkeypatch.setattr("ledfx.wled_discovery.look_up", look_up)
    network.mdns.appear(replace(KITCHEN, server=server))
    network.mdns.appear(
        replace(KITCHEN, name="porch._wled._tcp.local.", server=server, address=None)
    )
    items = await searched(core)
    assert {key: item.add for key, item in items.items()} == {
        THE_KITCHEN: {"ip_address": "127.0.0.2"}
    }
    look_up.assert_not_called()


async def test_a_wled_that_ledfx_has_by_its_name_is_not_offered_before_it_resolves(
    core: MagicMock, network: Network
) -> None:
    network.mdns.appear(replace(KITCHEN, properties={}))
    add_device(core, "wled", {"ip_address": "wled-kitchen.local"})
    assert await searched(core) == {}


def with_address(monkeypatch: pytest.MonkeyPatch, address: str) -> None:
    """Give LedFx's computer this one, in a /24."""
    own = utils._OwnAddress(address, "255.255.255.0", is_point_to_point=False)
    monkeypatch.setattr(utils, "_own_addresses", lambda: [own])


@pytest.mark.parametrize("service", [KITCHEN, BRIDGE, announced(LAMP)])
@pytest.mark.parametrize(
    "address",
    [
        "0.0.0.0",
        "255.255.255.255",
        "192.0.2.255",
        "192.0.2.0",
        "224.0.0.251",
        "169.254.7.7",
        "127.0.0.1",
        "192.0.2.7",
    ],
)
async def test_an_address_that_no_device_can_have_is_passed_over(
    core: MagicMock,
    network: Network,
    monkeypatch: pytest.MonkeyPatch,
    service: Advertised,
    address: str,
) -> None:
    """Nobody can add such an entry, and LedFx is no light."""
    with_address(monkeypatch, "192.0.2.7")
    bad = replace(service, address=IPv4Address(address))
    network.mdns.appear(bad)
    assert await searched(core) == {}
    network.mdns.appear(replace(bad, second_address=IPv4Address("192.0.2.9")))
    [item] = (await searched(core)).values()
    assert item.address == "192.0.2.9"


async def test_a_network_of_two_has_two_addresses(
    core: MagicMock, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    own = utils._OwnAddress("192.0.2.0", "255.255.255.254", is_point_to_point=False)
    monkeypatch.setattr(utils, "_own_addresses", lambda: [own])
    network.mdns.appear(replace(KITCHEN, address=IPv4Address("192.0.2.1")))
    assert set(await searched(core)) == {THE_KITCHEN}


async def test_two_long_names_are_two_entries(
    core: MagicMock, network: Network
) -> None:
    long = f"{'a' * 60}.{'b' * 60}"
    for n in (1, 2):
        network.mdns.appear(
            Advertised(
                f"c{n}._wled._tcp.local.",
                f"{long}.c{n}.local.",
                IPv4Address(f"127.0.0.{n + 1}"),
            )
        )
    items = await searched(core)
    assert len(items) == 2
    assert all(len(key) <= found_module.MOST_ID_LENGTH for key in items)


async def test_an_openrgb_server_is_in_use_at_its_own_port(
    core: MagicMock, network: Network
) -> None:
    """Not because one device has its address and another its port."""
    network.openrgb.devices.append(ServerDevice(0, "RAM", DeviceType.DRAM, 8))
    server = "openrgb_127.0.0.1_6742"
    for name, address, port in (("a", "127.0.0.1", 6743), ("b", "127.0.0.9", 6742)):
        config = {"name": name, "ip_address": address, "port": port, "pixel_count": 8}
        core.devices.create(
            id=name, type="openrgb", config=config, context=context_of_core(core)
        )
    assert server in await searched(core)
    core.devices.get("a").update_config({"port": 6742})
    assert server not in await searched(core)


async def test_a_network_without_a_router_has_addresses_of_its_own(
    core: MagicMock, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Of 169.254.x.x: a WLED at the end of a cable."""
    own = utils._OwnAddress("169.254.1.1", "255.255.0.0", is_point_to_point=False)
    monkeypatch.setattr(utils, "_own_addresses", lambda: [own])
    network.mdns.appear(replace(KITCHEN, address=IPv4Address("169.254.7.7")))
    assert set(await searched(core)) == {THE_KITCHEN}


async def test_a_stranger_can_not_fill_the_memory(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(found_module, "MOST_FOUND", 3)
    for n in range(5):
        core.found.note("wled", Seen(f"{n}" * 1000, "x" * 1000, "127.0.0.2", {}))
    items = core.found.items()
    assert len(items) == 3
    assert max(len(item.key) for item in items) == found_module.MOST_ID_LENGTH
    assert max(len(item.name) for item in items) == 64


# ---- what LedFx has --------------------------------------------------------


@pytest.mark.parametrize(
    ("type", "config", "key"),
    [
        ("wled", {"ip_address": "127.0.0.2"}, THE_KITCHEN),
        ("wled", {"ip_address": "wled-kitchen.local"}, THE_KITCHEN),
        ("lifx", {"ip_address": "127.0.0.9", "serial": LAMP.serial}, THE_LAMP),
        ("lifx", {"ip_address": LAMP.ip}, THE_LAMP),
        ("hue", {"ip_address": "127.0.0.3", "group_name": "Hall"}, THE_BRIDGE),
        ("openrgb", {"ip_address": "127.0.0.1"}, "openrgb_127.0.0.1_6742"),
    ],
    ids=["address", "host name", "serial", "LIFX address", "bridge", "server"],
)
async def test_what_ledfx_has_is_not_offered(
    core: MagicMock,
    network: Network,
    type: str,
    config: dict[str, object],
    key: str,
) -> None:
    network.lifx.by_broadcast.append(LAMP)
    network.openrgb.devices.append(ServerDevice(0, "RAM", DeviceType.DRAM, 8))
    network.mdns.appear(KITCHEN)
    network.mdns.appear(BRIDGE)
    everything = {THE_KITCHEN, THE_LAMP, THE_BRIDGE, "openrgb_127.0.0.1_6742"}
    assert set(await searched(core)) == everything
    add_device(core, type, config)
    assert {item.key for item in core.found.items()} == everything - {key}


async def test_a_wled_with_a_new_address_is_known_by_its_mac(
    core: MagicMock, network: Network
) -> None:
    network.mdns.appear(KITCHEN)
    add_device(core, "wled", {"ip_address": "127.0.0.99"})
    assert set(await searched(core)) == {THE_KITCHEN}
    [wled] = core.devices.values()
    wled.hardware_id = "aabbccddeeff"
    assert core.found.items() == []


async def test_ledfx_keeps_a_wleds_mac_and_v1_does_not_show_it(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is read when LedFx connects, and there again after a restart."""
    leds = {"count": 30, "rgbw": False}
    info = {"name": "Shelf", "mac": "AABBCCDDEEFF", "vid": 1, "leds": leds}
    monkeypatch.setattr(WLED, "get_config", AsyncMock(return_value=info))
    await core.devices.add_new_device("wled", {"ip_address": "127.0.0.2"})
    [stored] = core.config.devices
    await until(lambda: stored.hardware_id == "aabbccddeeff")
    app = build_app(core, [ConfigEndpoint])
    async with TestClient(TestServer(app)) as client:
        answer = await (await client.get("/api/config")).json()
    assert [set(entry) for entry in answer["devices"]] == [{"id", "type", "config"}]

    core.devices.destroy(stored.id)
    core.devices.create_from_config([stored])
    [again] = core.devices.values()
    assert again.hardware_id == "aabbccddeeff"


@pytest.mark.parametrize("offline", [True, False])
def test_a_core_starts_looking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offline: bool
) -> None:
    class Started(Exception):
        """Ends the start there."""

    monkeypatch.setattr(LogQueue, "install", MagicMock())
    server = MagicMock(start=AsyncMock())
    monkeypatch.setattr("ledfx.core.HttpServer", MagicMock(return_value=server))
    for name in ("init_image_cache", "register_enum_source"):
        monkeypatch.setattr(f"ledfx.core.{name}", MagicMock())
    integrations = MagicMock()
    integrations.activate_integrations.side_effect = Started
    monkeypatch.setattr(
        "ledfx.core.IntegrationManager", MagicMock(return_value=integrations)
    )
    monkeypatch.setattr("ledfx.core.SENDSPIN_ONLY", True)  # not this computer's audio
    start, add_wleds = MagicMock(), MagicMock()
    monkeypatch.setattr(FoundList, "start", start)
    monkeypatch.setattr(WLEDDiscovery, "add_wleds", add_wleds)
    core = LedFxCore(str(tmp_path), offline_mode=offline)
    core.config.scan_on_startup = True
    try:
        with pytest.raises(Started):
            core.loop.run_until_complete(core.async_start())
        start.assert_called_once_with()  # which looks at offline_mode itself
        assert add_wleds.called is not offline
    finally:
        core.thread_executor.shutdown()
        core.loop.close()
        asyncio.set_event_loop(None)


@pytest.mark.parametrize("key", [THE_KITCHEN, THE_LAMP])
async def test_a_light_that_got_another_address_is_listed_while_it_is_offline(
    core: MagicMock, network: Network, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    network.mdns.appear(KITCHEN)
    network.mdns.appear(announced(LAMP))
    if key == THE_KITCHEN:
        add_device(core, "wled", {"ip_address": "127.0.0.99"})
        [device] = core.devices.values()
        device.hardware_id = "aabbccddeeff"
    else:
        add_device(core, "lifx", {"ip_address": "127.0.0.99", "serial": LAMP.serial})
        [device] = core.devices.values()
    assert key not in await searched(core)

    monkeypatch.setattr(type(device), "online", False)
    found = core.found.get_or_raise(key)
    assert (found.next_step, found.device_id, found.add) == (
        "change_address",
        device.id,
        None,
    )
    assert found.address != "127.0.0.99"

    # Nor a light that is off at the address it had, or a device of another type.
    address = {"ip_address": found.address}
    with monkeypatch.context() as at_its_address:
        at_its_address.setattr(
            device, "_config", device.config.model_copy(update=address)
        )
        assert key not in [item.key for item in core.found.items()]
    with monkeypatch.context() as another_type:
        another_type.setattr(device, "_type", "ddp")
        assert core.found.get_or_raise(key).next_step == "add"

    # With two devices for it, LedFx can't tell which one moved.
    core.devices.create(
        id="twin",
        type=device.type,
        config={**device.config.as_dict(), "name": "Twin"},
        context=context_of_core(core),
    )
    core.devices.get("twin").hardware_id = device.hardware_id
    assert key not in [item.key for item in core.found.items()]


async def test_a_wled_from_before_gets_its_mac_when_it_connects(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    leds = {"count": 30, "rgbw": False}
    info = {"name": "Shelf", "mac": "AABBCCDDEEFF", "vid": 1, "leds": leds}
    monkeypatch.setattr(WLED, "get_config", AsyncMock(return_value=info))
    config = {"name": "Shelf", "ip_address": "127.0.0.2", "pixel_count": 30}
    stored = DeviceEntry(id="shelf", type="wled", config=config)
    core.config.devices.append(stored)
    core.devices.create_from_config([stored])
    assert stored.hardware_id is None
    core.devices.get("shelf").activate()
    await until(lambda: stored.hardware_id == "aabbccddeeff")


async def test_a_device_that_moves_to_another_address_frees_the_one_it_had(
    core: MagicMock, network: Network
) -> None:
    """The new address may be another WLED, so its MAC address goes too."""
    network.mdns.appear(KITCHEN)
    add_device(core, "wled", {"ip_address": "127.0.0.2"})
    [wled] = core.devices.values()
    core.config.devices.append(
        DeviceEntry(id=wled.id, type="wled", config=wled.config.as_dict())
    )
    wled.hardware_id = "aabbccddeeff"
    wled._context.save_hardware_id(wled.id, "aabbccddeeff")
    assert await searched(core) == {}
    told: list[Event] = []
    core.events.add_listener(told.append, Event.RESOURCE_CHANGED)

    core.devices.update_device_config(wled, {"ip_address": "127.0.0.77"})

    await asyncio.sleep(0.01)
    assert [item.key for item in core.found.items()] == [THE_KITCHEN]
    assert (wled.hardware_id, core.config.devices[0].hardware_id) == (None, None)
    assert Resource.FOUND in [
        event.resource for event in told if isinstance(event, ResourceChangedEvent)
    ]


# ---- what leaves the list --------------------------------------------------


async def test_what_says_goodbye_leaves_at_once(
    core: MagicMock, network: Network
) -> None:
    core.found.start()
    network.mdns.appear(KITCHEN)
    await until(core.found.items)
    network.mdns.leave(KITCHEN.name)
    assert core.found.items() == []
    network.mdns.appear(KITCHEN)
    await until(core.found.items)


async def test_a_goodbye_counts_while_ledfx_looks_the_service_up(
    core: MagicMock, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.found.start()
    await until(lambda: core.found.state().state == "listening")
    await until(lambda: not core.found.state().searching)
    look_up = core.mdns.host_of

    async def say_goodbye_meanwhile(
        service_type: str, name: str
    ) -> AsyncServiceInfo | None:
        info = await look_up(service_type, name)
        network.mdns.leave(name)
        return info

    with monkeypatch.context() as slow:
        slow.setattr(core.mdns, "host_of", say_goodbye_meanwhile)
        network.mdns.appear(KITCHEN)
        await until(lambda: KITCHEN.name in core.found._gone)
        await until(lambda: not core.found._reading)
    assert core.found.items() == []
    network.mdns.appear(KITCHEN)
    await until(core.found.items)


async def test_one_that_comes_while_ledfx_reads_many_is_heard_the_next_time(
    core: MagicMock, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.found.start()
    await until(lambda: core.found.state().state == "listening")
    await until(lambda: not core.found.state().searching)
    with monkeypatch.context() as full:
        full.setattr(found_module, "MOST_FOUND", 0)
        network.mdns.appear(KITCHEN)
        await asyncio.sleep(0.02)
        assert core.found.items() == []
    network.mdns.appear(KITCHEN)
    await until(core.found.items)


async def test_ledfx_keeps_only_so_many_names(
    core: MagicMock, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One device can announce itself by as many as it likes."""
    monkeypatch.setattr(found_module, "MOST_ANNOUNCED", 3)
    core.found.start()
    await until(lambda: core.found.state().state == "listening")
    for n in range(9):
        service = replace(KITCHEN, name=f"x{n}._wled._tcp.local.")
        network.mdns.appear(service)
        await until(lambda service=service: service.name in core.found._announced)
        assert len(core.found._announced) <= 3
    for n in range(9):
        network.mdns.leave(f"x{n}._wled._tcp.local.")
    assert len(core.found._gone) <= 3
    assert core.found.items() == []


async def test_what_comes_back_is_heard_at_once(
    core: MagicMock, network: Network
) -> None:
    """Also when it left without a goodbye: somebody switched it off."""
    core.found.start()
    network.mdns.appear(KITCHEN)
    await until(core.found.items)
    await until(lambda: not core.found.state().searching)
    del network.mdns.services[KITCHEN.name]
    for _ in range(3):
        await core.found._search()
    assert core.found.items() == []
    network.mdns.appear(KITCHEN)
    await until(core.found.items)


async def test_a_wled_that_takes_a_new_name_stays(
    core: MagicMock, network: Network
) -> None:
    """It announces itself by that, and says goodbye to the old one."""
    renamed = replace(KITCHEN, name="wled-shelf._wled._tcp.local.")
    core.found.start()
    network.mdns.appear(KITCHEN)
    await until(core.found.items)
    network.mdns.appear(renamed)
    await until(lambda: [item.name for item in core.found.items()] == ["wled-shelf"])
    network.mdns.leave(KITCHEN.name)
    assert [item.key for item in core.found.items()] == [THE_KITCHEN]
    network.mdns.leave(renamed.name)
    assert core.found.items() == []


async def test_what_goes_silent_leaves_after_three_searches(
    core: MagicMock, network: Network
) -> None:
    network.lifx.by_broadcast.append(LAMP)
    assert set(await searched(core)) == {THE_LAMP}
    network.lifx.by_broadcast.clear()
    for _ in range(2):
        assert set(await searched(core)) == {THE_LAMP}
    network.lifx.by_broadcast.append(LAMP)  # it was only slow
    assert set(await searched(core)) == {THE_LAMP}
    network.lifx.by_broadcast.clear()
    for _ in range(2):
        assert set(await searched(core)) == {THE_LAMP}
    assert await searched(core) == {}


async def test_a_search_that_failed_does_not_count(
    core: MagicMock, network: Network, caplog: pytest.LogCaptureFixture
) -> None:
    """And it doesn't stop the search for the others. The log says it once."""
    network.lifx.by_broadcast.append(LAMP)
    await searched(core)
    network.lifx.broadcast_error = OSError("Network is unreachable")
    network.mdns.appear(KITCHEN)
    for _ in range(4):
        assert set(await searched(core)) == {THE_LAMP, THE_KITCHEN}
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert warnings == ["Can't look for LIFX devices: Network is unreachable"]


async def test_a_search_that_breaks_off_does_not_count(
    core: MagicMock, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No socket left, say."""
    network.lifx.by_broadcast.append(LAMP)
    assert THE_LAMP in await searched(core)
    no_socket = AsyncMock(side_effect=OSError(24, "Too many open files"))
    monkeypatch.setattr(lifx_discovery, "ask_the_network", no_socket)
    for _ in range(4):
        assert THE_LAMP in await searched(core)


async def test_it_says_which_devices_it_can_not_look_for(
    core: MagicMock, network: Network
) -> None:
    network.lifx.broadcast_error = OSError("Network is unreachable")
    core.found.start()
    await until(lambda: core.found.state().reason)
    assert core.found.state().reason == (
        "LedFx can't look for LIFX devices: Network is unreachable"
    )
    network.lifx.broadcast_error = None
    await core.found._search()
    assert core.found.state().reason is None


async def test_a_new_address_is_shown_after_the_next_search(
    core: MagicMock, network: Network
) -> None:
    network.mdns.appear(BRIDGE)
    await searched(core)
    network.mdns.appear(replace(BRIDGE, address=IPv4Address("127.0.0.33")))
    items = await searched(core)
    assert items[THE_BRIDGE].address == "127.0.0.33"
    assert items[THE_BRIDGE].add == {"address": "127.0.0.33", "port": 443}


# ---- ignoring --------------------------------------------------------------


async def test_what_is_ignored_stays_so_until_it_is_brought_back(
    core: MagicMock, network: Network
) -> None:
    network.mdns.appear(BRIDGE)
    await searched(core)
    ignored = core.found.ignore(THE_BRIDGE, True)
    assert (ignored.key, ignored.ignored) == (THE_BRIDGE, True)
    core.config_store.request_save.assert_called()
    # After a restart, with the bridge switched off.
    after = FoundList(core)
    [item] = after.items()
    assert (item.key, item.name, item.ignored) == (THE_BRIDGE, ignored.name, True)
    assert (item.address, item.add) == (None, None)
    after.ignore(THE_BRIDGE, False)
    assert after.items() == []
    assert [item.ignored for item in core.found.items()] == [False]


async def test_nothing_unknown_can_be_ignored(core: MagicMock) -> None:
    with pytest.raises(NotFound):
        core.found.ignore("wled_x", True)


# ---- when it listens -------------------------------------------------------


async def test_the_setting_switches_it_off_and_on(
    core: MagicMock, network: Network
) -> None:
    core.found.start()
    network.mdns.appear(KITCHEN)
    await until(core.found.items)
    core.config.find_devices = False
    core.events.fire_event(BaseConfigUpdateEvent({"find_devices": False}))
    await until(lambda: network.mdns.open_zeroconfs == 0)
    assert core.found.state() == FoundState("off", None, False)
    assert core.found.items() == []
    core.config.find_devices = True
    core.events.fire_event(BaseConfigUpdateEvent({"find_devices": True}))
    await until(core.found.items)
    assert core.found.state().state == "listening"


async def test_switched_off_it_still_shows_what_a_search_found(
    core: MagicMock, network: Network
) -> None:
    """One that somebody started. Other settings don't clear it."""
    core.config.find_devices = False
    midi = Seen("", "Launchpad Mk2", None, {})
    core.found.note("launchpad", midi)
    core.events.fire_event(BaseConfigUpdateEvent({"port": 8889}))
    await asyncio.sleep(0.01)
    assert [item.key for item in core.found.items()] == ["launchpad"]
    assert core.found.state().state == "off"


async def test_switched_off_before_the_start_it_does_nothing(
    core: MagicMock, network: Network
) -> None:
    core.config.find_devices = False
    core.found.start()
    await asyncio.sleep(0.02)
    assert core.found.state() == FoundState("off", None, False)
    assert (network.mdns.opened, network.lifx.broadcasts) == (0, [])


async def test_it_lets_the_devices_connect_first(
    core: MagicMock, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(found_module, "FIRST_SEARCH_AFTER_S", 60)
    core.found.start()
    await asyncio.sleep(0.02)
    assert core.found.state() == FoundState("starting", None, False)
    assert (network.mdns.opened, network.lifx.broadcasts) == (0, [])


async def test_it_stops_with_ledfx(core: MagicMock, network: Network) -> None:
    core.found.start()
    await until(lambda: network.mdns.open_browsers)
    core.events.fire_event(LedFxShutdownEvent())
    await network.mdns.until_closed()


async def test_it_does_not_say_that_there_is_no_network_before_it_looked(
    core: MagicMock, network: Network
) -> None:
    core.found.start()
    async with asyncio.timeout(5):
        while core.found.state().state != "listening":
            await asyncio.sleep(0)  # each turn of the loop
    assert core.found.state().reason is None


async def test_it_searches_as_soon_as_there_is_a_network(
    core: MagicMock, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LedFx can start before the Wi-Fi is there. Looking for a network asks
    nobody in it."""
    monkeypatch.setattr(found_module, "LOOK_AT_NETWORKS_EVERY_S", 0.01)
    network.mdns.networks = {"127.0.0.1": 1}
    network.mdns.services = {KITCHEN.name: KITCHEN}
    core.found.start()
    await until(lambda: network.lifx.broadcasts)
    await until(lambda: not core.found.state().searching)
    assert core.found.state() == FoundState("listening", found_module.NO_NETWORK, False)
    await asyncio.sleep(0.05)
    assert len(network.lifx.broadcasts) == 1
    network.mdns.networks = {"127.0.0.1": 1, "home": 2}
    await until(core.found.items)
    assert core.found.state().reason is None


async def test_it_searches_when_its_address_moves_to_another_card(
    core: MagicMock, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    """From the cable to the Wi-Fi, say: its sockets are on the old one."""
    monkeypatch.setattr(found_module, "LOOK_AT_NETWORKS_EVERY_S", 0.01)
    core.found.start()
    await until(lambda: network.lifx.broadcasts)
    await until(lambda: not core.found.state().searching)
    await asyncio.sleep(0.05)
    assert len(network.lifx.broadcasts) == 1
    network.mdns.networks = {"home": 2}
    await until(lambda: len(network.lifx.broadcasts) == 2)


async def test_a_reason_from_before_the_network_came_is_gone_with_it(
    core: MagicMock, network: Network
) -> None:
    network.lifx.broadcast_error = OSError("Network is unreachable")
    network.mdns.networks = {}
    core.found.start()
    await until(lambda: core.found.state().reason == found_module.NO_NETWORK)
    await until(lambda: not core.found.state().searching)
    network.mdns.networks = {"home": 1}
    assert core.found._came_onto_a_network()
    assert core.found.state().reason is None


async def test_offline_it_does_nothing(core: MagicMock, network: Network) -> None:
    core.offline_mode = True
    core.found.start()
    await asyncio.sleep(0.02)
    assert core.found.state().state == "offline"
    assert network.mdns.opened == 0


async def test_without_a_network_it_says_why_and_tries_again(
    core: MagicMock,
    network: Network,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(found_module, "TRY_AGAIN_AFTER_S", 0.01)
    network.mdns.appear(KITCHEN)
    zeroconf = ledfx.mdns.AsyncZeroconf
    no_network = MagicMock(side_effect=OSError(101, "Network is unreachable"))
    monkeypatch.setattr(ledfx.mdns, "AsyncZeroconf", no_network)
    network.openrgb.devices.append(ServerDevice(0, "RAM", DeviceType.DRAM, 8))
    core.found.start()
    await until(lambda: no_network.call_count > 2)
    await until(lambda: not core.found.state().searching)
    assert core.found.state() == FoundState(
        "failed", "[Errno 101] Network is unreachable", False
    )
    # What runs on this computer needs no network.
    assert [item.type for item in core.found.items()] == ["openrgb"]
    assert network.lifx.broadcasts == []
    monkeypatch.setattr(ledfx.mdns, "AsyncZeroconf", zeroconf)
    await until(lambda: len(core.found.items()) == 2)
    assert core.found.state().state == "listening"
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1


async def test_in_a_container_it_says_that_it_may_not_hear(
    core: MagicMock, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Until it hears something."""
    monkeypatch.setattr(found_module, "runs_in_container", lambda: True)
    core.found.start()
    await until(lambda: core.found.state().state == "listening")
    assert core.found.state().reason == found_module.IN_A_CONTAINER
    network.mdns.appear(KITCHEN)
    await until(core.found.items)
    assert core.found.state().reason is None


async def test_it_searches_again_and_again(
    core: MagicMock, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(found_module, "SEARCH_EVERY_S", 0.01)
    core.found.start()
    await until(lambda: len(network.lifx.broadcasts) >= 3)
    assert network.mdns.opened == 1


async def test_a_fault_with_one_type_does_not_stop_the_others(
    core: MagicMock, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = AsyncMock(side_effect=RuntimeError("a bug"))
    monkeypatch.setattr(lifx_discovery.LifxSearch, "run", broken)
    network.openrgb.devices.append(ServerDevice(0, "RAM", DeviceType.DRAM, 8))
    assert set(await searched(core)) == {"openrgb_127.0.0.1_6742"}


# ---- notices ---------------------------------------------------------------


async def test_a_notice_comes_only_when_the_list_changed(
    core: MagicMock, network: Network
) -> None:
    network.mdns.appear(KITCHEN)
    await searched(core)

    told: list[Resource] = []

    def note(event: ResourceChangedEvent) -> None:
        told.append(event.resource)

    core.events.add_listener(note, Event.RESOURCE_CHANGED)
    core.found.note("wled", Seen("aabbccddeeff", "x", "127.0.0.2", {}))
    core.found.note("wled", Seen("aabbccddeeff", "x", "127.0.0.2", {}))
    await asyncio.sleep(0)
    assert told == [Resource.FOUND]
    core.found.ignore(THE_KITCHEN, True)
    await asyncio.sleep(0)
    assert told == [Resource.FOUND] * 2


async def test_a_computer_without_midi_is_not_asked_for_a_launchpad(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The MIDI library would write to the console at each search."""
    ask = MagicMock(return_value=None)
    monkeypatch.setattr(launchpad_discovery, "attached_launchpad", ask)
    monkeypatch.setattr(launchpad_discovery, "_has_midi", HAS_MIDI)
    monkeypatch.setattr(launchpad_discovery.sys, "platform", "linux")
    midi = tmp_path / "seq"
    monkeypatch.setattr(launchpad_discovery, "ALSA_MIDI", str(midi))
    await launchpad_discovery.look_for_launchpad(core)
    ask.assert_not_called()
    midi.touch()
    await launchpad_discovery.look_for_launchpad(core)
    ask.assert_called_once_with()


async def test_a_search_for_a_midi_system_that_hangs_asks_it_once(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Else each search would hold one more thread for good."""
    may_end = threading.Event()
    asked: list[int] = []

    def hangs() -> None:
        asked.append(1)
        may_end.wait(10)

    monkeypatch.setattr(launchpad_discovery, "attached_launchpad", hangs)
    monkeypatch.setattr(launchpad_discovery, "MIDI_TIMEOUT_S", 0.02)
    for _ in range(3):
        with pytest.raises(Unavailable):
            await launchpad_discovery.look_for_launchpad(core)
    # LedFx's stop waits for the threads that are no daemons.
    [asking] = [one for one in threading.enumerate() if one.name == "MIDI search"]
    assert asking.daemon
    may_end.set()
    assert asked == [1]
