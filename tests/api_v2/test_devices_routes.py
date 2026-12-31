"""/api/v2/devices over the real DeviceManager and VirtualManager, on a fake
network (tests/test_utilities/device_core.py)."""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import NotRequired, TypedDict
from unittest.mock import ANY, AsyncMock, MagicMock, PropertyMock, patch

import pytest
import serial
from icmplib import Host

from ledfx.api.v2.models.devices import DeviceNotLoaded
from ledfx.api.v2.resource_notices import event_types_about, notices_of
from ledfx.configuration.hubs import all_settings
from ledfx.configuration.jsonshape import as_dict
from ledfx.configuration.models import DeviceEntry
from ledfx.devices import Device, DeviceManager, MatrixShape, NetworkedDevice
from ledfx.devices.addresses import LOOKUP_TIMEOUT_S
from ledfx.devices.dummy import DummyDevice
from ledfx.devices.wled import WLEDDevice
from ledfx.errors import SafeMode
from ledfx.events import Event, Resource, ResourceChangedEvent
from ledfx.ids import IdKind, is_id
from ledfx.messages import BadValue, Message
from ledfx.utils import WLED, WLEDNoAnswer
from tests.api_v2.live_client import greeted
from tests.api_v2.virtuals_client import (
    Client,
    MessageJson,
    core_of,
    expect_problem,
)
from tests.test_nanoleaf_answers import BROKEN_HTTP, CUT_OFF, panel_that_answers
from tests.test_utilities.device_core import (
    NO_PERMISSION_ADDRESS,
    STRIP_ADDRESS,
    core_on_a_fake_network,
)
from tests.test_utilities.device_output import settle
from tests.test_utilities.fake_nanoleaf import running_nanoleaf
from tests.test_utilities.logged import logged
from tests.test_utilities.virtuals_core import enter_safe_mode
from tests.test_utilities.waiting import until

D = "/api/v2/devices"
DESK = "dev_desk000000"
STRIP = "dev_str1p00000"
ATTIC = "dev_att1c00000"
GARAGE = "dev_garage0000"
TREE = "dev_tree000000"
ARCH = "dev_arch000000"
SERIAL = "dev_ser1a10000"
PANELS = "dev_pane1s0000"
GONE = "dev_gane000000"
LOST = "dev_10st000000"
BRIDGE = "dev_br1dge0000"
DESK_LIGHT = "vrt_desk000000"
STRIP_LIGHT = "vrt_str1p00000"
SHELF = "vrt_she1f00000"
EDGE = "vrt_edge000000"
NO_DEVICE = "dev_gh0st00000"

SECRET = "do-not-show"
ODD_REPLY = "device_answer_not_expected"

CONFIG: dict[str, object] = {
    "devices": [
        {
            "id": DESK,
            "type": "dummy",
            "config": {"name": "Desk", "pixel_count": 10},
        },
        {
            "id": STRIP,
            "type": "ddp",
            "config": {
                "name": "Strip",
                "ip_address": STRIP_ADDRESS,
                "pixel_count": 20,
            },
        },
        {
            "id": ATTIC,
            "type": "ddp",
            "config": {"name": "Attic", "ip_address": "gone.invalid"},
        },
        {
            "id": GARAGE,
            "type": "ddp",
            "config": {"name": "Garage", "ip_address": NO_PERMISSION_ADDRESS},
        },
        {
            "id": TREE,
            "type": "e131",
            "config": {
                "name": "Tree",
                "transmission": "multicast",
                "universe": 1,
                "pixel_count": 400,
            },
        },
        {
            "id": ARCH,
            "type": "e131",
            "config": {"name": "Arch", "transmission": "multicast", "universe": 10},
        },
        {
            "id": SERIAL,
            "type": "adalight",
            "config": {"name": "Serial", "com_port": "/dev/ttyTEST0"},
        },
        {"id": GONE, "type": "gone", "config": {"name": "Old", "x": 1}},
        {
            "id": BRIDGE,
            "type": "hue",
            "config": {
                "name": "Bridge",
                "ip_address": "127.0.0.7",
                "group_name": "Living room",
                "username": SECRET,
                "clientkey": SECRET,
            },
        },
        {
            "id": PANELS,
            "type": "nanoleaf",
            "config": {
                "name": "Panels",
                "ip_address": "127.0.0.8",
                "auth_token": SECRET,
            },
        },
    ],
    "virtuals": [
        {
            "id": DESK_LIGHT,
            "is_device": DESK,
            "config": {"name": "Desk"},
            "segments": [[DESK, 0, 4, False], [DESK, 5, 9, False]],
            "effect": {"type": "single_color", "config": {}},
        },
        {
            "id": STRIP_LIGHT,
            "is_device": STRIP,
            "config": {"name": "Strip"},
            "segments": [[STRIP, 0, 19, False]],
        },
        {
            "id": SHELF,
            "config": {"name": "Shelf"},
            "segments": [[STRIP, 0, 4, False], [DESK, 0, 4, False]],
        },
        {
            "id": EDGE,
            "config": {"name": "Edge"},
            "segments": [[STRIP, 5, 9, False]],
        },
    ],
}


class TroubleJson(TypedDict):
    message: NotRequired[MessageJson]
    code: str | None
    reason: str
    since: str


class DeviceJson(TypedDict):
    """A device as the routes show it (Device_<type> or DeviceNotLoaded)."""

    message: NotRequired[MessageJson]
    reason: NotRequired[str]
    id: str
    name: str
    type: str
    hub_id: str | None
    config: NotRequired[dict[str, object]]
    online: NotRequired[bool]
    contact: NotRequired[str]
    trouble: NotRequired[TroubleJson | None]
    address: NotRequired[str | None]
    mac_address: str | None
    pixel_count: NotRequired[int]
    rows: NotRequired[int | None]
    columns: NotRequired[int | None]
    frame_rate: NotRequired[int]
    virtual_ids: NotRequired[list[str]]
    active_virtual_ids: NotRequired[list[str]]
    own_virtual_id: NotRequired[str | None]
    secrets_set: NotRequired[list[str]]
    available: bool


@pytest.fixture
async def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    async with core_on_a_fake_network(monkeypatch, CONFIG) as core:
        yield core


async def get(client: Client, device_id: str) -> DeviceJson:
    resp = await client.get(f"{D}/{device_id}")
    assert resp.status == 200, await resp.text()
    device: DeviceJson = await resp.json()
    return device


async def add(client: Client, type_id: str, **config: object) -> DeviceJson:
    resp = await client.post(D, json={"type": type_id, "config": config})
    assert resp.status == 201, await resp.text()
    device: DeviceJson = await resp.json()
    return device


# Reading


