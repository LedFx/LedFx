"""The found list: what LedFx hears and finds by itself, and what leaves the list."""

import asyncio
import logging
import threading
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, call

import numpy as np
import pytest
from aiohttp.test_utils import TestClient, TestServer
from openrgb.utils import DeviceType
from zeroconf.asyncio import AsyncServiceInfo

import ledfx.mdns
from ledfx import (
    artnet_discovery,
    govee_discovery,
    launchpad_discovery,
    lifx_discovery,
    openrgb_discovery,
    twinkly_discovery,
    utils,
    zengge_discovery,
)
from ledfx import found as found_module
from ledfx.api.config import ConfigEndpoint
from ledfx.configuration.models import DeviceEntry, HubEntry
from ledfx.core import LedFxCore
from ledfx.devices import Device, DeviceManager
from ledfx.devices.govee import Govee
from ledfx.devices.output_supervisor import OpenAttempt, OutputNotReady
from ledfx.devices.wled import WLEDDevice
from ledfx.errors import NotFound, Unavailable
from ledfx.events import (
    BaseConfigUpdateEvent,
    DeviceCreatedEvent,
    DevicesUpdatedEvent,
    Event,
    LedFxShutdownEvent,
    Resource,
    ResourceChangedEvent,
)
from ledfx.finding import NETWORK_NOT_SEARCHED, Finder, Seen
from ledfx.found import FoundDevice, FoundList, FoundState
from ledfx.log_queue import LogQueue
from ledfx.udp_search import AnswersGoElsewhere
from ledfx.utils import WLED, WLEDNoAnswer
from ledfx.wled_discovery import WLED_FINDER, WLEDDiscovery
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.device_core import core_with_devices
from tests.test_utilities.fake_lifx_network import FakeLifxNetwork, Light, announced
from tests.test_utilities.fake_mdns import Advertised, FakeMdns, resolve_only
from tests.test_utilities.fake_midi import midi_ports
from tests.test_utilities.fake_openrgb import FakeOpenRGB, ServerDevice
from tests.test_utilities.fake_udp_network import FakeUdpNetwork
from tests.test_utilities.logged import logged
from tests.test_utilities.sentences import key_of
from tests.test_utilities.waiting import until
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
GOVEE_ANSWER = (
    b'{"msg": {"cmd": "scan", "data": '
    b'{"device": "1F:80:C5:32:32:36:72:4E", "sku": "H6047"}}}'
)
# Only what LedFx reads: a name, one port that puts something out, a MAC address.
ARTNET_ANSWER = (
    b"Art-Net\0\0\x21".ljust(26, b"\0")
    + b"Truss".ljust(147, b"\0")
    + b"\x01\x80".ljust(28, b"\0")
    + bytes.fromhex("baa687c13d6f")
)
TWINKLY_ANSWER = b"\x07\x00\x00\x7fOKTwinkly_A1234B\x00"
SQUARES = (
    b'{"product_code": "TWQ064STW", "device_name": "Squares", '
    b'"number_of_led": 384, "mac": "98:f4:ab:00:00:01"}'
)
HAS_MIDI = launchpad_discovery._has_midi  # which the network fixture replaces


@dataclass
class Network:
    mdns: FakeMdns
    lifx: FakeLifxNetwork
    openrgb: FakeOpenRGB
    udp: FakeUdpNetwork


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> Network:
    """An empty network, and a computer with nothing attached."""
    lifx = FakeLifxNetwork(by_broadcast=[])
    lifx.install(monkeypatch, lifx_discovery)
    openrgb = FakeOpenRGB("127.0.0.1", 6742)
    openrgb.install(monkeypatch, openrgb_discovery)
    udp = FakeUdpNetwork()
    udp.install(
        monkeypatch,
        artnet_discovery,
        govee_discovery,
        twinkly_discovery,
        zengge_discovery,
    )
    midi_ports(monkeypatch, [])
    resolve_only(monkeypatch, {"wled-kitchen.local": "127.0.0.2"})
    monkeypatch.setattr(WLED, "get_config", AsyncMock(side_effect=AssertionError))
    monkeypatch.setattr(found_module, "runs_in_container", lambda: False)
    monkeypatch.setattr(launchpad_discovery, "_has_midi", lambda: True)
    # The others stand in for addresses in the network.
    monkeypatch.setattr(utils, "LOOPBACK", IPv4Network("127.0.0.1/32"))
    return Network(lifx.mdns, lifx, openrgb, udp)


@pytest.fixture
async def core(
    monkeypatch: pytest.MonkeyPatch, network: Network
) -> AsyncIterator[MagicMock]:
    monkeypatch.setattr(found_module, "MDNS_SEARCH_S", 0.01)
    monkeypatch.setattr(found_module, "PAUSE_BETWEEN_QUESTIONS_S", 0)
    monkeypatch.setattr(lifx_discovery, "BROADCAST_SEARCH_S", 0.05)
    async with core_with_devices(monkeypatch) as core:
        core.found = FoundList(core)  # which hears of this core's events
        yield core
        core.found.stop()
        await network.mdns.until_closed()


