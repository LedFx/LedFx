"""/api/v2/hubs over a real HubManager and DeviceManager. The bridges are fakes, at
their addresses in a fake network."""

import asyncio
import json
import socket
from collections.abc import AsyncIterator, Iterator
from dataclasses import replace
from datetime import UTC, datetime
from ipaddress import IPv4Address
from unittest.mock import ANY, AsyncMock, MagicMock

import pytest
from openrgb.utils import DeviceType

from ledfx import behind_hubs, openrgb_discovery
from ledfx import hubs as hubs_module
from ledfx.api.device import DeviceEndpoint
from ledfx.api.virtual import VirtualEndpoint
from ledfx.configuration.hubs import HUB_NAMES
from ledfx.configuration.migrations.hubs import give_devices_hubs
from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.models import HubEntry
from ledfx.derived_changes import DerivedChanges
from ledfx.devices import Device, SubVirtual
from ledfx.devices.openrgb import OpenRGB
from ledfx.devices.output_supervisor import OutputSupervisor
from ledfx.events import Event, Resource, ResourceChangedEvent
from ledfx.finding import Seen
from ledfx.hue_bridge import Area, BridgeAccess, HubTrouble
from ledfx.trouble import Trouble, TroubleCode
from tests.api_v2.virtuals_client import Client, core_of, expect_problem
from tests.test_hubs_are_watched import (
    BRIDGE_ID,
    CERTIFICATE,
    NEW,
    OLD,
    Bridge,
    Network,
)
from tests.test_utilities.clock import HandClock, set_wall_clock
from tests.test_utilities.device_core import ADDRESS_OF_HOST, core_on_a_fake_network
from tests.test_utilities.fake_openrgb import About, FakeOpenRGB, ServerDevice
from tests.test_utilities.logged import logged
from tests.test_utilities.virtuals_core import add_virtual, enter_safe_mode
from tests.test_utilities.waiting import until
from tests.v1_golden.harness import Step, build_app, replay

HUBS = "/api/v2/hubs"
BRIDGE = f"{HUBS}/hub_br1dge0000"
SERVER = f"{HUBS}/hub_server0000"
LOUNGE, KITCHEN, BOARD = "dev_r00m000000", "dev_k1tchen000", "dev_b0ard00000"
ELSEWHERE = "192.0.2.77"
Json = dict[str, object]


def device(device_id: str, type_id: str, hub_id: str, **config: object) -> Json:
    name = {"name": device_id.removeprefix("dev_")}
    return {"id": device_id, "type": type_id, "hub_id": hub_id, "config": name | config}


def own_virtual(device_id: str) -> Json:
    return {
        "id": device_id.replace("dev_", "vrt_"),
        "is_device": device_id,
        "config": {"name": device_id},
        "segments": [[device_id, 0, 0, False]],
    }


@pytest.fixture
def server_port() -> Iterator[int]:
    """Where an OpenRGB server listens."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        yield server.getsockname()[1]


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> Network:
    network = Network(bridges={OLD: Bridge()})
    monkeypatch.setattr(hubs_module, "identity_at", network.identity_at)
    monkeypatch.setattr(hubs_module, "takes_login", network.takes_login)
    return network


@pytest.fixture
async def v2_ledfx(
    monkeypatch: pytest.MonkeyPatch, network: Network, server_port: int
) -> AsyncIterator[MagicMock]:
    """Two areas of one Hue bridge, and a device of an OpenRGB server."""
    config: Json = {
        "hubs": [
            {
                "id": "hub_br1dge0000",
                "type": "hue",
                "name": "Upstairs",
                "address": OLD,
                "port": 443,
                "login": {"username": "me", "clientkey": "key-of-the-bridge"},
                "bridge_id": BRIDGE_ID,
                "certificate": CERTIFICATE,
            },
            {
                "id": "hub_server0000",
                "type": "openrgb",
                "name": "Tower",
                "address": "127.0.0.1",
                "port": server_port,
            },
        ],
        "devices": [
            device(LOUNGE, "hue", "hub_br1dge0000", group_name="Lounge"),
            device(KITCHEN, "hue", "hub_br1dge0000", group_name="Kitchen"),
            device(BOARD, "openrgb", "hub_server0000", openrgb_id=0, pixel_count=1),
        ],
        "virtuals": [own_virtual(id) for id in (LOUNGE, KITCHEN, BOARD)],
    }
    async with core_on_a_fake_network(monkeypatch, config) as core:
        core.derived_changes = DerivedChanges(core)
        yield core


async def answer_of(client: Client, path: str = BRIDGE) -> Json:
    response = await client.get(path)
    assert response.status == 200, await response.text()
    answer: Json = await response.json()
    return answer


def as_json(value: object) -> Json:
    assert isinstance(value, dict)
    return value


def addresses(core: MagicMock) -> dict[str, object]:
    return {device.id: device.config.ip_address for device in core.devices.values()}


# ---- what is behind one ----
async def behind(client: Client, hub: str) -> list[Json]:
    response = await client.get(f"{hub}/available-devices")
    assert response.status == 200, await response.text()
    listed: list[Json] = await response.json()
    return listed


async def test_the_areas_of_a_bridge(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the devices that LedFx has for them."""
    core = core_of(v2_client)
    entries = {entry.id: entry for entry in core.config.devices}
    # It streams to an area that has another name by now, and Kitchen has not
    # looked for its area yet.
    entries[LOUNGE].config["entertainment_id"] = "area-1"
    asked: list[BridgeAccess] = []

    async def areas_of(access: BridgeAccess, port: int) -> list[Area]:
        asked.append(access)
        return [
            Area("area-1", "Cinema", light_count=2, channel_count=6, is_active=True),
            Area("area-2", "kitchen", light_count=1, channel_count=1, is_active=False),
            Area("area-3", "Lounge", light_count=0, channel_count=0, is_active=True),
        ]

    def is_streamed_here(address: IPv4Address, area_id: str) -> bool:
        assert str(address) == OLD
        return area_id == "area-1"

    def to_add(name: str, group_name: str) -> Json:
        config = {"name": name, "group_name": group_name}
        return {"type": "hue", "hub_id": "hub_br1dge0000", "config": config}

    monkeypatch.setattr(behind_hubs, "areas_of", areas_of)
    monkeypatch.setattr(behind_hubs, "is_streamed_here", is_streamed_here)
    assert await behind(v2_client, BRIDGE) == [
        {
            "key": "area-1",
            "name": "Cinema",
            "light_count": 2,
            "led_count": 6,
            "device_id": LOUNGE,
            "used_by_another_app": False,
            "add": to_add("Cinema", "Cinema"),
            "cannot_add": None,
            "message": None,
        },
        {
            "key": "area-2",
            "name": "kitchen",
            "light_count": 1,
            "led_count": 1,
            "device_id": KITCHEN,
            "used_by_another_app": False,
            "add": to_add("kitchen", "kitchen"),
            "cannot_add": None,
            "message": None,
        },
        {
            "key": "area-3",
            "name": "Lounge",
            "light_count": 0,
            "led_count": 0,
            "device_id": None,
            "used_by_another_app": True,
            # LedFx has a device by that name, for the first one.
            "add": None,
            "cannot_add": ANY,
            "message": {"key": "hue_area_name_taken", "params": {}},
        },
    ]
    assert [(a.certificate, a.username) for a in asked] == [(CERTIFICATE, "me")]
    assert "key-of-the-bridge" not in str(await behind(v2_client, BRIDGE))
    assert len(asked) == 2  # each time


