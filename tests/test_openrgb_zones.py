"""Adding an OpenRGB device takes its LED count from the server and, when asked
for, makes a virtual for each of its zones. After that, what the server says
changes neither."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.models import DevicePart
from ledfx.configuration.store import ConfigStore
from ledfx.devices.openrgb import OpenRGB, read_layout
from ledfx.openrgb_identity import Wanted
from tests.test_openrgb_lifecycle import FakeOpenRGBServer, openrgb_server
from tests.test_utilities.device_core import real_devices
from tests.test_utilities.device_output import settle
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.logged import logged
from tests.test_utilities.virtuals_core import install_virtuals, stop_virtuals

HEADERS = [("Header 1", 32), ("Header 2", 16)]


def openrgb_with(zones: list[tuple[str, int]]) -> FakeOpenRGBServer:
    server = FakeOpenRGBServer(["Direct"])
    server.zones = zones
    return server


def core_with(config: dict[str, object], folder: Path) -> MagicMock:
    """A core with a real DeviceManager, VirtualManager and ConfigStore. What
    config stores is not loaded yet."""
    core = install_virtuals(fake_ledfx(config))
    core.config_store = ConfigStore(str(folder), core.config)
    core.loop = asyncio.get_running_loop()
    core.thread_executor = None  # the loop's own
    real_devices(core)
    return core


@pytest.fixture
async def core(tmp_path: Path) -> AsyncIterator[MagicMock]:
    core = core_with({}, tmp_path)
    yield core
    stop_virtuals(core)


async def add(core: MagicMock, **settings: object) -> OpenRGB:
    """Add an OpenRGB device, with one pixel unless the settings say more."""
    config = {"name": "Board", "ip_address": "127.0.0.1", "openrgb_id": 0}
    device = await core.devices.add_new_device(
        "openrgb", {**config, "pixel_count": 1, **settings}
    )
    assert isinstance(device, OpenRGB)
    return device


def segments_of(core: MagicMock) -> dict[str, object]:
    """By the names of the virtuals, and with those of the devices."""
    name_of = {device.id: device.name for device in core.devices.values()}
    return {
        virtual.name: [
            [name_of[device_id], *rest] for device_id, *rest in virtual.segments
        ]
        for virtual in core.virtuals.values()
    }


WHOLE_BOARD = {"Board": [["Board", 0, 47, False]]}
BOARD_AND_ZONES = {
    **WHOLE_BOARD,
    "Board-Header 1": [["Board", 0, 31, False]],
    "Board-Header 2": [["Board", 32, 47, False]],
}


def test_a_zone_without_leds_is_left_out() -> None:
    """A header that nothing is set up on. The next zone keeps its number."""
    server = openrgb_with([("D_LED1", 8), ("Not set up", 0), ("LED_C1", 1)])
    with openrgb_server(server):
        layout = read_layout("127.0.0.1", 6742, "board", Wanted(0, None, "", 0))
    assert layout.led_count == 9
    assert [(z.id, z.name, z.first_led, z.led_count) for z in layout.zones] == [
        (0, "D_LED1", 0, 8),
        (2, "LED_C1", 8, 1),
    ]
    assert server.clients[0].disconnected


async def test_a_device_gets_the_led_count_that_openrgb_reports(
    core: MagicMock,
) -> None:
    with openrgb_server(openrgb_with(HEADERS)):
        device = await add(core)
    assert device.pixel_count == 48
    assert core.config.devices[0].config["pixel_count"] == 48
    assert segments_of(core) == WHOLE_BOARD


async def test_the_devices_own_setting_makes_a_virtual_for_each_zone(
    core: MagicMock,
) -> None:
    with openrgb_server(openrgb_with(HEADERS)):
        device = await add(core, create_segments=True)
    assert segments_of(core) == BOARD_AND_ZONES
    [_, _, second] = core.virtuals.values()
    assert second.part_of == DevicePart(device_id=device.id, part="zone-1")


async def test_the_setting_for_all_devices_does_too(core: MagicMock) -> None:
    core.config.openrgb_create_segments = True
    with openrgb_server(openrgb_with(HEADERS)):
        await add(core)
    assert segments_of(core) == BOARD_AND_ZONES


async def test_a_single_zone_gets_no_virtual_of_its_own(core: MagicMock) -> None:
    with openrgb_server(openrgb_with([("DRAM", 8), ("Not set up", 0)])):
        await add(core, create_segments=True)
    assert segments_of(core) == {"Board": [["Board", 0, 7, False]]}


async def test_zones_with_the_same_name_each_get_a_virtual(core: MagicMock) -> None:
    with openrgb_server(openrgb_with([("Fan", 8), ("Fan", 8)])):
        await add(core, create_segments=True)
    assert list(segments_of(core).values()) == [
        [["Board", 0, 15, False]],
        [["Board", 0, 7, False]],
        [["Board", 8, 15, False]],
    ]


async def test_without_a_server_a_device_is_added_as_it_was_given(
    core: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    server = openrgb_with(HEADERS)
    server.refusing = True
    with openrgb_server(server):
        device = await add(core, pixel_count=20, create_segments=True)
    assert device.pixel_count == 20
    assert segments_of(core) == {"Board": [["Board", 0, 19, False]]}
    [warning] = logged(caplog, "ledfx.devices.openrgb")
    assert "Board" in warning.getMessage()


async def test_a_start_asks_nothing_and_restores_the_virtuals(
    core: MagicMock, tmp_path: Path
) -> None:
    """It loads what is stored, whether or not OpenRGB runs by then."""
    server = openrgb_with(HEADERS)
    with openrgb_server(server):
        board = await add(core, create_segments=True)
        server.connections.clear()

        stored = json.loads(core.config.model_dump_json())
        started = core_with(stored, tmp_path)
        assert segments_of(started) == {}
        # As LedFxCore.async_start does.
        started.devices.create_from_config(started.config.devices)
        await started.devices.async_initialize_devices()
        started.virtuals.create_from_config(started.config.virtuals)
        started.virtuals.add_missing_own_virtuals()

    assert server.connections == []
    assert started.devices.get(board.id).pixel_count == 48
    assert segments_of(started) == BOARD_AND_ZONES
    assert [virtual.part_of for virtual in started.virtuals.values()] == [
        None,
        DevicePart(device_id=board.id, part="zone-0"),
        DevicePart(device_id=board.id, part="zone-1"),
    ]
    stop_virtuals(started)


async def test_another_led_count_later_is_told_and_not_taken(
    core: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    """A header was resized, or OpenRGB lists its devices in another order."""
    server = openrgb_with(HEADERS)
    with openrgb_server(server):
        device = await add(core, create_segments=True)
        server.zones = [("Header 1", 8), ("Header 2", 16)]
        with caplog.at_level(logging.WARNING):
            device.activate()
            await settle(device)
        online = device.online
        await device.async_shutdown()
    assert online
    assert device.pixel_count == 48
    assert segments_of(core) == BOARD_AND_ZONES
    [warning] = logged(caplog, "ledfx.devices.openrgb")
    assert "48" in warning.getMessage() and "24" in warning.getMessage()