async def test_the_list_shows_every_device_as_its_own_get_does(
    v2_client: Client,
) -> None:
    resp = await v2_client.get(D)
    assert resp.status == 200, await resp.text()
    devices: list[DeviceJson] = await resp.json()
    assert [device["id"] for device in devices] == [
        DESK,
        STRIP,
        ATTIC,
        GARAGE,
        TREE,
        ARCH,
        SERIAL,
        BRIDGE,
        PANELS,
        GONE,
    ]
    for device in devices:
        assert await get(v2_client, device["id"]) == device


async def test_a_device(v2_client: Client) -> None:
    device = await get(v2_client, DESK)
    config = device.pop("config")
    assert device == {
        "id": DESK,
        "name": "Desk",
        "type": "dummy",
        "available": True,
        "online": True,
        "contact": "unknown",
        "trouble": None,
        "address": None,
        "mac_address": None,
        "pixel_count": 10,
        "rows": None,
        "columns": None,
        "frame_rate": 60,
        # Once, though it has two segments there.
        "virtual_ids": [DESK_LIGHT, SHELF],
        "active_virtual_ids": [DESK_LIGHT],
        "own_virtual_id": DESK_LIGHT,
        "hub_id": None,
        "secrets_set": [],
    }
    assert config["name"] == "Desk"


async def test_a_light_that_can_show_fewer_frames_than_are_set(
    v2_client: Client,
) -> None:
    limit = patch.object(DummyDevice, "max_refresh_rate", PropertyMock(return_value=25))
    with limit:
        device = await get(v2_client, DESK)
    assert as_dict(device["config"])["refresh_rate"] == 60
    assert device["frame_rate"] == 24


@pytest.mark.parametrize(
    ("device_id", "address"),
    [
        (STRIP, STRIP_ADDRESS),
        (ATTIC, "gone.invalid"),
        (TREE, "universes 1-3"),
        (ARCH, "universe 10"),
        (SERIAL, "/dev/ttyTEST0"),
        (DESK, None),
    ],
)
async def test_the_address_is_for_people(
    v2_client: Client, device_id: str, address: str | None
) -> None:
    assert (await get(v2_client, device_id))["address"] == address


async def lose_the_serial_port(client: Client) -> None:
    """Have the device at SERIAL try its port, which does not open."""
    device = core_of(client).devices.get(SERIAL)
    failed = serial.SerialException(f"no port at {SECRET}")
    with patch("serial.Serial", side_effect=failed):
        resp = await client.post(f"{D}/{SERIAL}/activate")
        assert resp.status == 200, await resp.text()
        assert await device.wait_until_output_settles(5)
    device.deactivate()
    assert await device.wait_until_output_settles(5)


async def test_an_offline_device_says_why_and_since_when(v2_client: Client) -> None:
    before = datetime.now(UTC)
    await lose_the_serial_port(v2_client)
    device = await get(v2_client, SERIAL)
    trouble = device["trouble"]
    assert not device["online"] and trouble is not None
    assert trouble["message"] == {"key": "serial_port_not_opened", "params": {}}
    # Devices don't name the kind of trouble yet.
    assert trouble["code"] is None
    assert SECRET not in json.dumps(device)
    assert before <= datetime.fromisoformat(trouble["since"]) <= datetime.now(UTC)
    # The time it went offline, not the time of the request.
    assert (await get(v2_client, SERIAL))["trouble"] == trouble


async def test_a_device_never_shows_trouble_and_online_together(
    v2_client: Client,
) -> None:
    """Another thread can take it offline between two reads: the answer
    takes both from one."""
    await lose_the_serial_port(v2_client)
    with patch.object(Device, "online", PropertyMock(return_value=True)):
        device = await get(v2_client, SERIAL)
    assert device["trouble"] is not None
    assert device["online"] is False


async def test_a_device_shows_the_matrix_it_reports(v2_client: Client) -> None:
    assert (await get(v2_client, SERIAL))["rows"] is None
    assert (await get(v2_client, SERIAL))["columns"] is None
    matrix = PropertyMock(return_value=MatrixShape(rows=8, columns=32))
    with patch.object(Device, "matrix_shape", matrix):
        device = await get(v2_client, SERIAL)
    assert (device["rows"], device["columns"]) == (8, 32)


async def test_a_stored_name_that_is_no_text_is_not_shown(v2_client: Client) -> None:
    entry = core_of(v2_client).config_store.device_entry(GONE)
    entry.config["name"] = {"auth_token": SECRET}
    assert (await get(v2_client, GONE))["name"] == GONE


async def test_a_device_that_did_not_load_shows_no_settings(v2_client: Client) -> None:
    """LedFx can't know which of them are secret."""
    assert await get(v2_client, GONE) == {
        "id": GONE,
        "name": "Old",
        "type": "gone",
        "available": False,
        "hub_id": None,
        "mac_address": None,
        "reason": ANY,
        "message": {"key": "device_type_not_here", "params": {}},
    }


def test_a_device_that_did_not_load_has_the_key_of_its_reason() -> None:
    gone = DeviceEntry.model_validate({"id": GONE, "type": "gone", "config": {}})
    shown = DeviceNotLoaded.because(
        gone, Message("type_gone", "It is gone"), mac_address=None
    )
    assert shown.reason == "It is gone"
    assert shown.message is not None
    assert shown.message.key == "type_gone"


async def test_a_device_without_its_bridge_says_so(v2_client: Client) -> None:
    core = core_of(v2_client)
    lost = {"id": LOST, "type": "hue", "hub_id": "hub_gane000000", "config": {"x": 1}}
    core.config.devices.append(DeviceEntry.model_validate(lost))
    device = await get(v2_client, LOST)
    assert (device["available"], device["hub_id"]) == (False, "hub_gane000000")
    assert device["message"] == {"key": "device_hub_missing", "params": {}}


async def test_a_device_with_settings_of_no_use_says_so(v2_client: Client) -> None:
    core = core_of(v2_client)
    lost = {"id": LOST, "type": "e131", "config": {"universe": "none"}}
    core.config.devices.append(DeviceEntry.model_validate(lost))
    message = (await get(v2_client, LOST))["message"]
    assert message == {"key": "device_settings_not_usable", "params": {}}


# The MAC address

MAC = "aabbccddeeff"  # as LedFx stores it


def notices_about(client: Client, device_id: str) -> list[Event]:
    """What v2's clients hear of the device from now on."""
    heard: list[Event] = []

    def hear(event: Event) -> None:
        if any(
            notice.resource is Resource.DEVICE and notice.id == device_id
            for notice in notices_of(event)
        ):
            heard.append(event)

    for event_type in event_types_about([Resource.DEVICE]):
        core_of(client).events.add_listener(hear, event_type)
    return heard