async def searched(core: MagicMock) -> dict[str, FoundDevice]:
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
    assert bridge == FoundDevice(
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
    assert lamp == FoundDevice(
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
    assert kitchen == FoundDevice(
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


async def test_the_hubs_hear_of_a_bridge_at_every_search(
    core: MagicMock, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also when it says the same as before: its old address may fail only now."""
    core.hubs = MagicMock()
    network.mdns.appear(BRIDGE)
    await searched(core)
    await searched(core)
    told = call("001788fffe123456", [IPv4Address("127.0.0.3")])
    assert core.hubs.bridge_announced.call_args_list == [told, told]


async def test_a_bridge_is_offered_where_no_hub_is(
    core: MagicMock, network: Network
) -> None:
    """LedFx follows its own one there, or else people have to pair again."""
    hub = HubEntry(
        id="hub_0", type="hue", name="Hall", address="127.0.0.3", port=443, login=None
    )
    core.config.hubs = [hub]
    network.mdns.appear(BRIDGE)
    assert THE_BRIDGE not in await searched(core)
    # Another bridge got the address: that is one to pair with.
    core.config.hubs = [hub.model_copy(update={"bridge_id": "001788fffe000000"})]
    assert THE_BRIDGE in await searched(core)
    moved = {"address": "127.0.0.9", "bridge_id": "001788fffe123456"}
    core.config.hubs = [hub.model_copy(update=moved)]
    assert THE_BRIDGE in await searched(core)


async def test_a_server_that_is_a_hub_is_not_offered(
    core: MagicMock, network: Network
) -> None:
    network.openrgb.devices.append(ServerDevice(0, "RAM", DeviceType.DRAM, 8))
    assert "openrgb_127.0.0.1_6742" in await searched(core)
    core.config.hubs = [
        HubEntry(
            id="hub_0",
            type="openrgb",
            name="PC",
            address="localhost",
            port=6742,
            login=None,
        )
    ]
    assert core.found.items() == []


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
def test_a_core_starts_looking_and_adds_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offline: bool
) -> None:
    """Also where LedFx 2 was to add every WLED at the start."""

    class Started(Exception):
        """Ends the start there."""

    monkeypatch.setattr(LogQueue, "install", MagicMock())
    server = MagicMock(start=AsyncMock())
    monkeypatch.setattr("ledfx.core.HttpServer", MagicMock(return_value=server))
    for name in ("init_image_cache", "register_enum_source"):
        monkeypatch.setattr(f"ledfx.core.{name}", MagicMock())
    integrations = MagicMock(activate_integrations=AsyncMock())
    monkeypatch.setattr(
        "ledfx.core.IntegrationManager", MagicMock(return_value=integrations)
    )
    monkeypatch.setattr("ledfx.core.SENDSPIN_ONLY", True)  # not this computer's audio
    start, add_wleds = MagicMock(side_effect=Started), MagicMock()
    monkeypatch.setattr(FoundList, "start", start)
    monkeypatch.setattr(WLEDDiscovery, "add_wleds", add_wleds)

    async def one_gets_a_login(devices: DeviceManager) -> None:
        core.hubs._tell()

    monkeypatch.setattr(DeviceManager, "async_initialize_devices", one_gets_a_login)
    (tmp_path / "config.json").write_text('{"scan_on_startup": true}')
    core = LedFxCore(str(tmp_path), offline_mode=offline)
    assert core.config.scan_on_startup
    try:
        with pytest.raises(Started):
            core.loop.run_until_complete(core.async_start())
        start.assert_called_once_with()  # which looks at offline_mode itself
        add_wleds.assert_not_called()
    finally:
        core.loop.run_until_complete(asyncio.sleep(0))  # what the start has begun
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

    # With two devices for it at different addresses, LedFx can't tell which one moved.
    twin = core.devices.create(
        id="twin",
        type=device.type,
        config={**device.config.as_dict(), "name": "Twin"},
        context=context_of_core(core),
    )
    twin.hardware_id = device.hardware_id
    assert core.found.get_or_raise(key).device_id == device.id
    elsewhere = {"ip_address": "127.0.0.98"}
    monkeypatch.setattr(twin, "_config", twin.config.model_copy(update=elsewhere))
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
    wled.store_hardware_id("aabbccddeeff")
    assert await searched(core) == {}
    told: list[Event] = []
    core.events.add_listener(told.append, Event.RESOURCE_CHANGED)

    core.devices.update_device_config(wled, {"ip_address": "127.0.0.77"})

    await asyncio.sleep(0.01)
    assert [item.key for item in core.found.items()] == [THE_KITCHEN]
    assert (wled.hardware_id, core.config.devices[0].hardware_id) == (None, None)
    changed = [
        (event.resource, event.id)
        for event in told
        if isinstance(event, ResourceChangedEvent)
    ]
    assert (Resource.FOUND_DEVICE, None) in changed
    assert (Resource.DEVICE, wled.id) in changed  # v2 shows its MAC address


# ---- lights that got another address ----------------------------------------


@pytest.fixture
def lost(core: MagicMock, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Device]:
    """Give LedFx a device that doesn't answer at 127.0.0.99."""

    def make(type: str = "wled", ip_address: str = "127.0.0.99") -> Device:
        config: dict[str, object] = {"ip_address": ip_address}
        if type == "lifx":
            config["serial"] = LAMP.serial
        elif type == "hue":
            config["group_name"] = "Hall"
        add_device(core, type, config)
        device = core.devices.get(f"dev-{type}")
        core.config.devices.append(
            DeviceEntry(id=device.id, type=type, config=device.config.as_dict())
        )
        if type == "wled":
            device.hardware_id = "aabbccddeeff"
            device._context.save_hardware_id(device.id, "aabbccddeeff")
        monkeypatch.setattr(device.__class__, "online", False)
        nobody_answers = AsyncMock(side_effect=WLEDNoAnswer("timed out"))
        monkeypatch.setattr(WLED, "get_config", nobody_answers)
        return device

    return make


def address_of(device: Device) -> object:
    return device.config.as_dict()["ip_address"]


async def followed(core: MagicMock) -> None:
    """Wait until LedFx has looked again for each light that moved."""
    await until(lambda: not core.found.state().searching)
    await until(lambda: not core.found._following)


@pytest.mark.parametrize(
    ("type", "service", "address"),
    [("wled", KITCHEN, "127.0.0.2"), ("lifx", announced(LAMP), "127.0.0.4")],
)
async def test_a_device_follows_its_light_to_another_address(
    core: MagicMock,
    network: Network,
    lost: Callable[..., Device],
    caplog: pytest.LogCaptureFixture,
    type: str,
    service: Advertised,
    address: str,
) -> None:
    device = lost(type)
    [stored] = core.config.devices
    hardware_id = stored.hardware_id
    told: list[Event] = []
    core.events.add_listener(told.append, Event.DEVICE_GEOMETRY_CHANGED)
    core.found.start()
    await until(lambda: core.found.state().state == "listening")
    with caplog.at_level(logging.INFO, logger="ledfx.found"):
        network.mdns.appear(service)
        await until(lambda: address_of(device) == address)
    assert stored.config["ip_address"] == address
    assert (device.hardware_id, stored.hardware_id) == (hardware_id, hardware_id)
    assert getattr(device.config, "serial", None) == stored.config.get("serial")
    await until(lambda: told)
    assert len(told) == 1
    [line] = [r for r in caplog.records if r.name == "ledfx.found"]
    assert f"My {type}" in line.getMessage() and address in line.getMessage()
    assert core.found.items() == []


@pytest.mark.parametrize("type", ["wled", "lifx"])
async def test_it_follows_a_light_that_it_does_not_notice_is_gone(
    core: MagicMock,
    network: Network,
    lost: Callable[..., Device],
    monkeypatch: pytest.MonkeyPatch,
    type: str,
) -> None:
    """LedFx only sends to some, a LIFX with an effect on it, say."""
    device = lost(type)
    monkeypatch.setattr(device.__class__, "online", True)
    network.mdns.appear(KITCHEN if type == "wled" else announced(LAMP))
    core.found.start()
    await until(lambda: address_of(device) != "127.0.0.99")


async def test_a_twin_of_a_light_that_ledfx_followed_is_not_offered(
    core: MagicMock,
    network: Network,
    lost: Callable[..., Device],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The light answers where LedFx has it now, so it didn't move again."""
    device = lost()
    network.mdns.appear(KITCHEN)
    core.found.start()
    await until(lambda: address_of(device) == "127.0.0.2")
    await followed(core)
    monkeypatch.setattr(device.__class__, "online", True)
    twin = Seen("aabbccddeeff", "Twin", "127.0.0.7", {"ip_address": "127.0.0.7"})
    core.found.note("wled", twin)
    assert core.found.items() == []


@pytest.mark.parametrize(
    ("type", "id", "answer"),
    [
        ("zengee", "dc4f22e6462e", b"127.0.0.7,DC4F22E6462E,AK001-ZJ200"),
        ("govee", "1f80c5323236724e", GOVEE_ANSWER),
        ("twinkly_squares", "98f4ab000001", TWINKLY_ANSWER),
    ],
    ids=["zengee", "govee", "twinkly_squares"],
)
@pytest.mark.parametrize(
    ("answers_at", "expected"),
    [(["127.0.0.7"], "127.0.0.7"), (["127.0.0.99", "127.0.0.7"], "127.0.0.99")],
    ids=["moved", "still there"],
)
async def test_it_follows_a_light_that_it_has_to_ask_for(
    core: MagicMock,
    network: Network,
    lost: Callable[..., Device],
    monkeypatch: pytest.MonkeyPatch,
    type: str,
    id: str,
    answer: bytes,
    answers_at: list[str],
    expected: str,
) -> None:
    device = lost(type)
    device.store_hardware_id(id)
    monkeypatch.setattr(device.__class__, "online", True)  # LedFx only sends to it
    network.udp.answers += [(answer, address) for address in answers_at]
    describe = AsyncMock(return_value=SQUARES)
    monkeypatch.setattr(twinkly_discovery, "describe", describe)
    core.found.start()
    await until(lambda: core.found._looked_for)
    await followed(core)
    assert (address_of(device), device.hardware_id) == (expected, id)


async def test_it_only_offers_the_new_address_of_an_artnet_node(
    core: MagicMock,
    network: Network,
    lost: Callable[..., Device],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Another board with the same MAC address looks like the one that LedFx has."""
    device = lost("artnet")
    device.store_hardware_id("baa687c13d6f")
    monkeypatch.setattr(device.__class__, "online", True)  # LedFx only sends to it
    network.udp.answers.append((ARTNET_ANSWER, "127.0.0.7"))
    core.found.start()
    await until(lambda: core.found._looked_for)
    await followed(core)
    assert address_of(device) == "127.0.0.99"
    [item] = core.found.items()
    assert (item.next_step, item.device_id) == ("change_address", device.id)
    assert item.address == "127.0.0.7"


RED, BLUE = "dc4f22000001", "dc4f22000002"


def bulb(mac: str, address: str) -> tuple[bytes, str]:
    return f"{address},{mac.upper()},AK001-ZJ200".encode(), address


@pytest.fixture
def red_and_blue(core: MagicMock) -> tuple[Device, Device]:
    """Two bulbs, at 127.0.0.11 and 127.0.0.12."""

    def add(name: str, address: str, mac: str) -> Device:
        config = {"name": name, "ip_address": address}
        core.config.devices.append(DeviceEntry(id=name, type="zengee", config=config))
        device: Device = core.devices.create(
            id=name, type="zengee", config=config, context=context_of_core(core)
        )
        device.store_hardware_id(mac)
        return device

    return add("red", "127.0.0.11", RED), add("blue", "127.0.0.12", BLUE)


def whose(core: MagicMock, device: Device, address: str) -> tuple[bool, bool]:
    """Whether the light there is another device's, and whether this one left."""
    asked = (device.type, device.id, device.hardware_id, address)
    return core.found.is_anothers(*asked), core.found.has_left(*asked)


async def test_two_lights_that_swap_their_addresses_are_both_followed(
    core: MagicMock, network: Network, red_and_blue: tuple[Device, Device]
) -> None:
    red, blue = red_and_blue
    network.udp.answers += [bulb(RED, "127.0.0.12"), bulb(BLUE, "127.0.0.11")]
    core.found.start()
    await until(lambda: address_of(red) == "127.0.0.12")
    await until(lambda: address_of(blue) == "127.0.0.11")
    await followed(core)
    assert (red.hardware_id, blue.hardware_id) == (RED, BLUE)
    assert whose(core, red, "127.0.0.12") == (False, False)
    assert whose(core, blue, "127.0.0.12") == (True, True)


async def test_whose_light_is_at_an_address(
    core: MagicMock, network: Network, red_and_blue: tuple[Device, Device]
) -> None:
    red, blue = red_and_blue
    network.udp.answers += [bulb(RED, "127.0.0.11"), bulb(BLUE, "127.0.0.12")]
    await searched(core)
    for device, address in ((red, "127.0.0.11"), (blue, "127.0.0.12")):
        assert whose(core, device, address) == (False, False)
    # Blue's is off, and red's gets the address.
    network.udp.answers[:] = [bulb(RED, "127.0.0.12")]
    await searched(core)
    assert whose(core, blue, "127.0.0.12") == (True, True)
    assert whose(core, red, "127.0.0.12") == (False, False)
    assert whose(core, red, "127.0.0.11") == (False, True)
    # One that LedFx doesn't have is there. It may be a replacement.
    network.udp.answers[:] = [bulb("dc4f22000003", "127.0.0.12")]
    await searched(core)
    assert whose(core, blue, "127.0.0.12") == (False, False)


async def test_nobody_knows_which_of_two_that_answer_at_one_address_is_there(
    core: MagicMock, network: Network, red_and_blue: tuple[Device, Device]
) -> None:
    _red, blue = red_and_blue
    network.udp.answers += [bulb(RED, "127.0.0.12"), bulb(BLUE, "127.0.0.12")]
    await searched(core)
    assert whose(core, blue, "127.0.0.12") == (False, False)


async def test_a_device_that_somebody_gives_another_ones_address_leaves_that_alone(
    core: MagicMock,
    red_and_blue: tuple[Device, Device],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a search: two addresses that are swapped by hand."""
    red, blue = red_and_blue
    assert whose(core, blue, "127.0.0.12") == (False, False)
    core.devices.update_device_config(red, {"ip_address": "127.0.0.12"})
    assert whose(core, blue, "127.0.0.12") == (False, False)  # red isn't used
    monkeypatch.setattr(red, "is_active", lambda: True)
    assert whose(core, blue, "127.0.0.12") == (False, True)


async def test_a_device_that_is_kept_off_a_light_does_not_use_it(
    core: MagicMock,
    network: Network,
    red_and_blue: tuple[Device, Device],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Red's light took the address of blue's: red still says goodbye to it."""
    red, blue = red_and_blue
    network.udp.answers.append(bulb(RED, "127.0.0.12"))
    await searched(core)
    core.devices.follow_to(red, "127.0.0.12")
    monkeypatch.setattr(blue, "is_active", lambda: True)
    assert whose(core, blue, "127.0.0.12") == (True, True)
    assert whose(core, red, "127.0.0.12") == (False, False)
    blue.hardware_id = None  # then blue may be a second device for it
    assert whose(core, red, "127.0.0.12") == (False, True)


async def test_a_light_that_was_added_twice_is_not_another_ones(
    core: MagicMock, network: Network, red_and_blue: tuple[Device, Device]
) -> None:
    red, second = red_and_blue
    second.store_hardware_id(RED)
    network.udp.answers.append(bulb(RED, "127.0.0.11"))
    await searched(core)
    assert whose(core, red, "127.0.0.11") == (False, False)


async def test_a_search_stops_what_sends_to_the_light_of_another_device(
    core: MagicMock,
    network: Network,
    red_and_blue: tuple[Device, Device],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    looks: list[str] = []
    for device in red_and_blue:

        def look(device: Device = device) -> None:
            looks.append(device.id)

        monkeypatch.setattr(device, "leave_anothers_light", look)
    await searched(core)
    assert looks == ["red", "blue"]


async def test_a_device_that_is_added_from_the_list_is_known_at_once(
    core: MagicMock, network: Network
) -> None:
    """Its light may move before the next search."""
    network.udp.answers.append(bulb(RED, "127.0.0.11"))
    await searched(core)
    config = {"name": "red", "ip_address": "127.0.0.11"}
    core.config.devices.append(DeviceEntry(id="red", type="zengee", config=config))
    device = core.devices.create(
        id="red", type="zengee", config=config, context=context_of_core(core)
    )
    core.events.fire_event(DeviceCreatedEvent(device.name))
    await until(lambda: device.hardware_id is not None)
    assert (device.hardware_id, core.config.devices[-1].hardware_id) == (RED, RED)


@pytest.mark.parametrize("why", ["it is silent now", "it tells LedFx itself"])
async def test_a_device_that_is_added_gets_no_id_from_the_list(
    core: MagicMock, network: Network, why: str
) -> None:
    """Something else may be there by now. And a WLED says who it is."""
    network.udp.answers.append(bulb(RED, "127.0.0.2"))
    network.mdns.appear(KITCHEN)
    await searched(core)
    network.udp.answers.clear()
    await searched(core)
    type = "zengee" if why == "it is silent now" else "wled"
    add_device(core, type, {"ip_address": "127.0.0.2"})
    device = core.devices.get(f"dev-{type}")
    core.found._on_device_created(DeviceCreatedEvent(device.name))
    assert device.hardware_id is None


async def test_lights_that_were_swapped_by_hand_stay_so(
    core: MagicMock, network: Network, red_and_blue: tuple[Device, Device]
) -> None:
    """The list has them where they were before: no id is taken from it."""
    red, blue = red_and_blue
    network.udp.answers += [bulb(RED, "127.0.0.11"), bulb(BLUE, "127.0.0.12")]
    await searched(core)
    core.devices.update_device_config(red, {"ip_address": "127.0.0.12"})
    core.devices.update_device_config(blue, {"ip_address": "127.0.0.11"})
    core.events.fire_event(DevicesUpdatedEvent(red.id))
    add_device(core, "zengee", {"ip_address": "127.0.0.12"})
    core.events.fire_event(DeviceCreatedEvent("My zengee"))
    await asyncio.sleep(0.01)
    assert (red.hardware_id, blue.hardware_id) == (None, None)
    network.udp.answers[:] = [bulb(RED, "127.0.0.12"), bulb(BLUE, "127.0.0.11")]
    await searched(core)
    assert (red.hardware_id, blue.hardware_id) == (RED, BLUE)
    assert (address_of(red), address_of(blue)) == ("127.0.0.12", "127.0.0.11")


async def test_a_wled_is_asked_itself_whose_light_it_is(
    core: MagicMock, network: Network, lost: Callable[..., Device]
) -> None:
    """What it announced can be old."""
    device = lost("wled")
    network.mdns.appear(KITCHEN)
    await searched(core)
    assert not core.found.is_anothers("wled", "another", "0011223344aa", "127.0.0.2")
    assert device.hardware_id == "aabbccddeeff"


@pytest.mark.parametrize("type", ["wled", "lifx"])
@pytest.mark.parametrize("online", [True, False])
async def test_it_stays_while_the_old_address_answers_too(
    core: MagicMock,
    network: Network,
    lost: Callable[..., Device],
    monkeypatch: pytest.MonkeyPatch,
    type: str,
    online: bool,
) -> None:
    """Its answer to a search can get lost, so LedFx asks that address by itself."""
    device = lost(type)
    monkeypatch.setattr(device.__class__, "online", online)
    if type == "wled":
        there = AsyncMock(return_value={"mac": "AABBCCDDEEFF"})
        monkeypatch.setattr(WLED, "get_config", there)
    else:
        there = AsyncMock(return_value=Light(LAMP.serial, "127.0.0.99", "Desk lamp"))
        monkeypatch.setattr(lifx_discovery, "find_by_ip", there)
    network.mdns.appear(KITCHEN if type == "wled" else announced(LAMP))
    core.found.start()
    await until(lambda: core.found._looked_for)
    await followed(core)
    assert address_of(device) == "127.0.0.99"
    # A device that is offline is listed all the same: people may know better.
    assert [item.next_step for item in core.found.items()] == (
        [] if online else ["change_address"]
    )


@pytest.mark.parametrize(
    ("answers", "stays", "questions"),
    [
        (["lost", "lost", "AABBCCDDEEFF"], True, 3),
        (["lost", "lost", "lost"], False, 3),
        (["0011223344AA"], False, 1),  # another one has the address now
    ],
)
async def test_the_old_address_is_asked_three_times_before_it_counts_as_gone(
    core: MagicMock,
    network: Network,
    lost: Callable[..., Device],
    monkeypatch: pytest.MonkeyPatch,
    answers: list[str],
    stays: bool,
    questions: int,
) -> None:
    device = lost()
    asked = AsyncMock(
        side_effect=[
            WLEDNoAnswer("timed out") if mac == "lost" else {"mac": mac}
            for mac in answers
        ]
    )
    monkeypatch.setattr(WLED, "get_config", asked)
    monkeypatch.setattr(core.devices, "follow_to", MagicMock())
    network.mdns.appear(KITCHEN)
    core.found.start()
    await until(lambda: core.found._looked_for)
    await followed(core)
    assert core.devices.follow_to.called is not stays
    assert asked.await_count == questions
    assert address_of(device) == "127.0.0.99"


@pytest.mark.parametrize("answers_the_third_search", [True, False])
async def test_a_light_that_can_not_be_asked_by_itself_is_searched_for_once_more(
    core: MagicMock,
    network: Network,
    lost: Callable[..., Device],
    monkeypatch: pytest.MonkeyPatch,
    answers_the_third_search: bool,
) -> None:
    device = lost()
    searches: list[str] = []

    async def search(ledfx: LedFxCore) -> None:
        searches.append("wled")
        addresses = ["127.0.0.2"]
        if len(searches) == 3 and answers_the_third_search:
            addresses.append("127.0.0.99")
        for address in addresses:
            ledfx.found.note(
                "wled", Seen("aabbccddeeff", "x", address, {"ip_address": address})
            )

    finder = Finder(
        kind="device",
        next_step="add",
        is_in_use=WLED_FINDER.is_in_use,
        search=search,
        is_followed=True,
    )
    monkeypatch.setattr(device.__class__, "FINDER", finder)
    core.found.start()
    await until(lambda: core.found._looked_for)
    await followed(core)
    assert len(searches) == 3
    expected = "127.0.0.99" if answers_the_third_search else "127.0.0.2"
    assert address_of(device) == expected


async def test_it_follows_none_of_two_that_answer_as_one_light(
    core: MagicMock,
    network: Network,
    lost: Callable[..., Device],
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = lost()
    twin = replace(
        KITCHEN, name="twin._wled._tcp.local.", address=IPv4Address("127.0.0.7")
    )
    network.mdns.services = {KITCHEN.name: KITCHEN, twin.name: twin}
    core.found.start()
    await until(lambda: core.found._looked_for)
    await followed(core)
    assert address_of(device) == "127.0.0.99"
    [warning] = logged(caplog, "ledfx.found")
    assert "127.0.0.2, 127.0.0.7" in warning.getMessage()
    # One of them goes. The next search finds the other alone.
    network.mdns.leave(twin.name)
    await core.found._search()
    await until(lambda: address_of(device) == "127.0.0.2")


async def test_it_follows_none_of_two_lifx_that_answer_a_broadcast_as_one(
    core: MagicMock,
    network: Network,
    lost: Callable[..., Device],
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = lost("lifx")
    twin = Light(LAMP.serial, "127.0.0.7", "Desk lamp")
    network.lifx.by_broadcast = [LAMP, twin, LAMP]
    core.found.start()
    await until(lambda: core.found._looked_for)
    await followed(core)
    assert address_of(device) == "127.0.0.99"
    [warning] = logged(caplog, "ledfx.found")
    assert "127.0.0.4, 127.0.0.7" in warning.getMessage()


async def test_it_follows_none_that_does_not_answer_when_asked_again(
    core: MagicMock, network: Network, lost: Callable[..., Device]
) -> None:
    device = lost()
    core.found.start()
    await until(lambda: core.found.state().state == "listening")
    await until(lambda: not core.found.state().searching)
    core.found.note(
        "wled",
        Seen("aabbccddeeff", "Kitchen", "127.0.0.2", {"ip_address": "127.0.0.2"}),
    )
    await followed(core)
    assert address_of(device) == "127.0.0.99"


async def test_a_name_that_somebody_typed_stays(
    core: MagicMock,
    network: Network,
    lost: Callable[..., Device],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only the look-up may have failed. The list offers the address."""
    device = lost(ip_address="lamp.test")
    monkeypatch.setattr(device.__class__, "online", True)
    network.mdns.appear(KITCHEN)
    core.found.start()
    await until(lambda: core.found._looked_for)
    await followed(core)
    assert address_of(device) == "lamp.test"
    [item] = core.found.items()
    assert (item.next_step, item.device_id) == ("change_address", device.id)


@pytest.mark.parametrize("why", ["switched off", "offline", "safe mode"])
async def test_it_follows_nothing(
    core: MagicMock, network: Network, lost: Callable[..., Device], why: str
) -> None:
    """Also not to what a search by hand finds."""
    device = lost()
    if why == "switched off":
        core.config.find_devices = False
    elif why == "offline":
        core.offline_mode = True
    else:
        core.config_store.error = "config.json is not valid JSON"
    network.mdns.appear(KITCHEN)
    core.found.start()
    await searched(core)
    await followed(core)
    assert core.found.items() != []
    assert address_of(device) == "127.0.0.99"


async def test_it_does_not_follow_a_hub(
    core: MagicMock, network: Network, lost: Callable[..., Device]
) -> None:
    """LedFx would send the login that it has for the bridge."""
    device = lost("hue")
    device.hardware_id = "001788fffe123456"
    network.mdns.appear(BRIDGE)
    core.found.start()
    await until(lambda: core.found._entries)
    await followed(core)
    assert core.found.get_or_raise(THE_BRIDGE).device_id == device.id
    assert address_of(device) == "127.0.0.99"


async def test_it_does_not_follow_a_nanoleaf(
    core: MagicMock, network: Network, lost: Callable[..., Device]
) -> None:
    """LedFx would send its login to whatever has that name there."""
    device = lost("nanoleaf")
    device.hardware_id = "Canvas ADF9"
    network.mdns.appear(
        Advertised(
            "Canvas ADF9._nanoleafapi._tcp.local.",
            "Canvas-ADF9.local.",
            IPv4Address("127.0.0.5"),
            port=16021,
        )
    )
    core.found.start()
    await until(lambda: core.found._looked_for)
    await followed(core)
    [item] = core.found.items()
    assert (item.next_step, item.device_id) == ("change_address", device.id)
    assert address_of(device) == "127.0.0.99"


async def test_it_does_not_leave_an_address_that_the_light_still_announces(
    core: MagicMock, network: Network, lost: Callable[..., Device]
) -> None:
    """One by cable and one by Wi-Fi, say. LedFx may not reach the other."""
    device = lost()
    for first, second in (("2", "99"), ("99", "2")):
        network.mdns.appear(
            replace(
                KITCHEN,
                address=IPv4Address(f"127.0.0.{first}"),
                second_address=IPv4Address(f"127.0.0.{second}"),
            )
        )
        core.found.start()
        assert await searched(core) == {}
        await followed(core)
        assert address_of(device) == "127.0.0.99"


async def test_it_does_not_choose_between_two_new_addresses(
    core: MagicMock,
    network: Network,
    lost: Callable[..., Device],
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = lost()
    network.mdns.appear(replace(KITCHEN, second_address=IPv4Address("127.0.0.7")))
    core.found.start()
    await until(lambda: core.found._looked_for)
    await followed(core)
    assert address_of(device) == "127.0.0.99"
    [warning] = logged(caplog, "ledfx.found")
    assert "127.0.0.2, 127.0.0.7" in warning.getMessage()


@pytest.fixture
async def looking(
    core: MagicMock,
    network: Network,
    lost: Callable[..., Device],
    monkeypatch: pytest.MonkeyPatch,
) -> Device:
    """A device whose light LedFx found elsewhere, and looks for once more."""
    device = lost()
    monkeypatch.setattr(found_module, "MDNS_SEARCH_S", 0.1)
    network.mdns.appear(KITCHEN)
    core.found.start()
    await until(lambda: core.found._looked_for)
    return device


async def test_an_address_that_somebody_changes_meanwhile_stays(
    core: MagicMock, looking: Device
) -> None:
    core.devices.update_device_config(looking, {"ip_address": "127.0.0.50"})
    await followed(core)
    assert address_of(looking) == "127.0.0.50"


async def test_an_address_that_somebody_gives_a_lifx_meanwhile_stays(
    core: MagicMock,
    network: Network,
    lost: Callable[..., Device],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Its serial number stays in its config, so it is still that light's device."""
    device = lost("lifx")

    async def change_it_meanwhile(ledfx: MagicMock, address: str) -> None:
        core.devices.update_device_config(device, {"ip_address": "127.0.0.50"})

    asking = replace(lifx_discovery.LIFX_FINDER, who_is_at=change_it_meanwhile)
    monkeypatch.setattr(core.found, "_finders", lambda: {"lifx": asking})
    network.mdns.appear(announced(LAMP))
    core.found.start()
    await until(lambda: core.found._looked_for)
    await followed(core)
    assert address_of(device) == "127.0.0.50"


async def test_a_stop_ends_the_second_look(core: MagicMock, looking: Device) -> None:
    [following] = core.found._following.values()
    core.events.fire_event(LedFxShutdownEvent())
    await until(following.done)
    assert following.cancelled()
    assert address_of(looking) == "127.0.0.99"


async def test_a_light_that_is_away_for_a_moment_is_asked_again_later(
    core: MagicMock,
    network: Network,
    lost: Callable[..., Device],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The operating system refuses a question at once after one without an answer."""
    device = lost()
    is_back = asyncio.Event()

    async def get_config(wled: WLED) -> dict[str, object]:
        if not is_back.is_set():
            asyncio.get_running_loop().call_later(0.05, is_back.set)
            raise WLEDNoAnswer("no route to host")
        return {"mac": "AABBCCDDEEFF"}

    monkeypatch.setattr(WLED, "get_config", get_config)
    monkeypatch.setattr(found_module, "PAUSE_BETWEEN_QUESTIONS_S", 0.1)
    network.mdns.appear(KITCHEN)
    core.found.start()
    await until(lambda: core.found._looked_for)
    await followed(core)
    assert address_of(device) == "127.0.0.99"


@pytest.mark.parametrize("says_goodbye", [True, False])
async def test_a_light_that_moves_once_more_meanwhile_is_looked_for_again(
    core: MagicMock,
    network: Network,
    lost: Callable[..., Device],
    monkeypatch: pytest.MonkeyPatch,
    says_goodbye: bool,
) -> None:
    device = lost()
    follow_to = MagicMock(wraps=core.devices.follow_to)
    monkeypatch.setattr(core.devices, "follow_to", follow_to)
    is_asked, goes_on = asyncio.Event(), asyncio.Event()

    async def get_config(wled: WLED) -> dict[str, object]:
        if wled.ip_address == "127.0.0.99":
            is_asked.set()
            await goes_on.wait()
        raise WLEDNoAnswer("timed out")

    monkeypatch.setattr(WLED, "get_config", get_config)
    network.mdns.appear(KITCHEN)
    core.found.start()
    await is_asked.wait()
    if says_goodbye:
        network.mdns.leave(KITCHEN.name)
    network.mdns.appear(replace(KITCHEN, address=IPv4Address("127.0.0.5")))
    if not says_goodbye:  # then LedFx reads the new address when it searches
        await core.found._search()
    await until(lambda: [i.address for i in core.found.items()] == ["127.0.0.5"])
    goes_on.set()
    await until(lambda: address_of(device) == "127.0.0.5")
    follow_to.assert_called_once()  # never to the address in between


async def test_the_pause_holds_up_neither_another_light_nor_the_stop(
    core: MagicMock,
    network: Network,
    macs: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kitchen = stored_wled(core, "kitchen", "127.0.0.98", "aabbccddeeff")
    hall = stored_wled(core, "hall", "127.0.0.99", "0011223344aa")
    macs["127.0.0.99"] = "0000000000AA"  # who has Hall's old address answers at once
    monkeypatch.setattr(found_module, "PAUSE_BETWEEN_QUESTIONS_S", 60)
    network.mdns.services = {KITCHEN.name: KITCHEN, HALL.name: HALL}
    core.devices.create_from_config(core.config.devices)
    core.found.start()
    await until(lambda: hall.config["ip_address"] == "127.0.0.3")
    # Hall's look can still be ending.
    await until(lambda: list(core.found._following) == [THE_KITCHEN])
    [waiting] = core.found._following.values()
    # Not a second time while it waits, also not after another search.
    await core.found._search()
    assert list(core.found._following.values()) == [waiting]
    core.events.fire_event(LedFxShutdownEvent())
    await until(waiting.done)
    assert waiting.cancelled()
    assert kitchen.config["ip_address"] == "127.0.0.98"


async def test_a_network_that_goes_meanwhile_is_no_fault(
    core: MagicMock,
    network: Network,
    lost: Callable[..., Device],
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = lost("lifx")
    network.lifx.broadcast_error = OSError("Network is unreachable")
    network.mdns.appear(announced(LAMP))
    core.found.start()
    await until(lambda: core.found._looked_for)
    await followed(core)
    assert address_of(device) == "127.0.0.99"
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []


async def test_an_address_that_ledfx_refuses_is_a_warning(
    core: MagicMock,
    network: Network,
    lost: Callable[..., Device],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = lost()
    refuse = MagicMock(side_effect=ValueError("no"))
    monkeypatch.setattr(core.devices, "update_device_config", refuse)
    network.mdns.appear(KITCHEN)
    core.found.start()
    await until(lambda: refuse.called)
    await followed(core)
    [warning] = logged(caplog, "ledfx.found")
    assert "My wled" in warning.getMessage() and "127.0.0.2" in warning.getMessage()
    assert (address_of(device), device.hardware_id) == ("127.0.0.99", "aabbccddeeff")


# ---- another light at a device's address -----------------------------------

HALL = replace(
    KITCHEN,
    name="hall._wled._tcp.local.",
    server="wled-hall.local.",
    address=IPv4Address("127.0.0.3"),
    properties={"mac": "0011223344AA"},
)


@pytest.fixture
def macs(core: MagicMock, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """The WLED that answers at each address, by its MAC address."""
    macs: dict[str, str] = {}
    # LedFx lets go of a device that no virtual uses, and there are none.
    monkeypatch.setattr(core.devices, "is_kept_dark", MagicMock(return_value=True))
    monkeypatch.setattr("ledfx.devices.output_supervisor.RETRY_DELAYS", (0.01,))

    async def get_config(wled: WLED) -> dict[str, object]:
        if wled.ip_address not in macs:
            raise WLEDNoAnswer("timed out")
        leds = {"count": 30, "rgbw": False}
        return {"name": "x", "mac": macs[wled.ip_address], "vid": 1, "leds": leds}

    monkeypatch.setattr(WLED, "get_config", get_config)
    # Nothing listens on this computer, which refuses a frame after the first.
    monkeypatch.setattr(WLEDDevice, "_make_sender", MagicMock())
    return macs


def connected(device: Device) -> bool:
    """Whether a frame goes through: after a loss, that is what counts."""
    device.flush(np.zeros((30, 3)))
    return device.online


def stored_wled(core: MagicMock, id: str, address: str, mac: str) -> DeviceEntry:
    config = {"name": id.title(), "ip_address": address, "pixel_count": 30}
    entry = DeviceEntry(id=id, type="wled", config=config, hardware_id=mac)
    core.config.devices.append(entry)
    return entry


async def test_two_wleds_that_swapped_their_addresses_are_followed(
    core: MagicMock, network: Network, macs: dict[str, str]
) -> None:
    """Their router did, after a power cut."""
    kitchen = stored_wled(core, "kitchen", "127.0.0.3", "aabbccddeeff")
    hall = stored_wled(core, "hall", "127.0.0.2", "0011223344aa")
    macs |= {"127.0.0.2": "AABBCCDDEEFF", "127.0.0.3": "0011223344AA"}
    network.mdns.services = {KITCHEN.name: KITCHEN, HALL.name: HALL}
    core.devices.create_from_config(core.config.devices)
    for device in core.devices.values():
        device.activate()
    await until(lambda: not any(d.online for d in core.devices.values()))
    trouble = core.devices.get("kitchen").trouble
    assert trouble is not None
    assert key_of(trouble.told) == "wled_is_another"
    core.found.start()
    await until(lambda: kitchen.config["ip_address"] == "127.0.0.2")
    await until(lambda: hall.config["ip_address"] == "127.0.0.3")
    await until(lambda: all(connected(d) for d in core.devices.values()))
    assert (kitchen.hardware_id, hall.hardware_id) == ("aabbccddeeff", "0011223344aa")


async def test_a_new_wled_at_the_address_of_one_that_moved_is_not_taken_for_it(
    core: MagicMock, network: Network, macs: dict[str, str]
) -> None:
    """Also when LedFx hears of the new address only as it asks."""
    kitchen = stored_wled(core, "kitchen", "127.0.0.3", "aabbccddeeff")
    macs["127.0.0.3"] = "0011223344AA"
    network.mdns.services = {KITCHEN.name: KITCHEN}
    core.devices.create_from_config(core.config.devices)
    [device] = core.devices.values()
    device.activate()
    await until(lambda: not device.online)
    assert kitchen.hardware_id == "aabbccddeeff"


@pytest.mark.parametrize("known_by", ["the device LedFx has for it", "the list"])
async def test_it_knows_another_light_without_a_search(
    core: MagicMock, network: Network, macs: dict[str, str], known_by: str
) -> None:
    """As find_devices is off."""
    core.config.find_devices = False
    kitchen = stored_wled(core, "kitchen", "127.0.0.3", "aabbccddeeff")
    macs["127.0.0.3"] = "0011223344AA"
    if known_by == "the list":
        to_add = {"ip_address": "127.0.0.2"}
        core.found.note("wled", Seen("aabbccddeeff", "x", "127.0.0.2", to_add))
    else:
        stored_wled(core, "hall", "127.0.0.50", "0011223344aa")
    core.devices.create_from_config(core.config.devices)
    device = core.devices.get("kitchen")
    device.activate()
    await until(lambda: not device.online)
    assert kitchen.hardware_id == "aabbccddeeff"


async def test_another_light_at_its_address_gets_no_frames(
    core: MagicMock,
    network: Network,
    macs: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LedFx tries again and again whether its own is back."""
    stored_wled(core, "kitchen", "127.0.0.3", "aabbccddeeff")
    stored_wled(core, "hall", "127.0.0.50", "0011223344aa")
    macs["127.0.0.3"] = "0011223344AA"
    core.devices.create_from_config(core.config.devices)
    device = core.devices.get("kitchen")
    make_sender = MagicMock(wraps=device._make_sender)
    monkeypatch.setattr(device, "_make_sender", make_sender)
    device.activate()
    await until(lambda: not device.online)
    await until(lambda: device.open_output is None)
    await asyncio.sleep(0.1)
    # The first time LedFx didn't know yet.
    make_sender.assert_called_once()

    macs["127.0.0.3"] = "AABBCCDDEEFF"
    await until(lambda: connected(device))


@pytest.mark.parametrize("find_devices", [True, False])
async def test_a_replaced_board_is_taken_with_one_line_in_the_log(
    core: MagicMock,
    network: Network,
    macs: dict[str, str],
    caplog: pytest.LogCaptureFixture,
    find_devices: bool,
) -> None:
    core.config.find_devices = find_devices
    kitchen = stored_wled(core, "kitchen", "127.0.0.3", "aabbccddeeff")
    macs["127.0.0.3"] = "0011223344AA"
    network.mdns.services = {HALL.name: HALL}
    core.devices.create_from_config(core.config.devices)
    [device] = core.devices.values()
    with caplog.at_level(logging.INFO, logger="ledfx.devices.wled"):
        device.activate()
        await until(lambda: kitchen.hardware_id == "0011223344aa")
    assert device.online
    assert len(logged(caplog, "ledfx.devices.wled", logging.INFO)) == 1


@pytest.mark.parametrize("why", [None, "switched off", "offline"])
async def test_another_mac_starts_a_search_only_when_ledfx_may_search(
    core: MagicMock,
    network: Network,
    macs: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    why: str | None,
) -> None:
    core.config.find_devices = why != "switched off"
    core.offline_mode = why == "offline"
    kitchen = stored_wled(core, "kitchen", "127.0.0.3", "aabbccddeeff")
    macs["127.0.0.3"] = "0011223344AA"
    network.mdns.services = {KITCHEN.name: KITCHEN}
    search = AsyncMock(wraps=core.mdns.search)
    monkeypatch.setattr(core.mdns, "search", search)
    core.devices.create_from_config(core.config.devices)
    [device] = core.devices.values()
    device.activate()
    if why is None:
        await until(lambda: search.await_count)
        await until(lambda: not device.online)
        assert kitchen.hardware_id == "aabbccddeeff"
    else:
        await until(lambda: kitchen.hardware_id == "0011223344aa")
        search.assert_not_called()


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
    [warning] = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert "Network is unreachable" in warning.getMessage()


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
    core: MagicMock, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    network.lifx.broadcast_error = OSError("Network is unreachable")
    core.found.start()
    await until(lambda: core.found.state().reason)
    assert core.found.state().reason == found_module.NOT_SEARCHED(types="LIFX")
    network.lifx.broadcast_error = None
    await core.found._search()
    assert core.found.state().reason is None

    ask = govee_discovery.ask_the_network
    elsewhere = AnswersGoElsewhere(
        "Searching the network", "port in use", told=NETWORK_NOT_SEARCHED
    )
    port_in_use = AsyncMock(side_effect=elsewhere)
    monkeypatch.setattr(govee_discovery, "ask_the_network", port_in_use)
    await core.found._search()
    assert core.found.state().reason == found_module.PORT_IN_USE(types="Govee")
    monkeypatch.setattr(govee_discovery, "ask_the_network", ask)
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


async def test_it_looks_at_once(core: MagicMock, network: Network) -> None:
    network.mdns.appear(KITCHEN)
    network.lifx.by_broadcast.append(LAMP)
    core.found.start()
    async with asyncio.timeout(1):
        while len(core.found.items()) < 2:
            await asyncio.sleep(0.01)


async def test_no_type_waits_for_the_search_for_another(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    both = asyncio.Barrier(2)

    async def ask_together(*_: object, **__: object) -> None:
        await both.wait()

    monkeypatch.setattr(artnet_discovery, "ask_the_network", ask_together)
    monkeypatch.setattr(twinkly_discovery, "ask_the_network", ask_together)
    async with asyncio.timeout(1):
        await core.found._search()


@pytest.mark.parametrize("connects", [True, False])
async def test_only_a_search_for_its_own_type_waits_while_a_device_connects(
    core: MagicMock,
    network: Network,
    monkeypatch: pytest.MonkeyPatch,
    connects: bool,
) -> None:
    """A Govee light sends its answer to LedFx's device to the port of the search."""
    may_end = asyncio.Event()

    async def connect(
        device: Device, destination: IPv4Address, attempt: OpenAttempt
    ) -> MagicMock:
        await may_end.wait()
        if not connects:
            raise OutputNotReady("no answer")
        return MagicMock()

    monkeypatch.setattr(Govee, "_connect_to", connect)
    add_device(core, "govee", {"ip_address": "127.0.0.9", "pixel_count": 5})
    [device] = core.devices.values()
    device.activate()

    def ports() -> list[int]:
        return [question.port for question, _ in network.udp.asked]

    searching = asyncio.create_task(core.found._search())
    await until(lambda: len(ports()) == 3)  # Art-Net, Twinkly Squares and Zengge
    await asyncio.sleep(0.02)
    assert govee_discovery.QUESTION.port not in ports()
    may_end.set()
    await searching
    assert govee_discovery.QUESTION.port in ports()
    assert device.online == connects
    await device.async_shutdown()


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
    assert core.found.state() == FoundState("failed", NETWORK_NOT_SEARCHED, False)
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
    assert told == [Resource.FOUND_DEVICE]
    core.found.ignore(THE_KITCHEN, True)
    await asyncio.sleep(0)
    assert told == [Resource.FOUND_DEVICE] * 2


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
