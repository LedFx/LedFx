"""GET /found and PATCH /found/{key}: what LedFx found by itself."""

from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest

import ledfx.devices.hue  # noqa: F401 - registers the type
from ledfx.finding import Seen
from tests.api_v2.virtuals_client import (
    Client,
    core_of,
    expect_problem,
)
from tests.test_utilities.device_core import core_with_devices
from tests.test_utilities.virtuals_core import enter_safe_mode

FOUND = "/api/v2/found"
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
        "searching": False,
        "items": [LISTED],
    }
    core.config.find_devices = False
    assert (await (await v2_client.get(FOUND)).json())["state"] == "off"
    core.offline_mode = True
    answer = await (await v2_client.get(FOUND)).json()
    assert (answer["state"], answer["reason"]) == (
        "offline",
        "LedFx was started with --offline",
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