async def test_of_two_areas_with_one_name_the_first_can_be_added(
    v2_client: Client, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LedFx finds an area by its name."""

    async def areas_of(access: BridgeAccess, port: int) -> list[Area]:
        return [
            Area(key, name, light_count=1, channel_count=1, is_active=False)
            for key, name in (("a", "Room"), ("b", "room"), ("c", "Hall"))
        ]

    monkeypatch.setattr(behind_hubs, "areas_of", areas_of)
    listed = await behind(v2_client, BRIDGE)
    assert [area["cannot_add"] is None for area in listed] == [True, False, True]
    assert [area["add"] is None for area in listed] == [False, True, False]


async def test_the_devices_of_a_server(
    v2_client: Client, server_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    def ram(id: int, place: str) -> ServerDevice:
        return ServerDevice(id, "RAM", DeviceType.DRAM, 8, metadata=About("", place))

    fan = ServerDevice(0, "Fan", DeviceType.COOLER, 4, metadata=About("F1", "usb"))
    none = ServerDevice(1, "Mouse", DeviceType.MOUSE, 0)
    server = FakeOpenRGB("127.0.0.1", server_port, fan, none, ram(2, "a"), ram(3, "b"))
    server.install(monkeypatch, openrgb_discovery)
    listed = await behind(v2_client, SERVER)
    shown = [(d["name"], d["led_count"], d["device_id"]) for d in listed]
    assert shown == [("Fan", 4, BOARD), ("RAM 1", 8, None), ("RAM 2", 8, None)]
    assert {d["light_count"] for d in listed} == {None}
    assert {d["used_by_another_app"] for d in listed} == {None}
    # The fan goes, and the server numbers the others anew. Another stick says the
    # same of itself as the first.
    server.devices = [ram(0, "a"), ram(1, "a"), ram(2, "b")]
    keys = [d["key"] for d in await behind(v2_client, SERVER)]
    assert [keys[0], keys[2]] == [d["key"] for d in listed[1:]]
    assert len(set(keys)) == 3


async def test_a_device_that_the_server_numbered_anew_is_still_the_same(
    v2_client: Client, server_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    fan = ServerDevice(0, "Fan", DeviceType.COOLER, 4, metadata=About("F1", "usb"))
    lamp = ServerDevice(1, "Lamp", DeviceType.LIGHT, 1)
    server = FakeOpenRGB("127.0.0.1", server_port, fan, lamp)
    server.install(monkeypatch, openrgb_discovery)
    listed = await behind(v2_client, SERVER)
    board = core_of(v2_client).devices.get(BOARD)
    assert board is not None
    board.hardware_id = listed[0]["key"]
    server.devices = [replace(lamp, id=0), replace(fan, id=1)]
    listed = await behind(v2_client, SERVER)
    assert [(d["name"], d["device_id"]) for d in listed] == [
        ("Lamp", None),
        ("Fan", BOARD),
    ]


async def test_what_got_the_old_number_of_another_can_be_added(
    v2_client: Client, server: FakeOpenRGB
) -> None:
    """LedFx's own device follows first, though nothing uses it."""
    listed = await behind(v2_client, SERVER)
    board = core_of(v2_client).devices.get(BOARD)
    assert board is not None
    board.hardware_id = listed[0]["key"]
    fan, lamp = server.devices
    lamp = replace(lamp, id=0, name="Lamp")
    server.devices = [lamp, replace(fan, id=1)]
    listed = await behind(v2_client, SERVER)
    assert [d["device_id"] for d in listed] == [None, BOARD]
    assert board.config.openrgb_id == 0  # a GET changes nothing
    device = await added(v2_client, as_json(listed[0]["add"]))
    assert as_json(device["config"])["openrgb_id"] == 0
    assert board.config.openrgb_id == 1


async def test_what_got_the_number_of_one_that_is_gone_can_be_added(
    v2_client: Client, server: FakeOpenRGB
) -> None:
    listed = await behind(v2_client, SERVER)
    board = core_of(v2_client).devices.get(BOARD)
    assert board is not None
    board.hardware_id = listed[0]["key"]
    server.devices = [replace(server.devices[1], id=0, name="Lamp")]
    (lamp,) = await behind(v2_client, SERVER)
    device = await added(v2_client, as_json(lamp["add"]))
    numbers = [as_json(device["config"])["openrgb_id"], board.config.openrgb_id]
    assert numbers == [0, 0]
    # The number of one that is there stays taken.
    board.hardware_id = None
    response = await v2_client.post(
        DEVICES, json=as_json(lamp["add"]) | {"config": {"name": "Twin"}}
    )
    problem = await expect_problem(response, 409, "conflict")
    assert problem["message"]["key"] == "openrgb_device_added_already"


async def test_the_numbers_of_a_server_that_was_changed_meanwhile_are_not_taken(
    v2_client: Client, server: FakeOpenRGB, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = core_of(v2_client)
    lamp = as_json((await behind(v2_client, SERVER))[1]["add"])
    board = core.devices.get(BOARD)
    assert board is not None
    fan, other = server.devices
    server.devices = [other, replace(fan, id=1, name=board.name)]
    core.devices.get(BOARD).update_config({"pixel_count": fan.led_count})
    before = (board.config.openrgb_id, board.hardware_id)
    ask = behind_hubs.ask_for_devices

    async def ask_while_it_changes(address: str, port: int) -> list[object]:
        devices = await ask(address, port)
        hubs = core.config.hubs
        at = next(i for i, hub in enumerate(hubs) if hub.id == "hub_server0000")
        hubs[at] = hubs[at].model_copy(update={"address": "127.0.0.9"})
        return list(devices)

    monkeypatch.setattr(behind_hubs, "ask_for_devices", ask_while_it_changes)
    response = await v2_client.post(DEVICES, json=lamp)
    await expect_problem(response, 409, "conflict")
    assert (board.config.openrgb_id, board.hardware_id) == before


async def test_a_device_behind_another_hub_is_none_of_this_one(
    v2_client: Client, server_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each has a Lounge, and each server a device 0."""
    core = core_of(v2_client)
    for hub_id, address in (("hub_br1dge0001", NEW), ("hub_server0001", "127.0.0.1")):
        like = next(h for h in core.config.hubs if h.id == hub_id[:-1] + "0")
        other = like.model_copy(update={"id": hub_id, "address": address, "port": 1})
        core.config.hubs.insert(0, other)
    entries = {entry.id: entry for entry in core.config.devices}
    entries[LOUNGE].hub_id = "hub_br1dge0001"
    entries[BOARD].hub_id = "hub_server0001"

    async def areas_of(access: BridgeAccess, port: int) -> list[Area]:
        return [Area("area-1", "Lounge", 1, 1, is_active=False)]

    monkeypatch.setattr(behind_hubs, "areas_of", areas_of)
    fan = ServerDevice(0, "Fan", DeviceType.COOLER, 4)
    FakeOpenRGB("127.0.0.1", server_port, fan).install(monkeypatch, openrgb_discovery)
    for hub in (BRIDGE, SERVER):
        assert [d["device_id"] for d in await behind(v2_client, hub)] == [None]


async def test_a_stored_device_without_its_number_is_the_first(
    v2_client: Client, server_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As its settings say when it starts."""
    entry = core_of(v2_client).config_store.device_entry(BOARD)
    del entry.config["openrgb_id"]
    fan = ServerDevice(0, "Fan", DeviceType.COOLER, 4)
    FakeOpenRGB("127.0.0.1", server_port, fan).install(monkeypatch, openrgb_discovery)
    assert [d["device_id"] for d in await behind(v2_client, SERVER)] == [BOARD]


async def test_a_bridge_that_does_not_know_ledfx_lists_nothing(
    v2_client: Client, network: Network
) -> None:
    network.bridges[OLD].knows_login = False
    response = await v2_client.get(f"{BRIDGE}/available-devices")
    problem = await expect_problem(response, 409, "needs-pairing")
    assert problem["message"]["key"] == "hue_pairing_lost"


async def test_who_is_silent_lists_nothing(
    v2_client: Client,
    network: Network,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Not what LedFx knew before either."""
    FakeOpenRGB("127.0.0.1", 1).install(monkeypatch, openrgb_discovery)
    network.bridges.clear()
    for hub, key in (
        (BRIDGE, "address_not_answering"),
        (SERVER, "openrgb_server_not_answering"),
    ):
        response = await v2_client.get(f"{hub}/available-devices")
        problem = await expect_problem(response, 503, "unavailable")
        assert problem["message"]["key"] == key
    of_bridge, _ = logged(caplog, "ledfx.api.v2.core.problem")
    assert "Upstairs" in of_bridge.getMessage()  # the log names the hub


async def test_a_hub_that_changes_while_it_is_asked_lists_nothing(
    v2_client: Client, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = core_of(v2_client)
    core.virtuals.remove_device(KITCHEN)
    monkeypatch.setattr(behind_hubs, "areas_of", AsyncMock(return_value=[]))
    network.meanwhile[OLD] = lambda: give_only_device_another_bridge(core)
    await expect_problem(
        await v2_client.get(f"{BRIDGE}/available-devices"), 409, "conflict"
    )
    network.meanwhile[ELSEWHERE] = lambda: core.hubs.remove(
        "hub_br1dge0000", with_devices=True
    )
    network.bridges[ELSEWHERE] = network.bridges[OLD]
    await expect_problem(
        await v2_client.get(f"{BRIDGE}/available-devices"), 404, "not-found"
    )


# ---- reading ----
# ---- its devices ----
DEVICES = "/api/v2/devices"


async def added(client: Client, body: Json) -> Json:
    response = await client.post(DEVICES, json=body)
    assert response.status == 201, await response.text()
    device: Json = await response.json()
    return device


@pytest.fixture
def server(server_port: int, monkeypatch: pytest.MonkeyPatch) -> FakeOpenRGB:
    fan = ServerDevice(0, "Fan", DeviceType.COOLER, 4)
    lamp = ServerDevice(1, "Fan", DeviceType.COOLER, 8)
    server = FakeOpenRGB("127.0.0.1", server_port, fan, lamp)
    server.install(monkeypatch, openrgb_discovery)
    return server


async def test_a_device_names_its_hub_and_has_no_setting_of_it(
    v2_client: Client,
) -> None:
    for device_id, hub_id in ((LOUNGE, "hub_br1dge0000"), (BOARD, "hub_server0000")):
        device = await answer_of(v2_client, f"{DEVICES}/{device_id}")
        assert (device["hub_id"], device["secrets_set"]) == (hub_id, [])
        of_hub = {"ip_address", "port", "username", "clientkey"}
        assert not of_hub & as_json(device["config"]).keys()


async def test_what_is_behind_a_hub_can_be_added_as_it_is_listed(
    v2_client: Client,
    server: FakeOpenRGB,
    server_port: int,
    caplog: pytest.LogCaptureFixture,
) -> None:
    core = core_of(v2_client)
    hubs = list(core.config.hubs)
    _, lamp = await behind(v2_client, SERVER)
    device = await added(v2_client, as_json(lamp["add"]))
    assert (device["hub_id"], device["pixel_count"]) == ("hub_server0000", 8)
    config = core.devices.get(device["id"]).config
    assert (config.ip_address, config.port) == ("127.0.0.1", server_port)
    entry = core.config_store.device_entry(device["id"])
    assert entry.hub_id == "hub_server0000"
    assert not {"ip_address", "port"} & entry.config.keys()
    # Nobody has named another address.
    assert logged(caplog, "ledfx.configuration.models") == []
    assert core.config.hubs == hubs
    assert [d["device_id"] for d in await behind(v2_client, SERVER)] == [
        BOARD,
        device["id"],
    ]


async def test_all_that_is_behind_a_hub_can_be_added(
    v2_client: Client, server: FakeOpenRGB
) -> None:
    """Two that the server calls the same are listed with two names."""
    core_of(v2_client).virtuals.remove_device(BOARD)
    bodies = [as_json(d["add"]) for d in await behind(v2_client, SERVER)]
    names = [(await added(v2_client, body))["name"] for body in bodies]
    assert names == ["Fan 1", "Fan 2"]


@pytest.mark.parametrize(
    ("type_id", "hub_id", "error"),
    [
        ("hue", None, "hub_id_missing"),
        ("hue", "hub_n0ne000000", "hub_id_unknown"),
        ("hue", "hub_server0000", "hub_id_unknown"),  # of the other type
        ("dummy", "hub_server0000", "device_type_without_hub"),
    ],
)
async def test_a_device_needs_the_hub_that_it_is_behind(
    v2_client: Client, type_id: str, hub_id: str | None, error: str
) -> None:
    config = {"name": "New", "pixel_count": 1} if type_id == "dummy" else {}
    body = {"type": type_id, "hub_id": hub_id, "config": config}
    response = await v2_client.post(DEVICES, json=body)
    problem = await expect_problem(response, 422, "validation")
    refused = problem["errors"][0]
    assert refused["loc"] == ["body", "hub_id"]
    assert refused["type"] == error
    assert refused["params"] == ({"id": hub_id} if error == "hub_id_unknown" else {})


@pytest.mark.parametrize("method", ["POST", "PATCH"])
async def test_a_setting_of_the_hub_is_none_of_a_device(
    v2_client: Client, method: str
) -> None:
    """v2 once took them there. Who still sends one hears where it is now."""
    config = {"username": "me", "group_name": "Hall", "ip_address": NEW}
    path, body = f"{DEVICES}/{LOUNGE}", {"config": config}
    if method == "POST":
        path, body = DEVICES, {"type": "hue", "config": config}
    response = await v2_client.request(method, path, json=body)
    problem = await expect_problem(response, 422, "validation")
    assert [error["loc"][-1] for error in problem["errors"]] == [
        "ip_address",
        "username",
    ]
    assert {error["type"] for error in problem["errors"]} == {"setting_of_hub"}
    assert addresses(core_of(v2_client))[LOUNGE] == OLD


async def test_a_device_can_not_be_added_behind_a_bridge_that_forgot_ledfx(
    v2_client: Client, network: Network
) -> None:
    network.bridges[OLD].knows_login = False
    config = {"name": "Hall", "group_name": "Hall"}
    body = {"type": "hue", "hub_id": "hub_br1dge0000", "config": config}
    response = await v2_client.post(DEVICES, json=body)
    problem = await expect_problem(response, 409, "needs-pairing")
    assert problem["message"]["key"] == "hue_pairing_lost"
    del network.bridges[OLD]
    response = await v2_client.post(DEVICES, json=body)
    problem = await expect_problem(response, 503, "unavailable")
    assert problem["message"]["key"] == "address_not_answering"


async def test_a_hub_that_changes_while_a_device_is_added_gets_none(
    v2_client: Client, server: FakeOpenRGB, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The device was set up at the address that the hub had."""
    core = core_of(v2_client)
    _, lamp = await behind(v2_client, SERVER)

    async def find_sub_virtuals(self: Device) -> list[SubVirtual]:
        response = await v2_client.patch(SERVER, json={"address": "127.0.0.3"})
        assert response.status == 200, await response.text()
        return []

    monkeypatch.setattr(OpenRGB, "find_sub_virtuals", find_sub_virtuals)
    response = await v2_client.post(DEVICES, json=lamp["add"])
    await expect_problem(response, 409, "conflict")
    assert core.hubs.device_ids_behind("hub_server0000") == [BOARD]
    assert len(core.config.hubs) == 2


async def test_a_hub_that_goes_while_a_device_is_added_is_no_such_hub(
    v2_client: Client, server: FakeOpenRGB, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = core_of(v2_client)
    _, lamp = await behind(v2_client, SERVER)

    async def find_sub_virtuals(self: Device) -> list[SubVirtual]:
        response = await v2_client.delete(SERVER, params={"with_devices": "true"})
        assert response.status == 204, await response.text()
        return []

    monkeypatch.setattr(OpenRGB, "find_sub_virtuals", find_sub_virtuals)
    response = await v2_client.post(DEVICES, json=lamp["add"])
    problem = await expect_problem(response, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "hub_id"]
    assert [entry.id for entry in core.config.devices] == [LOUNGE, KITCHEN]


async def test_a_hub_that_changed_while_it_was_asked_stops_the_add_there(
    v2_client: Client, server: FakeOpenRGB, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = core_of(v2_client)
    _, lamp = await behind(v2_client, SERVER)

    async def ensure_usable(hub: HubEntry) -> None:
        core.config.hubs[1] = hub.model_copy(update={"address": "127.0.0.3"})

    monkeypatch.setattr(core.hubs, "ensure_usable", ensure_usable)
    set_up = AsyncMock()
    monkeypatch.setattr(core.devices, "add_new_device", set_up)
    response = await v2_client.post(DEVICES, json=lamp["add"])
    await expect_problem(response, 409, "conflict")
    set_up.assert_not_awaited()


async def test_a_hub_that_could_not_be_asked_is_offline_at_once(
    v2_client: Client, network: Network
) -> None:
    """Not a minute later, beside a list of its devices that says so."""
    await core_of(v2_client).hubs.check_all()
    assert (await answer_of(v2_client))["online"] is True
    del network.bridges[OLD]
    response = await v2_client.get(f"{BRIDGE}/available-devices")
    problem = await expect_problem(response, 503, "unavailable")
    hub = await answer_of(v2_client)
    assert hub["online"] is False
    assert as_json(hub["trouble"])["message"] == problem["message"]


async def test_a_hub_that_answers_again_is_online_at_once(
    v2_client: Client, server: FakeOpenRGB, server_port: int
) -> None:
    lamp = as_json((await behind(v2_client, SERVER))[1]["add"])

    async def after_a_failure() -> None:
        server.at = ("127.0.0.1", 1)
        response = await v2_client.get(f"{SERVER}/available-devices")
        await expect_problem(response, 503, "unavailable")
        assert (await answer_of(v2_client, SERVER))["online"] is False
        server.at = ("127.0.0.1", server_port)

    await after_a_failure()
    await behind(v2_client, SERVER)
    assert (await answer_of(v2_client, SERVER))["online"] is True
    await after_a_failure()
    device = await added(v2_client, lamp)
    assert (device["online"], device["trouble"]) == (True, None)


async def test_the_found_list_tells_when_a_hub_comes_or_goes(
    v2_client: Client, server_port: int
) -> None:
    core = core_of(v2_client)
    server = {"address": "127.0.0.1", "port": server_port}
    core.found.note("openrgb", Seen("pc", "OpenRGB", "127.0.0.1", server))
    told: list[int] = []

    def hear(event: Event) -> None:
        assert isinstance(event, ResourceChangedEvent)
        if event.resource is Resource.FOUND_DEVICE:
            told.append(len(core.found.items()))

    core.events.add_listener(hear, Event.RESOURCE_CHANGED)
    assert (await v2_client.delete(SERVER, params={"with_devices": "true"})).ok
    response = await v2_client.post(HUBS, json={"type": "openrgb", **server})
    assert response.status == 201, await response.text()
    await asyncio.sleep(0.01)
    assert told == [1, 0]


async def test_the_devices_of_a_hub_in_trouble_point_to_it(
    v2_client: Client, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = core_of(v2_client)
    await core.hubs.check_all()
    device = await answer_of(v2_client, f"{DEVICES}/{LOUNGE}")
    assert (device["online"], device["trouble"]) == (True, None)
    told: list[tuple[object, str | None]] = []

    def hear(event: Event) -> None:
        assert isinstance(event, ResourceChangedEvent)
        told.append((event.resource, event.id))

    core.events.add_listener(hear, Event.RESOURCE_CHANGED)
    stop = core.derived_changes.watch([Resource.DEVICE])
    del network.bridges[OLD]
    await core.hubs.check_all()
    core.derived_changes.look_at(Resource.DEVICE)
    await asyncio.sleep(0.01)
    stop()
    assert told == [(Resource.DEVICE, LOUNGE), (Resource.DEVICE, KITCHEN)]

    of_hub = as_json((await answer_of(v2_client))["trouble"])
    for device_id in (LOUNGE, KITCHEN):
        device = await answer_of(v2_client, f"{DEVICES}/{device_id}")
        assert device["online"] is False
        assert device["trouble"] == {
            "code": "hub",
            "reason": ANY,
            "message": {
                "key": "device_bridge_not_usable",
                "params": {"name": "Upstairs"},
            },
            "since": of_hub["since"],
        }
    device = await answer_of(v2_client, f"{DEVICES}/{BOARD}")
    assert (device["online"], device["trouble"]) == (True, None)

    # One that has trouble of its own points to the hub as well.
    own = Trouble("Its area is gone", datetime.now(UTC), TroubleCode.NO_ANSWER)
    monkeypatch.setattr(OutputSupervisor, "trouble", own)
    troubles = [
        as_json((await answer_of(v2_client, f"{DEVICES}/{device_id}"))["trouble"])
        for device_id in (LOUNGE, BOARD)
    ]
    assert [trouble["code"] for trouble in troubles] == ["hub", "no_answer"]


async def test_a_hub_shows_no_login(v2_client: Client) -> None:
    await core_of(v2_client).hubs.check_all()
    assert await answer_of(v2_client) == {
        "id": "hub_br1dge0000",
        "type": "hue",
        "name": "Upstairs",
        "address": OLD,
        "port": 443,
        "online": True,
        "trouble": None,
        "needs_pairing": False,
        "device_ids": [LOUNGE, KITCHEN],
    }
    listed = await (await v2_client.get(HUBS)).text()
    assert [hub["name"] for hub in json.loads(listed)] == ["Upstairs", "Tower"]
    assert "key-of-the-bridge" not in listed


async def test_a_hub_that_was_not_asked_yet_is_offline_without_trouble(
    v2_client: Client,
) -> None:
    shown = await answer_of(v2_client)
    assert (shown["online"], shown["trouble"]) == (False, None)


@pytest.mark.parametrize("type_id", ["hue", "openrgb"])
@pytest.mark.parametrize(
    ("stored", "shown"),
    [
        ("me:hunter2@gone.test", "gone.test"),
        ("http://me:hunter2@gone.test", "gone.test"),
        ("me:hun/ter2@gone.test", ""),
    ],
)
async def test_a_hub_of_an_old_config_shows_the_host_of_its_address(
    v2_client: Client, type_id: str, stored: str, shown: str
) -> None:
    core = core_of(v2_client)
    config = {"ip_address": stored, "port": 6742, "username": "a", "clientkey": "b"}
    old: Json = {"id": "old", "type": type_id, "config": config}
    hubs = give_devices_hubs({"devices": [old]}, MigrationReport())["hubs"]
    assert isinstance(hubs, list)
    hub = HubEntry.model_validate(hubs[0])
    assert hub.address == stored
    core.config.hubs.append(hub)
    await core.hubs.check_all()
    answer = await answer_of(v2_client, f"{HUBS}/{hub.id}")
    assert answer["address"] == shown
    assert as_json(answer["trouble"])["code"] == "unknown_host"
    assert "ter2" not in json.dumps(answer)


async def test_a_bridge_that_forgot_ledfx_needs_pairing(
    v2_client: Client, network: Network
) -> None:
    network.bridges[OLD].knows_login = False
    await core_of(v2_client).hubs.check_all()
    shown = await answer_of(v2_client)
    assert (shown["online"], shown["needs_pairing"]) == (False, True)
    assert as_json(shown["trouble"])["message"] == {
        "key": "hue_pairing_lost",
        "params": {},
    }


async def test_a_bridge_that_is_silent_needs_no_pairing(
    v2_client: Client, network: Network
) -> None:
    network.bridges.clear()
    await core_of(v2_client).hubs.check_all()
    shown = await answer_of(v2_client)
    assert (shown["online"], shown["needs_pairing"]) == (False, False)


@pytest.mark.parametrize("method", ["GET", "PATCH", "DELETE"])
async def test_an_unknown_hub(v2_client: Client, method: str) -> None:
    body = {"name": "New"} if method == "PATCH" else None
    response = await v2_client.request(method, f"{HUBS}/hub_gh0st00000", json=body)
    problem = await expect_problem(response, 404, "not-found")
    assert problem["message"] == {
        "key": "hub_not_found",
        "params": {"id": "hub_gh0st00000"},
    }


# ---- adding ----
async def test_a_server_is_added_whether_or_not_it_answers(
    v2_client: Client, server_port: int
) -> None:
    core = core_of(v2_client)
    core.config.hubs.pop()  # the one at this port
    body = {"type": "openrgb", "address": "127.0.0.1", "port": server_port}
    response = await v2_client.post(HUBS, json=body)
    there = await response.json()
    assert response.status == 201
    assert (there["name"], there["online"]) == (HUB_NAMES["openrgb"], True)

    body = {"type": "openrgb", "address": "127.0.0.1", "port": 1, "name": "Attic"}
    response = await v2_client.post(HUBS, json=body)
    silent = await response.json()
    assert response.status == 201
    assert (silent["name"], silent["online"]) == ("Attic", False)
    assert silent["trouble"]["code"] == "no_answer"
    assert await answer_of(v2_client, f"{HUBS}/{silent['id']}") == silent
    core.config_store.request_save.assert_called()


async def test_a_server_that_ledfx_has_is_not_added_again(
    v2_client: Client, server_port: int
) -> None:
    body = {"type": "openrgb", "address": "127.0.0.1", "port": server_port}
    response = await v2_client.post(HUBS, json=body)
    problem = await expect_problem(response, 409, "conflict")
    assert problem["in_use_by"] == {"kind": "hub", "id": "hub_server0000"}
    assert len(core_of(v2_client).config.hubs) == 2


@pytest.mark.parametrize("name", ["Tower", " tower "])
async def test_a_name_in_use_is_refused(v2_client: Client, name: str) -> None:
    body = {"type": "openrgb", "address": "192.0.2.9", "name": name}
    response = await v2_client.post(HUBS, json=body)
    await expect_problem(response, 409, "conflict")
    response = await v2_client.patch(BRIDGE, json={"name": name})
    await expect_problem(response, 409, "conflict")


@pytest.mark.parametrize(
    "changed",
    [
        {"type": "hue"},
        {"address": "http://192.0.2.9:6742"},
        {"address": ""},
        {"port": 0},
        {"name": ""},
        {"login": {"username": "x"}},
    ],
)
async def test_what_can_not_be_added(v2_client: Client, changed: Json) -> None:
    body = {"type": "openrgb", "address": "192.0.2.9", **changed}
    await expect_problem(await v2_client.post(HUBS, json=body), 422, "validation")


async def test_a_server_that_is_known_by_its_host_name_is_not_added_again(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its device has looked the name up."""
    core = core_of(v2_client)
    hub = core.config.hubs[1]
    monkeypatch.setitem(ADDRESS_OF_HOST, "pc.test", "127.0.0.9")
    core.devices.update_device_config(
        core.devices.get(BOARD), {"ip_address": "pc.test"}
    )
    await core.devices.get(BOARD).resolve_address()
    body = {"type": "openrgb", "address": "127.0.0.9", "port": hub.port}
    problem = await expect_problem(
        await v2_client.post(HUBS, json=body), 409, "conflict"
    )
    assert problem["in_use_by"] == {"kind": "hub", "id": hub.id}
    body = {**body, "port": 1 if hub.port != 1 else 2}
    assert (await v2_client.post(HUBS, json=body)).status == 201


# ---- changing ----
async def test_a_new_name_leaves_the_rest(v2_client: Client, network: Network) -> None:
    response = await v2_client.patch(BRIDGE, json={"name": "Hall"})
    changed = await response.json()
    assert (response.status, changed["name"], changed["address"]) == (200, "Hall", OLD)
    assert network.asked == []


async def test_a_bridge_moves_with_its_devices(
    v2_client: Client, network: Network
) -> None:
    network.bridges[NEW] = network.bridges.pop(OLD)
    response = await v2_client.patch(BRIDGE, json={"address": NEW})
    moved = await response.json()
    assert (response.status, moved["address"], moved["online"]) == (200, NEW, True)
    core = core_of(v2_client)
    assert addresses(core) == {LOUNGE: NEW, KITCHEN: NEW, BOARD: "127.0.0.1"}


@pytest.mark.parametrize(
    "found", [Bridge(bridge_id="001788fffe000000"), Bridge(certificate="b" * 64)]
)
async def test_another_bridge_gets_no_login_and_changes_nothing(
    v2_client: Client, network: Network, found: Bridge
) -> None:
    network.bridges[NEW] = found
    body = {"address": NEW, "name": "Hall"}
    response = await v2_client.patch(BRIDGE, json=body)
    await expect_problem(response, 409, "needs-pairing")
    hub = core_of(v2_client).config.hubs[0]
    assert (hub.name, hub.address) == ("Upstairs", OLD)
    assert network.got_login == []


async def test_a_bridge_that_was_never_reached_has_to_be_paired_elsewhere(
    v2_client: Client, network: Network
) -> None:
    network.bridges[NEW] = Bridge()
    hub = core_of(v2_client).config.hubs[0]
    hub.bridge_id = hub.certificate = None
    response = await v2_client.patch(BRIDGE, json={"address": NEW})
    await expect_problem(response, 409, "needs-pairing")
    assert network.asked == []


async def test_a_bridge_that_does_not_answer_there_stays(v2_client: Client) -> None:
    response = await v2_client.patch(BRIDGE, json={"address": NEW})
    await expect_problem(response, 503, "unavailable")
    assert core_of(v2_client).config.hubs[0].address == OLD


async def test_a_bridge_has_one_port(v2_client: Client) -> None:
    response = await v2_client.patch(BRIDGE, json={"port": 444})
    await expect_problem(response, 422, "validation")


async def test_a_server_moves_with_its_devices_whoever_is_there(
    v2_client: Client,
) -> None:
    response = await v2_client.patch(SERVER, json={"address": "127.0.0.2", "port": 1})
    moved = await response.json()
    assert (moved["address"], moved["port"]) == ("127.0.0.2", 1)
    assert as_json(moved["trouble"])["code"] == "no_answer"
    board = core_of(v2_client).devices.get(BOARD)
    assert (board.config.ip_address, board.config.port) == ("127.0.0.2", 1)


async def test_trouble_begins_anew_at_another_address(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = HandClock()
    set_wall_clock(monkeypatch, "ledfx.trouble", clock)

    async def since_at(port: int) -> object:
        response = await v2_client.patch(SERVER, json={"port": port})
        return as_json((await response.json())["trouble"])["since"]

    before = await since_at(1)
    clock.now += 1
    assert await since_at(2) != before


async def test_a_new_address_is_stored_in_one_spelling(v2_client: Client) -> None:
    """Also when the hub has a name that no request could give it."""
    core = core_of(v2_client)
    core.hubs.get_or_raise("hub_server0000").name = "x" * 200
    for typed in ("Tower.Test.", " tower.test ", "http://tower.test/"):
        changed = await v2_client.patch(SERVER, json={"address": typed})
        assert (await changed.json())["address"] == "tower.test"
    refused = await v2_client.patch(SERVER, json={"address": "tower.test:6742"})
    assert refused.status == 422


async def test_the_answer_is_about_one_address(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Somebody else changes the server again while LedFx asks the new address."""
    core = core_of(v2_client)

    async def connect(address: str, port: int) -> None:
        if address == ELSEWHERE:
            await core.hubs.change(
                "hub_server0000", name=None, address="192.0.2.78", port=port
            )
            raise HubTrouble("No answer.", TroubleCode.NO_ANSWER)

    monkeypatch.setattr(hubs_module, "_connect", connect)
    changed = await v2_client.patch(SERVER, json={"address": ELSEWHERE})
    shown = await changed.json()
    assert (shown["address"], shown["online"]) == ("192.0.2.78", True)
    assert shown == await answer_of(v2_client, SERVER)


async def test_a_server_does_not_move_to_where_another_is(v2_client: Client) -> None:
    body = {"type": "openrgb", "address": "127.0.0.1", "port": 1}
    assert (await v2_client.post(HUBS, json=body)).status == 201
    response = await v2_client.patch(SERVER, json={"port": 1})
    await expect_problem(response, 409, "conflict")


async def test_a_hub_that_is_removed_while_its_new_address_is_asked(
    v2_client: Client, network: Network
) -> None:
    network.bridges[NEW] = Bridge()

    def remove() -> None:
        del network.meanwhile[NEW]
        core_of(v2_client).hubs.remove("hub_br1dge0000", with_devices=True)

    network.meanwhile[NEW] = remove
    response = await v2_client.patch(BRIDGE, json={"address": NEW})
    await expect_problem(response, 404, "not-found")


def give_only_device_another_bridge(core: MagicMock) -> None:
    """As v1 can, for a device that is alone behind its hub: the hub keeps its id."""
    changes = {"ip_address": ELSEWHERE, "username": "you", "clientkey": "ff"}
    core.devices.update_device_config(core.devices.get(LOUNGE), changes)


async def test_a_hub_that_got_another_bridge_meanwhile_does_not_move(
    v2_client: Client, network: Network
) -> None:
    core = core_of(v2_client)
    core.virtuals.remove_device(KITCHEN)
    network.bridges[NEW] = Bridge()
    network.meanwhile[NEW] = lambda: give_only_device_another_bridge(core)
    response = await v2_client.patch(BRIDGE, json={"address": NEW, "name": "Hall"})
    problem = await expect_problem(response, 409, "conflict")
    assert problem["message"]["key"] == "hub_changed_meanwhile"
    hub = core.config.hubs[0]
    assert (hub.id, hub.name, hub.address) == ("hub_br1dge0000", "Upstairs", ELSEWHERE)
    assert (hub.login.username, hub.bridge_id) == ("you", None)
    assert addresses(core)[LOUNGE] == ELSEWHERE
    assert network.got_login == []


async def test_what_was_known_of_a_hub_ends_when_it_gets_another_bridge(
    v2_client: Client, network: Network
) -> None:
    core = core_of(v2_client)
    core.virtuals.remove_device(KITCHEN)
    await core.hubs.check_all()
    assert (await answer_of(v2_client))["online"]
    give_only_device_another_bridge(core)
    shown = await answer_of(v2_client)
    assert (shown["address"], shown["online"], shown["trouble"]) == (
        ELSEWHERE,
        False,
        None,
    )


async def test_a_stopping_ledfx_moves_no_hub(
    v2_client: Client, network: Network
) -> None:
    core = core_of(v2_client)
    network.bridges[NEW] = Bridge()

    def stop() -> None:
        core.stopping = True

    network.meanwhile[NEW] = stop
    response = await v2_client.patch(BRIDGE, json={"address": NEW})
    core.stopping = False
    await expect_problem(response, 503, "unavailable")
    assert core.config.hubs[0].address == OLD


async def test_a_config_that_was_imported_meanwhile_stays_as_it_is(
    v2_client: Client, network: Network
) -> None:
    network.bridges[NEW] = Bridge()
    core = core_of(v2_client)

    def imported() -> None:
        core.config_store.replaced = True

    network.meanwhile[NEW] = imported
    body = {"address": NEW, "name": "Hall"}
    await expect_problem(await v2_client.patch(BRIDGE, json=body), 503, "unavailable")
    hub = core.config.hubs[0]
    assert (hub.name, hub.address) == ("Upstairs", OLD)


async def test_this_computers_server_has_more_than_one_address(
    v2_client: Client, server_port: int
) -> None:
    """It is one server all the same, and can move from one to the other."""
    body = {"type": "openrgb", "address": "localhost", "port": server_port}
    await expect_problem(await v2_client.post(HUBS, json=body), 409, "conflict")
    response = await v2_client.patch(SERVER, json={"address": "localhost"})
    assert (response.status, (await response.json())["address"]) == (200, "localhost")


# ---- removing ----
async def test_a_hub_with_devices_goes_only_with_them(v2_client: Client) -> None:
    core = core_of(v2_client)
    problem = await expect_problem(await v2_client.delete(BRIDGE), 409, "conflict")
    assert problem["in_use_by"] == {"kind": "device", "id": LOUNGE}
    assert len(core.config.hubs) == 2

    response = await v2_client.delete(BRIDGE, params={"with_devices": "true"})
    assert response.status == 204
    assert [hub.name for hub in core.config.hubs] == ["Tower"]
    assert [entry.id for entry in core.config.devices] == [BOARD]
    assert list(core.devices) == [BOARD]
    assert "key-of-the-bridge" not in core.config.model_dump_json()


async def test_removal_says_what_goes_with_a_hub_and_its_devices(
    v2_client: Client,
) -> None:
    """A light on two of its devices would outlive either of them."""
    core = core_of(v2_client)
    both, across = "vrt_b0th000000", "vrt_acr0ss0000"
    for virtual_id, other in ((both, KITCHEN), (across, BOARD)):
        segments: list[list[object]] = [
            [LOUNGE, 0, 0, False],
            [other, 0, 0, False],
        ]
        add_virtual(core, virtual_id, virtual_id, segments)
    before = core.config.model_dump()
    response = await v2_client.get(f"{BRIDGE}/removal")
    assert response.status == 200, await response.text()
    removal: Json = await response.json()
    own = [device_id.replace("dev_", "vrt_") for device_id in (LOUNGE, KITCHEN)]
    assert removal["device_ids"] == [LOUNGE, KITCHEN]
    assert removal["virtual_ids"] == [*own, both]
    assert removal["shortened_virtual_ids"] == [across]
    assert core.config.model_dump() == before

    response = await v2_client.delete(BRIDGE, params={"with_devices": "true"})
    assert response.status == 204
    board = BOARD.replace("dev_", "vrt_")
    assert [entry.id for entry in core.config.virtuals] == [board, across]


async def test_a_hub_without_devices_takes_nothing_with_it(v2_client: Client) -> None:
    core_of(v2_client).virtuals.remove_device(BOARD)
    removal = await answer_of(v2_client, f"{SERVER}/removal")
    assert set(map(str, removal.values())) == {"[]"}
    await expect_problem(
        await v2_client.get(f"{HUBS}/hub_n0ne000000/removal"), 404, "not-found"
    )


async def test_a_hub_stays_without_its_last_device(v2_client: Client) -> None:
    assert (await v2_client.delete(f"/api/v2/devices/{BOARD}")).status == 204
    assert (await answer_of(v2_client, SERVER))["device_ids"] == []
    request_save = core_of(v2_client).config_store.request_save
    request_save.reset_mock()
    assert (await v2_client.delete(SERVER)).status == 204
    request_save.assert_called_once_with()


@pytest.mark.parametrize("what", ["devices/dev_b0ard00000", "virtuals/vrt_b0ard00000"])
async def test_a_hub_goes_with_its_last_device_in_v1(
    v2_ledfx: MagicMock, what: str
) -> None:
    """v1 shows no hub, so nobody could remove it there. One that was empty before
    is not v1's to remove."""
    empty = v2_ledfx.config.hubs[1].model_copy(update={"id": "hub_empty00000"})
    v2_ledfx.config.hubs.append(empty)
    app = build_app(v2_ledfx, (DeviceEndpoint, VirtualEndpoint))
    steps: list[Step] = [("DELETE", f"/api/{what}", None)]
    await replay(app, steps)
    ids = [hub.id for hub in v2_ledfx.config.hubs]
    assert ids == ["hub_br1dge0000", "hub_empty00000"]


@pytest.mark.parametrize(
    ("method", "path"), [("POST", HUBS), ("PATCH", BRIDGE), ("DELETE", BRIDGE)]
)
async def test_safe_mode_changes_no_hub(
    v2_client: Client, method: str, path: str
) -> None:
    enter_safe_mode(core_of(v2_client))
    bodies = {
        "POST": {"type": "openrgb", "address": "192.0.2.9"},
        "PATCH": {"name": "Hall"},
    }
    response = await v2_client.request(method, path, json=bodies.get(method))
    await expect_problem(response, 409, "safe-mode")


# ---- notices ----
async def test_a_change_back_is_told_of_after_an_answer_has_shown_it(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also when it comes before LedFx has looked again by itself."""
    core = core_of(v2_client)
    monkeypatch.setattr(core.derived_changes, "look_soon", lambda: None)
    told: list[tuple[str | None, str]] = []

    def hear(event: Event) -> None:
        assert isinstance(event, ResourceChangedEvent)
        if event.resource is Resource.HUB:
            told.append((event.id, event.change))

    core.events.add_listener(hear, Event.RESOURCE_CHANGED)
    stop = core.derived_changes.watch([Resource.HUB])
    for name in ("Hall", "Upstairs"):
        assert (await v2_client.patch(BRIDGE, json={"name": name})).status == 200
    body = {"type": "openrgb", "address": "127.0.0.1", "port": 1}
    made = str((await (await v2_client.post(HUBS, json=body)).json())["id"])
    assert (await v2_client.delete(f"{HUBS}/{made}")).status == 204
    core.derived_changes.look_at(Resource.HUB)
    await asyncio.sleep(0.01)
    stop()
    changed = ("hub_br1dge0000", "changed")
    assert told == [changed, changed, (made, "changed"), (made, "removed")]


async def test_a_hub_is_told_of_when_it_changes_by_itself(
    v2_client: Client, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.derived_changes.LOOK_EVERY_S", 0)
    core = core_of(v2_client)
    await core.hubs.check_all()
    told: list[tuple[str | None, str]] = []

    def hear(event: Event) -> None:
        assert isinstance(event, ResourceChangedEvent)
        if event.resource is Resource.HUB:
            told.append((event.id, event.change))

    core.events.add_listener(hear, Event.RESOURCE_CHANGED)
    stop = core.derived_changes.watch([Resource.HUB])
    await core.hubs.check_all()
    await asyncio.sleep(0.01)
    assert told == []

    network.bridges.clear()
    await core.hubs.check_all()
    await until(lambda: len(told) == 1)
    assert told == [("hub_br1dge0000", "changed")]

    # As v1 does: the bridge at another address is another hub.
    changes = {"ip_address": "192.0.2.77"}
    core.devices.update_device_config(core.devices.get(KITCHEN), changes)
    await until(lambda: len(told) == 3)
    (made,) = {hub.id for hub in core.config.hubs} - {
        "hub_br1dge0000",
        "hub_server0000",
    }
    assert set(told[1:]) == {("hub_br1dge0000", "changed"), (made, "changed")}

    told.clear()
    with core.hubs.dropping_those_left_empty():
        core.virtuals.remove_device(KITCHEN)
    await until(lambda: len(told) == 1)
    assert told == [(made, "removed")]
    stop()
