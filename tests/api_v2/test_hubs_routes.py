"""/api/v2/hubs over a real HubManager and DeviceManager. The bridges are fakes, at
their addresses in a fake network."""

import asyncio
import json
import socket
from collections.abc import AsyncIterator, Iterator
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, MagicMock

import pytest
from openrgb.utils import DeviceType

from ledfx import behind_hubs, openrgb_discovery
from ledfx import hubs as hubs_module
from ledfx.api.device import DeviceEndpoint
from ledfx.api.virtual import VirtualEndpoint
from ledfx.derived_changes import DerivedChanges
from ledfx.events import Event, Resource, ResourceChangedEvent
from ledfx.hue_bridge import Area, BridgeAccess, HubTrouble
from ledfx.trouble import TroubleCode
from tests.api_v2.virtuals_client import Client, core_of, expect_problem
from tests.test_hubs_are_watched import (
    BRIDGE_ID,
    CERTIFICATE,
    NEW,
    OLD,
    Bridge,
    Network,
)
from tests.test_utilities.device_core import ADDRESS_OF_HOST, core_on_a_fake_network
from tests.test_utilities.fake_openrgb import About, FakeOpenRGB, ServerDevice
from tests.test_utilities.virtuals_core import enter_safe_mode
from tests.v1_golden.harness import Step, build_app, replay

HUBS = "/api/v2/hubs"
BRIDGE = f"{HUBS}/hub_br1dge0000"
SERVER = f"{HUBS}/hub_server0000"
LOUNGE, KITCHEN, BOARD = "dev_l0unge0000", "dev_k1tchen000", "dev_b0ard00000"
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
                "login": {"username": "me", "clientkey": "k3y"},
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
    response = await client.get(f"{hub}/behind")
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
        },
        {
            "key": "area-2",
            "name": "kitchen",
            "light_count": 1,
            "led_count": 1,
            "device_id": KITCHEN,
            "used_by_another_app": False,
        },
        {
            "key": "area-3",
            "name": "Lounge",
            "light_count": 0,
            "led_count": 0,
            "device_id": None,
            "used_by_another_app": True,
        },
    ]
    assert [(a.certificate, a.username) for a in asked] == [(CERTIFICATE, "me")]
    assert "k3y" not in str(await behind(v2_client, BRIDGE))
    assert len(asked) == 2  # each time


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
    assert shown == [("Fan", 4, BOARD), ("RAM", 8, None), ("RAM", 8, None)]
    assert {d["light_count"] for d in listed} == {None}
    assert {d["used_by_another_app"] for d in listed} == {None}
    # The fan goes, and the server numbers the others anew. Another stick says the
    # same of itself as the first.
    server.devices = [ram(0, "a"), ram(1, "a"), ram(2, "b")]
    keys = [d["key"] for d in await behind(v2_client, SERVER)]
    assert [keys[0], keys[2]] == [d["key"] for d in listed[1:]]
    assert len(set(keys)) == 3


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
    response = await v2_client.get(f"{BRIDGE}/behind")
    problem = await expect_problem(response, 409, "needs-pairing")
    assert "no longer accepts LedFx" in str(problem["detail"])


async def test_who_is_silent_lists_nothing(
    v2_client: Client, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not what LedFx knew before either."""
    FakeOpenRGB("127.0.0.1", 1).install(monkeypatch, openrgb_discovery)
    network.bridges.clear()
    for hub, said in ((BRIDGE, "Nothing answers"), (SERVER, "No OpenRGB server")):
        response = await v2_client.get(f"{hub}/behind")
        problem = await expect_problem(response, 503, "unavailable")
        assert said in str(problem["detail"])


async def test_a_hub_that_changes_while_it_is_asked_lists_nothing(
    v2_client: Client, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = core_of(v2_client)
    core.virtuals.remove_device(KITCHEN)
    monkeypatch.setattr(behind_hubs, "areas_of", AsyncMock(return_value=[]))
    network.meanwhile[OLD] = lambda: give_only_device_another_bridge(core)
    await expect_problem(await v2_client.get(f"{BRIDGE}/behind"), 409, "conflict")
    network.meanwhile[ELSEWHERE] = lambda: core.hubs.remove(
        "hub_br1dge0000", with_devices=True
    )
    network.bridges[ELSEWHERE] = network.bridges[OLD]
    await expect_problem(await v2_client.get(f"{BRIDGE}/behind"), 404, "not-found")


# ---- reading ----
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
    assert "k3y" not in listed


async def test_a_hub_that_was_not_asked_yet_is_offline_without_trouble(
    v2_client: Client,
) -> None:
    shown = await answer_of(v2_client)
    assert (shown["online"], shown["trouble"]) == (False, None)


async def test_a_bridge_that_forgot_ledfx_needs_pairing(
    v2_client: Client, network: Network
) -> None:
    network.bridges[OLD].knows_login = False
    await core_of(v2_client).hubs.check_all()
    shown = await answer_of(v2_client)
    assert (shown["online"], shown["needs_pairing"]) == (False, True)
    assert "pair it again" in str(shown["trouble"])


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
    assert problem["detail"] == "Bridge or server 'hub_gh0st00000' not found"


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
    assert (there["name"], there["online"]) == ("OpenRGB server", True)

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
        {"address": "http://192.0.2.9"},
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
    assert hub.name in problem["detail"]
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


async def test_trouble_begins_anew_at_another_address(v2_client: Client) -> None:
    async def since_at(port: int) -> object:
        response = await v2_client.patch(SERVER, json={"port": port})
        return as_json((await response.json())["trouble"])["since"]

    assert await since_at(1) != await since_at(2)


async def test_a_new_address_is_stored_in_one_spelling(v2_client: Client) -> None:
    """Also when the hub has a name that no request could give it."""
    core = core_of(v2_client)
    core.hubs.get_or_raise("hub_server0000").name = "x" * 200
    changed = await v2_client.patch(SERVER, json={"address": "Tower.Test."})
    assert (await changed.json())["address"] == "tower.test"
    refused = await v2_client.patch(SERVER, json={"address": "http://tower.test"})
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
            raise HubTrouble("Nothing answers", TroubleCode.NO_ANSWER)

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
    assert "try again" in problem["detail"]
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
    assert "k3y" not in core.config.model_dump_json()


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
    await asyncio.sleep(0.01)
    assert told == [("hub_br1dge0000", "changed")]

    # As v1 does: the bridge at another address is another hub.
    changes = {"ip_address": "192.0.2.77"}
    core.devices.update_device_config(core.devices.get(KITCHEN), changes)
    await asyncio.sleep(0.01)
    (made,) = {hub.id for hub in core.config.hubs} - {
        "hub_br1dge0000",
        "hub_server0000",
    }
    assert set(told[1:]) == {("hub_br1dge0000", "changed"), (made, "changed")}

    told.clear()
    with core.hubs.dropping_those_left_empty():
        core.virtuals.remove_device(KITCHEN)
    await asyncio.sleep(0.01)
    assert told == [(made, "removed")]
    stop()
