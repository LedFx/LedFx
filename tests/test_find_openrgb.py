"""Finding the devices of an OpenRGB server: which device LedFx already has for
one. The route's tests and v1's goldens cover the rest."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from openrgb.utils import DeviceType, OpenRGBDisconnected

from ledfx import openrgb_discovery
from ledfx.devices import SubVirtual
from ledfx.devices.openrgb import OpenRGB
from ledfx.errors import Unavailable
from ledfx.openrgb_discovery import FoundOpenRGB, find_openrgb_devices
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.device_core import core_with_devices
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_openrgb import FakeOpenRGB, Mode, ServerDevice

STRIPS = [ServerDevice(n, f"Strip {n}", DeviceType.LEDSTRIP, 10) for n in range(3)]


async def test_it_names_the_device_ledfx_has_for_each(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """By the server's address, its port and the id there."""
    FakeOpenRGB("127.0.0.1", 6742, *STRIPS).install(monkeypatch, openrgb_discovery)
    async with core_with_devices(monkeypatch) as core:
        for id, config in {
            "same": {"openrgb_id": 1},
            "other-port": {"openrgb_id": 0, "port": 6800},
            "other-server": {"openrgb_id": 2, "ip_address": "127.0.0.2"},
        }.items():
            core.devices.create(
                id=id,
                type="openrgb",
                config={"name": id, "ip_address": "127.0.0.1", **config},
                context=context_of_core(core),
            )
        found: list[FoundOpenRGB] = []
        await find_openrgb_devices(core, "127.0.0.1", 6742, found)
    assert {device.name: device.device_id for device in found} == {
        "Strip 0": None,
        "Strip 1": "same",
        "Strip 2": None,
    }


async def test_a_device_still_being_added_is_not_one_ledfx_has(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Adding it can fail."""
    is_being_added = asyncio.Event()

    async def wait_forever(device: OpenRGB) -> list[SubVirtual]:
        is_being_added.set()
        await asyncio.Event().wait()
        return []

    monkeypatch.setattr(OpenRGB, "async_initialize", AsyncMock())
    monkeypatch.setattr(OpenRGB, "find_sub_virtuals", wait_forever)
    FakeOpenRGB("127.0.0.1", 6742, STRIPS[1]).install(monkeypatch, openrgb_discovery)
    found: list[FoundOpenRGB] = []
    async with core_with_devices(monkeypatch) as core, asyncio.timeout(20):
        config = {"name": "New", "ip_address": "127.0.0.1", "openrgb_id": 1}
        adding = asyncio.create_task(core.devices.add_new_device("openrgb", config))
        await is_being_added.wait()
        await find_openrgb_devices(core, "127.0.0.1", 6742, found)
        adding.cancel()
        await asyncio.gather(adding, return_exceptions=True)
    assert [device.device_id for device in found] == [None]


async def test_each_found_device_can_be_added_by_the_name_it_comes_with(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two sticks of memory have one name, and LedFx takes a name once."""
    sticks = [ServerDevice(n, "RAM", DeviceType.DRAM, 8) for n in range(3)]
    FakeOpenRGB("127.0.0.1", 6742, *sticks).install(monkeypatch, openrgb_discovery)
    found: list[FoundOpenRGB] = []
    async with core_with_devices(monkeypatch) as core:
        core.devices.create(
            id="ram",
            type="openrgb",
            config={"name": "RAM", "ip_address": "127.0.0.1", "openrgb_id": 1},
            context=context_of_core(core),
        )
        await find_openrgb_devices(core, "127.0.0.1", 6742, found)
    assert [device.name for device in found] == ["RAM"] * 3
    # The second is the one LedFx has.
    assert [device.config["name"] for device in found] == ["RAM (2)", "RAM", "RAM (3)"]


async def test_a_device_without_a_direct_mode_is_left_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LedFx can't drive it, so it could be added and would never light up."""
    no_direct = ServerDevice(3, "Fan", DeviceType.COOLER, 10, modes=(Mode("Static"),))
    server = FakeOpenRGB("127.0.0.1", 6742, STRIPS[0], no_direct)
    server.install(monkeypatch, openrgb_discovery)
    found: list[FoundOpenRGB] = []
    async with core_with_devices(monkeypatch) as core:
        await find_openrgb_devices(core, "127.0.0.1", 6742, found)
    assert [device.name for device in found] == ["Strip 0"]


async def test_a_device_without_a_name_gets_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unnamed = ServerDevice(4, " ", DeviceType.LEDSTRIP, 10)
    FakeOpenRGB("127.0.0.1", 6742, unnamed).install(monkeypatch, openrgb_discovery)
    found: list[FoundOpenRGB] = []
    async with core_with_devices(monkeypatch) as core:
        await find_openrgb_devices(core, "127.0.0.1", 6742, found)
    [device] = found
    assert (device.name, device.config["name"]) == ("OpenRGB device 4",) * 2


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (OpenRGBDisconnected(), "it did not answer as one"),
        (TimeoutError("timed out"), "timed out"),
    ],
)
async def test_a_server_that_is_no_openrgb_server_is_unavailable(
    monkeypatch: pytest.MonkeyPatch, error: Exception, reason: str
) -> None:
    monkeypatch.setattr(
        openrgb_discovery, "EndingOpenRGBClient", MagicMock(side_effect=error)
    )
    with pytest.raises(Unavailable, match=reason):
        await find_openrgb_devices(fake_ledfx(), "127.0.0.1", 6742, [])
