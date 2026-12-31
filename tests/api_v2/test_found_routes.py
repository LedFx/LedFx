"""GET /found-devices and PATCH /found-devices/{key}: what LedFx found by itself."""

from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock

import pytest

import ledfx.devices.hue
import ledfx.devices.lifx  # noqa: F401 - both register their type
from ledfx.finding import Seen
from tests.api_v2.virtuals_client import (
    Client,
    core_of,
    expect_problem,
)
from tests.test_utilities.device_core import core_with_devices
from tests.test_utilities.virtuals_core import enter_safe_mode

FOUND = "/api/v2/found-devices"
BRIDGE = Seen(
    id="001788fffe123456",
    name="Hue Bridge - 123456",
    address="192.0.2.3",
    to_add={"address": "192.0.2.3", "port": 443},
)
THE_BRIDGE = "hue_001788fffe123456"
LISTED: dict[str, object] = {
    "key": THE_BRIDGE,
    "kind": "hub",
    "type": "hue",
    "name": "Hue Bridge - 123456",
    "address": "192.0.2.3",
    "next_step": "pair",
    "add": {"address": "192.0.2.3", "port": 443},
    "device_id": None,
    "device_count": None,
    "ignored": False,
}


@pytest.fixture
async def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    async with core_with_devices(monkeypatch) as core:
        yield core


async def test_it_lists_what_was_found_and_whether_ledfx_looks(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    core.found.note("hue", BRIDGE)
    response = await v2_client.get(FOUND)
    assert await response.json() == {
        "state": "starting",
        "reason": None,
        "message": None,
        "searching": False,
        "items": [LISTED],
    }
    core.config.find_devices = False
    assert (await (await v2_client.get(FOUND)).json())["state"] == "off"
    core.offline_mode = True
    answer = await (await v2_client.get(FOUND)).json()
    assert (answer["state"], answer["message"]) == (
        "offline",
        {"key": "ledfx_is_offline", "params": {}},
    )


async def test_one_is_ignored_and_brought_back(v2_client: Client) -> None:
    core_of(v2_client).found.note("hue", BRIDGE)
    for ignored in (True, True, False):
        response = await v2_client.patch(
            f"{FOUND}/{THE_BRIDGE}", json={"ignored": ignored}
        )
        expected = {**LISTED, "ignored": ignored}
        assert (response.status, await response.json()) == (200, expected)
        assert (await (await v2_client.get(FOUND)).json())["items"] == [expected]


@pytest.mark.parametrize(
    ("said", "name"),
    [
        ("Desk", "Desk"),
        ("Desk\tlamp", "Desk lamp"),
        ("Desk\r\nlamp\n", "Desk  lamp"),
        ("Desk\x00lamp", "Desk lamp"),
        ("Desk\x85lamp", "Desk lamp"),
        ("Desk\u2028lamp", "Desk lamp"),
        ("x" * 63 + " lamp", "x" * 63),
        ("Desk\ud800", "Desk?"),
        ("👩\u200d🚀", "👩\u200d🚀"),
        ("\x00", "d073d5000001"),
        ("\u200b", "d073d5000001"),
        ("\u3164", "d073d5000001"),
        ("\u200b" * 64 + "Desk", "d073d5000001"),
    ],
)
async def test_a_light_with_any_name_can_be_added_as_it_was_found(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch, said: str, name: str
) -> None:
    monkeypatch.setattr("ledfx.devices.lifx.find_by_ip", AsyncMock(return_value=None))
    lamp = Seen(
        id="d073d5000001",
        name=said,
        address="192.0.2.9",
        to_add={"name": said, "ip_address": "192.0.2.9"},
        said_its_name=True,
    )
    core_of(v2_client).found.note("lifx", lamp)
    (found,) = (await (await v2_client.get(FOUND)).json())["items"]
    assert (found["name"], found["add"]["name"]) == (name, name)
    resp = await v2_client.post(
        "/api/v2/devices", json={"type": found["type"], "config": found["add"]}
    )
    assert resp.status == 201, await resp.text()
    assert (await resp.json())["config"]["name"] == name


async def test_what_it_refuses(v2_client: Client) -> None:
    await expect_problem(
        await v2_client.patch(f"{FOUND}/wled_nobody", json={"ignored": True}),
        404,
        "not-found",
    )
    core = core_of(v2_client)
    core.found.note("hue", BRIDGE)
    refused: list[dict[str, object]] = [
        {},
        {"ignored": None},
        {"ignored": True, "name": "x"},
    ]
    for body in refused:
        await expect_problem(
            await v2_client.patch(f"{FOUND}/{THE_BRIDGE}", json=body), 422, "validation"
        )
    enter_safe_mode(core)
    await expect_problem(
        await v2_client.patch(f"{FOUND}/{THE_BRIDGE}", json={"ignored": True}),
        409,
        "safe-mode",
    )