async def test_a_wled_tells_its_mac_address_once_ledfx_has_reached_it(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    shelf = {"name": "Shelf", "ip_address": "wled.test", "pixel_count": 30}
    entry = DeviceEntry(id="dev_she1f00000", type="wled", config=shelf)
    core.config.devices.append(entry)
    core.devices.create_from_config([entry])
    heard = notices_about(v2_client, entry.id)
    assert (await get(v2_client, entry.id))["mac_address"] is None
    assert not heard

    device = core.devices.get(entry.id)
    await device.async_initialize()
    await until(lambda: any(isinstance(e, ResourceChangedEvent) for e in heard))
    assert (await get(v2_client, entry.id))["mac_address"] == "aa:bb:cc:dd:ee:ff"

    changed = {"config": {"ip_address": "silent.test"}}
    assert (await v2_client.patch(f"{D}/{entry.id}", json=changed)).status == 200
    assert (await get(v2_client, entry.id))["mac_address"] is None


async def test_a_wled_that_tells_the_same_mac_address_again_gives_no_notice(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LedFx asks a WLED every half minute while it streams, and a client reads the
    devices again at each notice."""
    core = core_of(v2_client)
    info = {"name": "Shelf", "mac": MAC, "leds": {"count": 30, "rgbw": False}}
    asked = AsyncMock(return_value=info)
    monkeypatch.setattr(WLED, "get_config", asked)
    shelf = {"name": "Shelf", "ip_address": "wled.test", "pixel_count": 30}
    entry = DeviceEntry(id="dev_she1f00000", type="wled", config=shelf)
    core.config.devices.append(entry)
    core.devices.create_from_config([entry])
    device = core.devices.get(entry.id)
    heard = notices_about(v2_client, entry.id)

    async def notices_after_asking() -> int:
        before = len(heard)
        questions = asked.await_count
        device._prepare_again()
        await device.async_initialize()
        await asyncio.sleep(0.01)  # the listeners
        assert asked.await_count == questions + 1
        return len(heard) - before

    # That it answered, and its MAC address.
    assert await notices_after_asking() == 2
    assert await notices_after_asking() == 0
    core.config.find_devices = False  # it would look for the one from before
    info["mac"] = "001122334455"  # its board was replaced
    assert await notices_after_asking() == 1
    assert await notices_after_asking() == 0
    assert (await get(v2_client, entry.id))["mac_address"] == "00:11:22:33:44:55"


async def test_each_change_of_the_mac_address_is_said_once(v2_client: Client) -> None:
    device = core_of(v2_client).devices.create(
        id="dev_she1f00000",
        type="wled",
        config={"name": "Shelf", "ip_address": "wled.test"},
        context=core_of(v2_client).devices.get(DESK)._context,
    )
    heard = notices_about(v2_client, device.id)
    for hardware_id, told in [
        (MAC, 1),
        (MAC, 1),
        ("001122334455", 2),
        (None, 3),
        ("000000000000", 3),  # a WLED that doesn't know it
    ]:
        device.store_hardware_id(hardware_id)
        await asyncio.sleep(0.01)  # the listeners
        assert len(heard) == told, hardware_id


async def test_what_other_types_are_known_by_is_no_mac_address(
    v2_client: Client,
) -> None:
    """Also where it looks like one: Art-Net nodes can share theirs, for example."""
    device = core_of(v2_client).devices.get(STRIP)
    heard = notices_about(v2_client, STRIP)
    device.store_hardware_id(MAC)
    await asyncio.sleep(0.01)  # the listeners
    assert (await get(v2_client, STRIP))["mac_address"] is None
    assert not heard


def test_only_a_wled_tells_a_mac_address(v2_ledfx: MagicMock) -> None:
    classes = v2_ledfx.devices.classes()
    telling = {type for type, cls in classes.items() if cls.mac_address_of(MAC)}
    assert telling == {"wled"}


@pytest.mark.parametrize(
    ("type_id", "hardware_id", "mac_address"),
    [
        ("wled", MAC, "aa:bb:cc:dd:ee:ff"),
        ("wled", "000000000000", None),
        ("wled", None, None),
        ("e131", MAC, None),
        ("gone", MAC, None),
    ],
)
async def test_a_device_that_did_not_load_tells_the_mac_address_too(
    v2_client: Client, type_id: str, hardware_id: str | None, mac_address: str | None
) -> None:
    lost = DeviceEntry(id=LOST, type=type_id, config={}, hardware_id=hardware_id)
    core_of(v2_client).config.devices.append(lost)
    device = await get(v2_client, LOST)
    assert (device["available"], device["mac_address"]) == (False, mac_address)


# Secrets


@pytest.mark.parametrize(
    ("device_id", "names"),
    # The login of a bridge is its hub's.
    [(BRIDGE, []), (PANELS, ["auth_token"]), (DESK, [])],
)
async def test_answers_name_the_secrets_and_never_show_them(
    v2_client: Client, device_id: str, names: list[str]
) -> None:
    device = await get(v2_client, device_id)
    assert device["secrets_set"] == names
    assert not set(names) & set(device["config"])


async def test_no_answer_holds_a_secret(v2_client: Client) -> None:
    answers = [await v2_client.get(D)]
    for device_id in (BRIDGE, PANELS):
        path = f"{D}/{device_id}"
        change = {"config": {"center_offset": 1}}
        answers += [
            await v2_client.get(path),
            await v2_client.patch(path, json=change),
            await v2_client.patch(path, json={"config": {"nosuch": SECRET}}),
            await v2_client.get(f"{path}/removal"),
        ]
    for answer in answers:
        assert SECRET not in await answer.text()


async def test_a_secret_is_kept_until_it_is_sent(v2_client: Client) -> None:
    device_id, name = PANELS, "auth_token"

    def stored() -> object:
        core = core_of(v2_client)
        settings = all_settings(core.config_store.device_entry(device_id), core.config)
        assert settings is not None
        return settings.get(name)

    async def change(config: dict[str, object]) -> DeviceJson:
        resp = await v2_client.patch(f"{D}/{device_id}", json={"config": config})
        assert resp.status == 200, await resp.text()
        device: DeviceJson = await resp.json()
        assert name not in device["config"]
        return device

    assert name in (await change({"center_offset": 1}))["secrets_set"]
    assert stored() == SECRET
    assert name in (await change({name: "another"}))["secrets_set"]
    assert stored() == "another"
    for empty in ("", None):
        await change({name: "another"})
        assert name not in (await change({name: empty}))["secrets_set"]
        assert not stored()


async def test_a_device_with_a_new_address_keeps_its_secrets(v2_client: Client) -> None:
    """The router gave it one: it must not need pairing again."""
    resp = await v2_client.patch(
        f"{D}/{PANELS}", json={"config": {"ip_address": "127.0.0.9"}}
    )
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["secrets_set"] == ["auth_token"]


async def test_what_ledfx_found_out_itself_is_not_a_setting(
    v2_client: Client,
) -> None:
    """A WLED's LED count is the device's pixel_count, and not in config."""
    kitchen = await add(v2_client, "wled", ip_address="wled.test")
    assert kitchen["pixel_count"] == 30
    assert "pixel_count" not in kitchen["config"]
    resp = await v2_client.patch(
        f"{D}/{kitchen['id']}", json={"config": {"pixel_count": 5}}
    )
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "config", "pixel_count"]


# Adding


async def test_add_answers_with_the_device_and_its_virtual(v2_client: Client) -> None:
    core = core_of(v2_client)
    resp = await v2_client.post(
        D, json={"type": "dummy", "config": {"name": "Lamp", "pixel_count": 5}}
    )
    assert resp.status == 201, await resp.text()
    lamp: DeviceJson = await resp.json()
    assert is_id(IdKind.DEVICE, lamp["id"])
    assert resp.headers["Location"] == f"{D}/{lamp['id']}"
    assert await get(v2_client, lamp["id"]) == lamp
    own_virtual = core.virtuals.own_virtual(lamp["id"])
    assert own_virtual is not None
    assert lamp["own_virtual_id"] == own_virtual.id
    core.config_store.request_save.assert_called()


async def test_a_wled_needs_its_address_only(v2_client: Client) -> None:
    kitchen = await add(v2_client, "wled", ip_address="wled.test")
    assert (kitchen["name"], kitchen["address"]) == ("Kitchen", "wled.test")


async def test_an_unused_device_says_whether_it_answered(
    v2_client: Client, v2_ledfx: MagicMock
) -> None:
    """online stays as it was: nothing is wrong while nobody uses it."""
    kitchen = await add(v2_client, "wled", ip_address="wled.test")
    assert (kitchen["online"], kitchen["contact"]) == (True, "answered")
    device: WLEDDevice = v2_ledfx.devices.get_or_raise(kitchen["id"])
    assert not device.is_being_added
    device.deactivate()
    await settle(device)
    device._prepare_again()
    with patch.object(WLED, "get_config", AsyncMock(side_effect=WLEDNoAnswer("off"))):
        await device.async_initialize()  # as when LedFx starts
    kitchen = await get(v2_client, kitchen["id"])
    assert (kitchen["online"], kitchen["contact"]) == (True, "no_answer")


@pytest.mark.parametrize(
    ("body", "loc"),
    [
        ({"type": "nosuch", "config": {}}, ["body", "type"]),
        ({"type": "gone", "config": {}}, ["body", "type"]),
        ({"type": "dummy"}, ["body", "config"]),
        ({"type": "dummy", "config": {"pixel_count": 5}}, ["body", "config", "name"]),
        (
            {"type": "dummy", "config": {"name": " ", "pixel_count": 5}},
            ["body", "config", "name"],
        ),
        (
            {"type": "dummy", "config": {"name": "New", "pixel_count": "5"}},
            ["body", "config", "pixel_count"],
        ),
        (
            {"type": "dummy", "config": {"name": "New", "pixel_count": 10**9}},
            ["body", "config", "pixel_count"],
        ),
        (
            {"type": "dummy", "config": {"name": "New", "nosuch": 1}},
            ["body", "config", "nosuch"],
        ),
        (
            {"type": "ddp", "config": {"name": "New", "pixel_count": 5}},
            ["body", "config", "ip_address"],
        ),
        (
            {"type": "ddp", "config": {"name": "New", "ip_address": "::1"}},
            ["body", "config", "ip_address"],
        ),
        # Nobody knows the host.
        (
            {
                "type": "ddp",
                "config": {
                    "name": "New",
                    "ip_address": "gone.invalid",
                    "pixel_count": 5,
                },
            },
            ["body", "config", "ip_address"],
        ),
        ({"type": "wled", "config": {}}, ["body", "config", "ip_address"]),
        # Something else answers there.
        (
            {"type": "wled", "config": {"ip_address": "printer.test"}},
            ["body", "config", "ip_address"],
        ),
        # Unicast, the default, needs an address.
        (
            {"type": "e131", "config": {"name": "New"}},
            ["body", "config", "ip_address"],
        ),
        (
            {"type": "e131", "config": {"name": "New", "ip_address": None}},
            ["body", "config", "ip_address"],
        ),
        (
            {"type": "e131", "config": {"name": "New", "ip_address": ""}},
            ["body", "config", "ip_address"],
        ),
        # Only multicast sends to this one.
        (
            {
                "type": "e131",
                "config": {
                    "name": "New",
                    "ip_address": "239.255.0.1",
                    "pixel_count": 5,
                },
            },
            ["body", "config", "ip_address"],
        ),
        # The universes end at 63999: a rule between two settings.
        (
            {
                "type": "e131",
                "config": {
                    "name": "New",
                    "transmission": "multicast",
                    "universe": 63999,
                    "pixel_count": 400,
                },
            },
            ["body", "config"],
        ),
        # The default format has no white. DRGBW has, for 364 LEDs at most.
        (
            {
                "type": "udp",
                "config": {
                    "name": "New",
                    "ip_address": "127.0.0.9",
                    "pixel_count": 5,
                    "white_mode": "Accurate",
                },
            },
            ["body", "config", "white_mode"],
        ),
        (
            {
                "type": "udp",
                "config": {
                    "name": "New",
                    "ip_address": "127.0.0.9",
                    "pixel_count": 365,
                    "udp_packet_type": "DRGBW",
                    "white_mode": "Accurate",
                },
            },
            ["body", "config", "white_mode"],
        ),
        # 256 is no value of a channel. Left out, it would move all colors.
        (
            {
                "type": "e131",
                "config": {
                    "name": "New",
                    "transmission": "multicast",
                    "universe": 99,
                    "pixel_count": 5,
                    "pre_amble": "255, 256, 7",
                },
            },
            ["body", "config", "pre_amble"],
        ),
        (
            {"type": "adalight", "config": {"name": "New", "com_port": "nosuch"}},
            ["body", "config", "com_port"],
        ),
    ],
)
async def test_add_refuses_a_bad_body(
    v2_client: Client, body: dict[str, object], loc: list[str]
) -> None:
    core = core_of(v2_client)
    before = core.config.model_dump()
    problem = await expect_problem(
        await v2_client.post(D, json=body), 422, "validation"
    )
    assert problem["errors"][0]["loc"] == loc
    assert core.config.model_dump() == before


@pytest.mark.parametrize("address", [{}, {"ip_address": None}, {"ip_address": ""}])
async def test_a_missing_address_is_told_with_the_other_mistakes(
    v2_client: Client, address: dict[str, object]
) -> None:
    config = {"name": "New", "pixel_count": 0, **address}
    resp = await v2_client.post(D, json={"type": "e131", "config": config})
    problem = await expect_problem(resp, 422, "validation")
    told = {error["loc"][-1]: error for error in problem["errors"]}
    assert set(told) == {"ip_address", "pixel_count"}
    assert told["ip_address"]["type"] == "e131_address_missing"


async def test_a_govee_is_not_added_without_its_number_of_segments(
    v2_client: Client,
) -> None:
    """It doesn't tell the number, and its default of 1 is hardly ever right."""
    core = core_of(v2_client)
    before = core.config.model_dump()
    config = {"name": "New", "ip_address": "127.0.0.9"}
    resp = await v2_client.post(D, json={"type": "govee", "config": config})
    problem = await expect_problem(resp, 422, "validation")
    [error] = problem["errors"]
    assert (error["loc"], error["type"]) == (
        ["body", "config", "pixel_count"],
        "missing",
    )
    resp = await v2_client.post(D, json={"type": "govee", "config": {"name": "New"}})
    problem = await expect_problem(resp, 422, "validation")
    told = {(error["loc"][-1], error["type"]) for error in problem["errors"]}
    assert told == {("ip_address", "missing"), ("pixel_count", "missing")}
    assert core.config.model_dump() == before


@pytest.mark.parametrize(
    ("type_id", "config"),
    [
        ("dummy", {}),
        ("ddp", {"ip_address": "127.0.0.9"}),
        ("udp", {"ip_address": "127.0.0.9"}),
        ("open_pixel_control", {"ip_address": "127.0.0.9"}),
        ("e131", {"ip_address": "127.0.0.9", "universe": 99}),
        ("artnet", {"ip_address": "127.0.0.9"}),
    ],
)
async def test_a_device_is_not_added_without_the_number_of_leds_it_does_not_tell(
    v2_client: Client, type_id: str, config: dict[str, object]
) -> None:
    config = {"name": "New", **config}
    resp = await v2_client.post(D, json={"type": type_id, "config": config})
    problem = await expect_problem(resp, 422, "validation")
    [error] = problem["errors"]
    assert (error["loc"], error["type"]) == (
        ["body", "config", "pixel_count"],
        "missing",
    )

    config["pixel_count"] = 1
    resp = await v2_client.post(D, json={"type": type_id, "config": config})
    assert resp.status == 201, await resp.text()


@pytest.mark.parametrize("typed", [" 127.0.0.9 ", "http://127.0.0.9/"])
async def test_an_address_is_taken_as_people_copy_it(
    v2_client: Client, typed: str
) -> None:
    config = {"name": "New", "ip_address": typed, "pixel_count": 5}
    resp = await v2_client.post(D, json={"type": "ddp", "config": config})
    assert resp.status == 201, await resp.text()
    assert (await resp.json())["config"]["ip_address"] == "127.0.0.9"
    resp = await v2_client.patch(
        f"{D}/{STRIP}", json={"config": {"ip_address": typed.replace(".9", ".10")}}
    )
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["config"]["ip_address"] == "127.0.0.10"


@pytest.mark.parametrize("login", ["me:s3cret", "s3cret"])
async def test_a_refused_address_has_no_login_in_the_answer(
    v2_client: Client, login: str
) -> None:
    config = {"name": "New", "ip_address": f"http://{login}@127.0.0.9/"}
    resp = await v2_client.post(D, json={"type": "ddp", "config": config})
    await expect_problem(resp, 422, "validation")
    assert "s3cret" not in await resp.text()


@pytest.mark.parametrize("address", [{}, {"ip_address": None}, {"ip_address": ""}])
async def test_multicast_needs_no_address(
    v2_client: Client, address: dict[str, object]
) -> None:
    config = {
        "name": "New",
        "transmission": "multicast",
        "universe": 99,
        "pixel_count": 5,
        **address,
    }
    resp = await v2_client.post(D, json={"type": "e131", "config": config})
    assert resp.status == 201, await resp.text()
    assert (await resp.json())["config"]["ip_address"] is None


@pytest.mark.parametrize(
    ("type_id", "config", "holder", "holder_id", "key"),
    [
        (
            "ddp",
            {"name": "New", "ip_address": STRIP_ADDRESS},
            "Strip",
            STRIP,
            "ddp_destination_taken",
        ),
        (
            "e131",
            {"name": "New", "transmission": "multicast", "universe": 3},
            "Tree",
            TREE,
            "universe_channels_taken_in",
        ),
        ("dummy", {"name": "strip"}, "Strip", STRIP, "device_name_taken"),
        # A virtual's name.
        ("dummy", {"name": "Shelf"}, "Shelf", SHELF, "light_name_taken"),
    ],
)
async def test_what_another_has_is_a_conflict_that_names_it(
    v2_client: Client,
    type_id: str,
    config: dict[str, object],
    holder: str,
    holder_id: str,
    key: str,
) -> None:
    core = core_of(v2_client)
    before = core.config.model_dump()
    config = {**config, "pixel_count": 5}
    resp = await v2_client.post(D, json={"type": type_id, "config": config})
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["message"]["key"] == key
    assert problem["message"]["params"]["name"] == holder
    kind = "virtual" if holder_id == SHELF else "device"
    assert problem["in_use_by"] == {"kind": kind, "id": holder_id}
    assert core.config.model_dump() == before


async def test_a_device_that_does_not_answer_is_a_503(v2_client: Client) -> None:
    resp = await v2_client.post(
        D, json={"type": "wled", "config": {"ip_address": "silent.test"}}
    )
    problem = await expect_problem(resp, 503, "unavailable")
    assert problem["message"] == {
        "key": "address_not_answering",
        "params": {"address": "silent.test"},
    }


def _caused_by(cause: Exception, error: Exception) -> Exception:
    error.__cause__ = cause
    return error


@pytest.mark.parametrize(
    ("raised", "key"),
    [
        (BadValue(Message("hue_too_old", "Update it."), v1_text="Old"), "hue_too_old"),
        (ValueError("Seven is odd"), ODD_REPLY),
        # A library's error can quote the URL, and with it a token.
        (
            ConnectionError(f"/api/{SECRET}"),
            ODD_REPLY,
        ),
        # As LedFx's own error does, if it passes that text on.
        (
            _caused_by(ConnectionError(), ValueError(f"no reply from /api/{SECRET}")),
            ODD_REPLY,
        ),
    ],
)
async def test_a_device_that_can_not_be_set_up_now_is_a_503(
    v2_client: Client,
    caplog: pytest.LogCaptureFixture,
    raised: Exception,
    key: str,
) -> None:
    """The detail tells the user what to do. Nothing is left behind, and the log
    has one line without a traceback."""
    before = core_of(v2_client).config.model_dump()
    with patch.object(DummyDevice, "find_sub_virtuals", AsyncMock(side_effect=raised)):
        resp = await v2_client.post(
            D, json={"type": "dummy", "config": {"name": "Lamp", "pixel_count": 5}}
        )
    problem = await expect_problem(resp, 503, "unavailable")
    assert problem["message"]["key"] == key
    assert core_of(v2_client).config.model_dump() == before
    (line,) = [r for r in caplog.records if r.name == "ledfx.api.v2.core.problem"]
    assert (line.levelname, line.exc_info) == ("WARNING", None)
    assert problem["detail"] in line.getMessage()
    assert SECRET not in caplog.text


async def test_a_new_device_has_its_own_virtual(v2_client: Client) -> None:
    """It is listed at once, though it isn't active yet."""
    config = {"name": "Lamp", "pixel_count": 5}
    resp = await v2_client.post(D, json={"type": "dummy", "config": config})
    device: DeviceJson = await resp.json()
    assert device["virtual_ids"] == [device["own_virtual_id"]]
    assert device["active_virtual_ids"] == []


async def test_a_nanoleaf_is_paired_when_it_is_added(v2_client: Client) -> None:
    async with running_nanoleaf() as panel:
        body = {
            "type": "nanoleaf",
            "config": {"name": "Wall", "ip_address": "127.0.0.1", "port": panel.port},
        }
        before = core_of(v2_client).config.model_dump()
        panel.pairing = False
        resp = await v2_client.post(D, json=body)
        problem = await expect_problem(resp, 409, "needs-pairing")
        assert problem["message"]["key"] == "nanoleaf_button_not_pressed"
        assert core_of(v2_client).config.model_dump() == before

        panel.pairing = True
        resp = await v2_client.post(D, json=body)
        assert resp.status == 201, await resp.text()
        device: DeviceJson = await resp.json()
        assert device["secrets_set"] == ["auth_token"]
        assert "auth_token" not in device["config"]
        assert device["pixel_count"] == panel.led_count
        resp = await v2_client.delete(f"{D}/{device['id']}")
        assert resp.status == 204


@pytest.mark.parametrize("answer", [BROKEN_HTTP, CUT_OFF], ids=["not HTTP", "cut off"])
async def test_a_broken_answer_of_a_nanoleaf_is_a_503(
    v2_client: Client, answer: bytes
) -> None:
    async with panel_that_answers(answer) as port:
        config = {"name": "Wall", "ip_address": "127.0.0.1", "port": port}
        resp = await v2_client.post(D, json={"type": "nanoleaf", "config": config})
    problem = await expect_problem(resp, 503, "unavailable")
    assert problem["message"]["key"] == ODD_REPLY
    assert "s3cret" not in problem["detail"]


async def test_a_nanoleaf_that_refuses_its_token(v2_client: Client) -> None:
    async with running_nanoleaf() as panel:
        config = {
            "name": "Wall",
            "ip_address": "127.0.0.1",
            "port": panel.port,
            "auth_token": SECRET,
        }
        resp = await v2_client.post(D, json={"type": "nanoleaf", "config": config})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "config", "auth_token"]
    assert SECRET not in json.dumps(problem)


@pytest.mark.parametrize("info", [{}, {"model": "NL29", "panelLayout": 5}])
async def test_an_odd_reply_of_a_nanoleaf_is_a_503(
    v2_client: Client, info: dict[str, object]
) -> None:
    async with running_nanoleaf(info) as panel:
        config = {"name": "Wall", "ip_address": "127.0.0.1", "port": panel.port}
        resp = await v2_client.post(D, json={"type": "nanoleaf", "config": config})
    problem = await expect_problem(resp, 503, "unavailable")
    assert problem["message"] == {
        "key": "nanoleaf_not_at_address",
        "params": {"address": "127.0.0.1"},
    }


async def test_a_nanoleaf_that_has_no_leds_is_a_503(v2_client: Client) -> None:
    async with running_nanoleaf({"model": "NL72"}) as panel:
        panel.led_count = 0
        config = {"name": "Wall", "ip_address": "127.0.0.1", "port": panel.port}
        resp = await v2_client.post(D, json={"type": "nanoleaf", "config": config})
    problem = await expect_problem(resp, 503, "unavailable")
    assert problem["message"]["key"] == "nanoleaf_layout_not_usable"


WLED_INFO = {
    "brand": "WLED",
    "name": "WLED",
    "mac": "aabbccddeeff",
    "vid": 2304090,
    "leds": {"count": 30, "rgbw": False},
}


@pytest.mark.parametrize(
    "reply",
    [
        {**WLED_INFO, "leds": None},
        {"brand": "WLED", "name": "WLED"},
        {**WLED_INFO, "mac": None},
        {**WLED_INFO, "vid": "new"},
        json.JSONDecodeError("Expecting value", "", 0),
    ],
)
async def test_an_odd_reply_of_a_wled_is_a_503(
    v2_client: Client, reply: dict[str, object] | Exception
) -> None:
    with patch.object(WLED, "get_config", AsyncMock(side_effect=[reply])):
        resp = await v2_client.post(
            D, json={"type": "wled", "config": {"ip_address": "wled.test"}}
        )
    problem = await expect_problem(resp, 503, "unavailable")
    assert problem["message"]["key"] == ODD_REPLY


@pytest.mark.parametrize(
    ("status", "key"), [(404, "wled_not_at_address"), (500, "wled_refused_request")]
)
async def test_a_wled_that_answers_with_an_error_is_a_503(
    v2_client: Client, caplog: pytest.LogCaptureFixture, status: int, key: str
) -> None:
    """The client is told what is wrong, and the log has the status."""
    with patch.object(WLED, "_http", AsyncMock(return_value=(status, b""))):
        resp = await v2_client.post(
            D, json={"type": "wled", "config": {"ip_address": "wled.test"}}
        )
    problem = await expect_problem(resp, 503, "unavailable")
    assert problem["message"]["key"] == key
    [line] = logged(caplog, "ledfx.api.v2.core.problem")
    assert str(status) in line.getMessage()


# Changing


async def test_patch_changes_only_what_is_sent(v2_client: Client) -> None:
    before = await get(v2_client, DESK)
    resp = await v2_client.patch(
        f"{D}/{DESK}", json={"config": {"center_offset": 2, "pixel_count": 8}}
    )
    assert resp.status == 200, await resp.text()
    after: DeviceJson = await resp.json()
    assert after["config"] == {
        **before["config"],
        "center_offset": 2,
        "pixel_count": 8,
    }
    assert after["pixel_count"] == 8
    entry = core_of(v2_client).config_store.device_entry(DESK)
    assert entry.config["center_offset"] == 2


async def test_a_name_with_half_an_emoji_stands_no_change_in_the_way(
    v2_client: Client,
) -> None:
    name = "Desk \ud83d"
    device = core_of(v2_client).devices.get(DESK)
    device.update_config({"name": name})
    resp = await v2_client.patch(f"{D}/{DESK}", json={"config": {"center_offset": 2}})
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["config"]["name"] == name
    assert (device.name, device.config.center_offset) == (name, 2)


async def test_a_new_name_renames_the_devices_own_virtual(v2_client: Client) -> None:
    resp = await v2_client.patch(f"{D}/{DESK}", json={"config": {"name": "Table"}})
    assert resp.status == 200, await resp.text()
    core = core_of(v2_client)
    assert core.virtuals.get(DESK_LIGHT).name == "Table"


@pytest.mark.parametrize(
    ("device_id", "config", "loc"),
    [
        (DESK, {"pixel_count": None}, ["body", "config", "pixel_count"]),
        (DESK, {"pixel_count": 0}, ["body", "config", "pixel_count"]),
        (DESK, {"name": None}, ["body", "config", "name"]),
        (DESK, {"name": " "}, ["body", "config", "name"]),
        (DESK, {"nosuch": 1}, ["body", "config", "nosuch"]),
        (STRIP, {"ip_address": "::1"}, ["body", "config", "ip_address"]),
        # Rules between settings, one sent and one stored.
        (ARCH, {"transmission": "unicast"}, ["body", "config", "ip_address"]),
        (
            ARCH,
            {"transmission": "unicast", "ip_address": ""},
            ["body", "config", "ip_address"],
        ),
        (TREE, {"universe": 63999}, ["body", "config"]),
    ],
)
async def test_a_refused_patch_changes_nothing(
    v2_client: Client, device_id: str, config: dict[str, object], loc: list[str]
) -> None:
    core = core_of(v2_client)
    before = (core.config.model_dump(), await get(v2_client, device_id))
    resp = await v2_client.patch(f"{D}/{device_id}", json={"config": config})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == loc
    assert (core.config.model_dump(), await get(v2_client, device_id)) == before


@pytest.mark.parametrize(
    ("device_id", "config", "holder", "holder_id"),
    [
        (DESK, {"name": "strip"}, "Strip", STRIP),
        (ARCH, {"universe": 1}, "Tree", TREE),
    ],
)
async def test_a_patch_to_what_another_has_is_a_conflict(
    v2_client: Client,
    device_id: str,
    config: dict[str, object],
    holder: str,
    holder_id: str,
) -> None:
    resp = await v2_client.patch(f"{D}/{device_id}", json={"config": config})
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["message"]["params"]["name"] == holder
    assert problem["in_use_by"] == {"kind": "device", "id": holder_id}


async def test_a_stored_setting_beyond_the_bounds_is_kept(v2_client: Client) -> None:
    """An edited config.json may hold one."""
    core = core_of(v2_client)
    core.devices.get(DESK).update_config({"center_offset": 5_000_000})
    resp = await v2_client.patch(f"{D}/{DESK}", json={"config": {"pixel_count": 8}})
    assert resp.status == 200, await resp.text()
    config = (await resp.json())["config"]
    assert (config["center_offset"], config["pixel_count"]) == (5_000_000, 8)


@pytest.mark.parametrize(
    "stored",
    [
        {"name": "Desk \ud83d", "center_offset": 5_000_000},
        {"name": "\ud83d" * 200, "center_offset": 1},
    ],
    ids=["beside it", "in it"],
)
async def test_a_stored_setting_beyond_the_bounds_and_half_an_emoji_are_kept(
    v2_client: Client, stored: dict[str, object]
) -> None:
    device = core_of(v2_client).devices.get(DESK)
    device.update_config(stored)
    resp = await v2_client.patch(f"{D}/{DESK}", json={"config": {"pixel_count": 8}})
    assert resp.status == 200, await resp.text()
    config = (await resp.json())["config"]
    assert {name: config[name] for name in stored} == stored
    assert (device.name, device.config.pixel_count) == (stored["name"], 8)


async def test_half_an_emoji_in_a_key_stands_nothing_in_the_way(
    v2_client: Client,
) -> None:
    """v2 doesn't show a setting it doesn't know, and keeps it."""
    unknown = {"\ud83d": 1}
    device = core_of(v2_client).devices.get(DESK)
    device.update_config({"later": unknown})
    read = await v2_client.get(f"{D}/{DESK}")
    changed = await v2_client.patch(
        f"{D}/{DESK}", json={"config": {"center_offset": 2}}
    )
    assert (read.status, changed.status) == (200, 200)
    assert device.config.as_dict()["later"] == unknown


async def test_a_stored_name_beyond_the_bound_is_kept(v2_client: Client) -> None:
    """Unlike center_offset, a device can't do without a name."""
    long_name = "a" * 200
    core_of(v2_client).devices.get(DESK).update_config({"name": long_name})
    resp = await v2_client.patch(f"{D}/{DESK}", json={"config": {"pixel_count": 8}})
    assert resp.status == 200, await resp.text()
    config = (await resp.json())["config"]
    assert (config["name"], config["pixel_count"]) == (long_name, 8)


# Deleting


async def test_removal_says_what_the_delete_then_does(v2_client: Client) -> None:
    core = core_of(v2_client)
    before = core.config.model_dump()
    resp = await v2_client.get(f"{D}/{STRIP}/removal")
    assert resp.status == 200, await resp.text()
    removal = await resp.json()
    assert removal == {
        "device_ids": [STRIP],
        "virtual_ids": [STRIP_LIGHT, EDGE],
        "shortened_virtual_ids": [SHELF],
        "changed_virtual_ids": [],
        "scene_ids": [],
        "pad_set_ids": [],
        "now_playing": [],
        "dmx_mappings": [],
        "integration_ids": [],
    }
    assert core.config.model_dump() == before

    resp = await v2_client.delete(f"{D}/{STRIP}")
    assert (resp.status, await resp.text()) == (204, "")
    assert core.devices.get(STRIP) is None
    assert [virtual.id for virtual in core.virtuals.values()] == [DESK_LIGHT, SHELF]
    assert [entry.id for entry in core.config.virtuals] == [DESK_LIGHT, SHELF]
    [segment] = core.virtuals.get(SHELF).segments
    assert segment[0] == DESK


async def test_a_device_that_did_not_load_can_be_deleted(v2_client: Client) -> None:
    resp = await v2_client.get(f"{D}/{GONE}/removal")
    assert (await resp.json())["device_ids"] == [GONE]
    assert (await v2_client.delete(f"{D}/{GONE}")).status == 204
    await expect_problem(await v2_client.get(f"{D}/{GONE}"), 404, "not-found")
    core_of(v2_client).config_store.request_save.assert_called()


# Using


async def test_activate_opens_the_device(v2_client: Client) -> None:
    core = core_of(v2_client)
    assert not core.devices.get(TREE).is_active()
    with patch.object(NetworkedDevice, "resolve_address", AsyncMock()) as look_up:
        resp = await v2_client.post(f"{D}/{TREE}/activate")
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["id"] == TREE
    assert core.devices.get(TREE).is_active()
    look_up.assert_not_called()  # only a WLED may have moved
    core.config_store.request_save.assert_not_called()


async def test_a_device_deleted_while_it_is_looked_up_is_a_404(
    v2_client: Client,
) -> None:
    kitchen = await add(v2_client, "wled", ip_address="wled.test")
    kitchen_path = f"{D}/{kitchen['id']}"

    async def deleted_meanwhile(_device: NetworkedDevice) -> None:
        assert (await v2_client.delete(kitchen_path)).status == 204

    with patch.object(NetworkedDevice, "resolve_address", deleted_meanwhile):
        resp = await v2_client.post(f"{kitchen_path}/activate")
    await expect_problem(resp, 404, "not-found")


async def test_ping(v2_client: Client) -> None:
    resp = await v2_client.post(f"{D}/{STRIP}/ping")
    assert resp.status == 200, await resp.text()
    assert await resp.json() == {
        "packets_sent": 4,
        "packets_received": 3,
        "min_ms": 1.0,
        "avg_ms": 2.0,
        "max_ms": 3.0,
    }


async def test_a_ping_without_an_answer_has_no_times(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    silent = AsyncMock(return_value=Host(STRIP_ADDRESS, 4, []))
    monkeypatch.setattr("ledfx.devices.async_ping", silent)
    body = await (await v2_client.post(f"{D}/{STRIP}/ping")).json()
    assert (body["packets_received"], body["avg_ms"]) == (0, None)


async def test_a_ping_ends_within_five_seconds(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    pings = AsyncMock(return_value=Host(STRIP_ADDRESS, 4, [1.0]))
    monkeypatch.setattr("ledfx.devices.async_ping", pings)
    await v2_client.post(f"{D}/{STRIP}/ping")
    assert pings.await_args is not None
    sent = pings.await_args.kwargs
    waits = sent["count"] * sent["timeout"] + (sent["count"] - 1) * sent["interval"]
    assert LOOKUP_TIMEOUT_S + waits <= 5


@pytest.mark.parametrize(
    ("device_id", "status", "suffix", "key"),
    [
        (DESK, 409, "conflict", "device_without_address"),
        (ATTIC, 503, "unavailable", "address_not_found"),
        (GARAGE, 503, "unavailable", "ping_not_allowed"),
    ],
)
async def test_a_ping_that_can_not_be_sent(
    v2_client: Client, device_id: str, status: int, suffix: str, key: str
) -> None:
    resp = await v2_client.post(f"{D}/{device_id}/ping")
    problem = await expect_problem(resp, status, suffix)
    assert problem["message"]["key"] == key


# Every route


OPERATIONS: list[tuple[str, str, object]] = [
    ("GET", "", None),
    ("PATCH", "", {"config": {}}),
    ("DELETE", "", None),
    ("GET", "/removal", None),
    ("POST", "/activate", None),
    ("POST", "/ping", None),
    ("PUT", "/test-pattern", {"parts": []}),
    ("DELETE", "/test-pattern", None),
]


@pytest.mark.parametrize(("method", "path", "body"), OPERATIONS)
async def test_an_unknown_device_is_a_404(
    v2_client: Client, method: str, path: str, body: object
) -> None:
    resp = await v2_client.request(method, f"{D}/{NO_DEVICE}{path}", json=body)
    problem = await expect_problem(resp, 404, "not-found")
    assert problem["message"] == {
        "key": "device_not_found",
        "params": {"id": NO_DEVICE},
    }


@pytest.mark.parametrize(("method", "path", "body"), OPERATIONS)
async def test_an_id_of_another_form_is_a_422(
    v2_client: Client, method: str, path: str, body: object
) -> None:
    resp = await v2_client.request(method, f"{D}/{DESK_LIGHT}{path}", json=body)
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["path", "device_id"]


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [("PATCH", "", {"config": {}}), ("POST", "/activate", {}), ("POST", "/ping", {})],
)
async def test_a_device_that_did_not_load_can_not_be_used(
    v2_client: Client, method: str, path: str, body: dict[str, object]
) -> None:
    resp = await v2_client.request(method, f"{D}/{GONE}{path}", json=body)
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["message"]["key"] == "device_not_loaded"


async def test_a_segment_can_not_go_on_a_device_that_did_not_load(
    v2_client: Client,
) -> None:
    segment = {"device_id": GONE, "start": 3, "end": 4}
    resp = await v2_client.patch(
        f"/api/v2/virtuals/{SHELF}", json={"segments": [segment]}
    )
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "segments", 0, "device_id"]
    assert problem["message"]["key"] == "device_not_loaded"


async def test_a_device_that_did_not_load_has_no_preview(v2_client: Client) -> None:
    live = await greeted(await v2_client.ws_connect("/api/v2/websocket"))
    answer = await live.ask("subscribe_device_preview", 1, device_id=GONE)
    problem = as_dict(answer["problem"])
    assert problem["status"] == 409
    assert as_dict(problem["message"])["key"] == "device_not_loaded"
    await live.socket.close()


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "", {"type": "dummy", "config": {"name": "Lamp"}}),
        ("POST", "", {"type": "nosuch", "config": {}}),
        ("PATCH", f"/{DESK}", {"config": {"center_offset": 1}}),
        ("PATCH", f"/{NO_DEVICE}", {"config": {}}),
        ("DELETE", f"/{DESK}", None),
    ],
)
async def test_safe_mode_refuses_every_change(
    v2_client: Client, method: str, path: str, body: object
) -> None:
    core = core_of(v2_client)
    enter_safe_mode(core)
    before = (core.config.model_dump(), await get(v2_client, DESK))
    resp = await v2_client.request(method, f"{D}{path}", json=body)
    await expect_problem(resp, 409, "safe-mode")
    assert (core.config.model_dump(), await get(v2_client, DESK)) == before


async def test_safe_mode_still_activates_and_pings(v2_client: Client) -> None:
    enter_safe_mode(core_of(v2_client))
    for command in ("activate", "ping"):
        assert (await v2_client.post(f"{D}/{STRIP}/{command}")).status == 200


# The manager


async def test_the_manager_adds_nothing_in_safe_mode(v2_ledfx: MagicMock) -> None:
    enter_safe_mode(v2_ledfx)
    devices = v2_ledfx.devices
    assert isinstance(devices, DeviceManager)
    with pytest.raises(SafeMode):
        await devices.add("dummy", {"name": "Lamp"})
    assert "Lamp" not in devices.names().values()


def test_every_type_has_an_address_or_none() -> None:
    """A type with a host, a port, a bus, a pin or universes must not show null."""
    for type_id, device_class in Device.registry().items():
        fields = device_class.config_model().model_fields
        placed = {"ip_address", "com_port", "spi_bus", "gpio_pin"} & set(fields)
        shows = device_class.address is not Device.address
        assert shows == bool(placed), type_id
