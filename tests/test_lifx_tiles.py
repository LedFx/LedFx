"""Several LIFX tiles show one picture, each the part at its own place. The places
and turns are as LIFX describes them, not as lifx-async or LedFx reads them:
https://lan.developer.lifx.com/docs/tile-control"""

import asyncio
import colorsys
import math
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from unittest.mock import MagicMock

import numpy as np
import pytest
from lifx_emulator import EmulatedLifxServer
from lifx_emulator.devices import DeviceManager as EmulatedDevices
from lifx_emulator.devices import EmulatedLifxDevice
from lifx_emulator.factories import create_device
from lifx_emulator.repositories import DeviceRepository

from ledfx.configuration.fields import DeviceId, VirtualId
from ledfx.devices import DeviceManager, MatrixShape
from ledfx.devices.lifx import LifxDevice
from ledfx.virtuals import Virtual, stored_pixel_counts
from tests.test_utilities.device_context import context_of_core, device_context
from tests.test_utilities.device_output import settle
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.logged import logged
from tests.test_utilities.virtuals_core import (
    cfg,
    deliver_events,
    install_virtuals,
    stop_virtuals,
)

LIFX_TILE = 55  # the product
SERIAL = "d073d9000055"
TILE = 8  # LEDs along each side
RGB = tuple[int, int, int]


@dataclass(frozen=True)
class At:
    """Where a tile's centre is, x to the right and y upwards, in tile widths,
    and which way it is turned."""

    x: float
    y: float
    turned: str = "RightSideUp"


# What a tile's accelerometer reads, as nearest_orientation on LIFX's page has it.
GRAVITY = {
    "RightSideUp": (0, -1000, 0),
    "UpsideDown": (0, 1000, 0),
    "RotatedRight": (1000, 0, 0),
    "RotatedLeft": (-1000, 0, 0),
    "FaceUp": (0, 0, -1000),
    "FaceDown": (0, 0, 1000),
}


def index_on_the_tile(column: int, row: int, turned: str) -> int:
    """Which of the 64 colors a tile gets is seen at column and row:
    rotated_index on LIFX's page."""
    last = TILE - 1
    if turned == "UpsideDown":
        column, row = last - column, last - row
    elif turned == "RotatedLeft":
        column, row = last - row, column
    elif turned == "RotatedRight":
        column, row = row, last - column
    return row * TILE + column


# The picture on LIFX's page: the second tile above the first and to its left, the
# third below it and to its right.
LIFX_EXAMPLE = [At(0, 0), At(-0.5, 1), At(0.5, -1)]
STACKED = [At(0, 0), At(0, 1)]


def tiles(places: Sequence[At]) -> EmulatedLifxDevice:
    light = create_device(product_id=LIFX_TILE, serial=SERIAL, tile_count=len(places))
    for tile, place in zip(light.state.tile_devices, places, strict=True):
        tile["user_x"], tile["user_y"] = place.x, place.y
        gravity = GRAVITY[place.turned]
        tile["accel_meas_x"], tile["accel_meas_y"], tile["accel_meas_z"] = gravity
    return light


@asynccontextmanager
async def on_the_network(light: EmulatedLifxDevice) -> AsyncGenerator[int, None]:
    """Emulate light on loopback, and give its port."""
    server = EmulatedLifxServer(
        [light],
        EmulatedDevices(DeviceRepository()),
        bind_address="127.0.0.1",
        port=0,
        track_activity=False,
    )
    await server.start()
    endpoint = server.ipv4_endpoint
    assert endpoint is not None
    try:
        yield endpoint[1]
    finally:
        await server.stop()


def shown_by(light: EmulatedLifxDevice, tile: int) -> list[RGB]:
    """The 64 colors a tile got last."""
    colors: list[RGB] = []
    for color in light.state.tile_devices[tile]["colors"]:
        hsv = (color.hue / 65535, color.saturation / 65535, color.brightness / 65535)
        red, green, blue = (round(part * 255) for part in colorsys.hsv_to_rgb(*hsv))
        colors.append((red, green, blue))
    return colors


def color_at(column: int, row: int) -> RGB:
    """Another color at each place of the picture."""
    return (column, 5 * row, 255)


def picture(rows: int, columns: int) -> np.ndarray:
    colors = [color_at(column, row) for row in range(rows) for column in range(columns)]
    return np.array(colors, dtype=float)


@pytest.mark.parametrize(
    ("places", "rows", "columns"),
    [
        pytest.param(LIFX_EXAMPLE, 24, 16, id="LIFX's example"),
        pytest.param([At(x, 0) for x in range(5)], 8, 40, id="a row"),
        pytest.param(STACKED, 16, 8, id="one above the other"),
        pytest.param([At(0, 0), At(1, 0), At(0, 1), At(1, 1)], 16, 16, id="a square"),
        pytest.param([At(-1, -1), At(0, -1), At(-1, 0)], 16, 16, id="an L"),
        pytest.param([At(0, 0), At(1.5, 0.25)], 10, 20, id="apart"),
        pytest.param(
            [
                At(0, 0, "RotatedLeft"),
                At(1, 0, "UpsideDown"),
                At(0, 1, "RotatedRight"),
                At(1, 1, "FaceUp"),
                At(2, 1, "FaceDown"),
            ],
            16,
            24,
            id="turned",
        ),
        pytest.param(
            [At(0.85 * x, 0) for x in range(5)], 8, 35, id="overlapping a little"
        ),
    ],
)
async def test_each_tile_shows_its_part_of_the_picture(
    places: list[At], rows: int, columns: int
) -> None:
    await check_the_picture(tiles(places), places, rows, columns)


A_ROW = [At(0, 0), At(1, 0), At(2, 0, "UpsideDown")]


@pytest.mark.parametrize(
    "places",
    [
        pytest.param([(0, 0), (0, 0), (0, 0)], id="all in one place"),
        pytest.param([(0, 0), (1, 0), (1.7, -0.7)], id="one on another"),
        pytest.param([(0, 0), (30, 0), (30, 20)], id="too far apart"),
        pytest.param([(0, 0), (1, math.nan), (2, 0)], id="no number"),
        pytest.param([(0, 0), (1, 0), (0, math.inf)], id="infinite"),
    ],
)
async def test_tiles_that_nobody_arranged_stand_in_a_row(
    places: list[tuple[float, float]], caplog: pytest.LogCaptureFixture
) -> None:
    """In the chain's order, each turned as it hangs. The log says so once."""
    light = tiles(A_ROW)
    for tile, (x, y) in zip(light.state.tile_devices, places, strict=True):
        tile["user_x"], tile["user_y"] = x, y
    await check_the_picture(light, A_ROW, 8, 24)
    assert len(logged(caplog, "ledfx.devices.lifx")) == 1


async def test_the_widest_picture_is_not_a_row(
    caplog: pytest.LogCaptureFixture,
) -> None:
    places = [At(0, 0), At(15, 0)]
    await check_the_picture(tiles(places), places, 8, 128)
    assert logged(caplog, "ledfx.devices.lifx") == []


async def check_the_picture(
    light: EmulatedLifxDevice, places: list[At], rows: int, columns: int
) -> None:
    """Show light a picture of this size: each LED has the color of its place,
    if the tiles hang at places."""
    async with on_the_network(light) as port:
        config = {"name": "Tiles", "ip_address": "127.0.0.1", "port": port}
        device = LifxDevice(device_context(), LifxDevice.Config.model_validate(config))
        await device.async_initialize()
        assert device.matrix_shape == MatrixShape(rows=rows, columns=columns)
        assert device.pixel_count == rows * columns
        device.activate()
        await settle(device)
        device.flush(picture(rows, columns))
        await asyncio.sleep(0.2)
        await device.async_shutdown()
    leftmost = min(place.x for place in places)
    highest = max(place.y for place in places)
    for number, place in enumerate(places):
        left = round((place.x - leftmost) * TILE)
        top = round((highest - place.y) * TILE)
        shown = shown_by(light, number)
        for row in range(TILE):
            for column in range(TILE):
                index = index_on_the_tile(column, row, place.turned)
                assert shown[index] == color_at(left + column, top + row)


# ---- a LedFx that stored the tiles at the size it took them for


def stored_tiles(pixel_count: int, height: int) -> dict[str, object]:
    return {
        "id": "tiles",
        "type": "lifx",
        "config": {
            "name": "Tiles",
            "ip_address": "127.0.0.1",
            "pixel_count": pixel_count,
            "serial": SERIAL,
            "lifx_class": "MatrixLight",
            "lifx_type": "matrix",
            "matrix_width": 9,
            "matrix_height": height,
        },
    }


def stored_virtual(
    name: str, first: int, last: int, color: str | None, **more: object
) -> dict[str, object]:
    """One on the tiles' pixels first to last, lit in color, or not playing."""
    entry: dict[str, object] = {
        "id": name,
        "config": {
            "name": name,
            **({"rows": more.pop("rows")} if "rows" in more else {}),
        },
        "segments": [["tiles", first, last, False]],
        "active": color is not None,
        **more,
    }
    if color is not None:
        entry["effect"] = {"type": "single_color", "config": {"color": color}}
    return entry


def own_virtual(last: int, rows: int, color: str | None) -> dict[str, object]:
    return stored_virtual("own", 0, last, color, rows=rows, is_device="tiles")


@asynccontextmanager
async def started_with(
    monkeypatch: pytest.MonkeyPatch, port: int, config: dict[str, object]
) -> AsyncGenerator[MagicMock, None]:
    """Devices and virtuals loaded from config in the order LedFx loads them."""
    monkeypatch.setattr("ledfx.devices.lifx.LIFX_UDP_PORT", port)
    core = fake_ledfx(config)
    deliver_events(core)
    core.thread_executor = None  # the loop's own
    install_virtuals(core)
    core.devices = DeviceManager(core, context_of_core(core))
    counts_before = stored_pixel_counts(core.config.devices)
    core.devices.create_from_config(core.config.devices)
    await core.devices.async_initialize_devices()
    core.virtuals.keep_own_virtuals_whole(counts_before)
    core.virtuals.create_from_config(core.config.virtuals)
    core.virtuals.add_missing_own_virtuals()
    try:
        await settle(core.devices.get_or_raise(DeviceId("tiles")))
        yield core
    finally:
        stop_virtuals(core)
        await core.devices.async_shutdown_devices()


async def until_lit(light: EmulatedLifxDevice, *colors: RGB) -> None:
    """Wait until each tile is wholly in its color. Effects fade in."""
    wanted = [[color] * TILE**2 for color in colors]
    async with asyncio.timeout(5):
        while [shown_by(light, tile) for tile in range(len(colors))] != wanted:
            await asyncio.sleep(0.02)


def virtual(core: MagicMock, virtual_id: str) -> Virtual:
    return core.virtuals.get_or_raise(VirtualId(virtual_id))


@pytest.mark.parametrize(
    ("places", "count_then", "rows_then", "rows", "columns"),
    [
        pytest.param(STACKED, 128, 9, 16, 8, id="as many pixels"),
        pytest.param(LIFX_EXAMPLE, 192, 10, 24, 16, id="more pixels"),
        pytest.param([At(0, 0), At(0, 0)], 128, 8, 8, 16, id="never arranged"),
        pytest.param([At(0, 0), At(0.9, 0)], 128, 8, 8, 15, id="fewer pixels"),
    ],
)
async def test_tiles_stored_at_the_wrong_size_light_up_whole(
    monkeypatch: pytest.MonkeyPatch,
    places: list[At],
    count_then: int,
    rows_then: int,
    rows: int,
    columns: int,
) -> None:
    light = tiles(places)
    config: dict[str, object] = {
        "devices": [stored_tiles(count_then, rows_then)],
        "virtuals": [own_virtual(count_then - 1, rows_then, "#ff0000")],
    }
    async with (
        on_the_network(light) as port,
        started_with(monkeypatch, port, config) as core,
    ):
        await until_lit(light, *[(255, 0, 0)] * len(places))
        own = virtual(core, "own")
        assert own.config.rows == rows
        assert own.segments == [["tiles", 0, rows * columns - 1, False]]
        stored = core.config_store.virtual_entry("own")
        assert stored is not None
        assert stored.config.rows == rows
        assert stored.segments == own.segments
        core.config_store.request_save.assert_called()


async def test_a_virtual_on_one_tile_stays_on_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Which LED a pixel is has not changed, only how many rows they make."""
    light = tiles(STACKED)
    config: dict[str, object] = {
        "devices": [stored_tiles(128, 9)],
        "virtuals": [
            own_virtual(127, 9, None),
            stored_virtual("upper", 0, 63, "#ff0000", rows=8),
            stored_virtual("lower", 64, 127, "#0000ff", rows=8),
        ],
    }
    async with (
        on_the_network(light) as port,
        started_with(monkeypatch, port, config) as core,
    ):
        await until_lit(light, (0, 0, 255), (255, 0, 0))
        for name, segment in {"upper": [0, 63], "lower": [64, 127]}.items():
            assert virtual(core, name).active
            assert virtual(core, name).segments == [["tiles", *segment, False]]
            assert virtual(core, name).config.rows == 8
        assert virtual(core, "own").config.rows == 16


async def test_two_virtuals_on_tiles_that_nobody_arranged_both_play(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first half of a row's pixels is the upper half of each tile. Before,
    the first virtual was on both tiles, and the second on none."""
    light = tiles([At(0, 0), At(0, 0)])
    config: dict[str, object] = {
        "devices": [stored_tiles(128, 8)],
        "virtuals": [
            own_virtual(127, 8, None),
            stored_virtual("first", 0, 63, "#ff0000", rows=8),
            stored_virtual("second", 64, 127, "#0000ff", rows=8),
        ],
    }
    async with (
        on_the_network(light) as port,
        started_with(monkeypatch, port, config) as core,
    ):
        halves = [(255, 0, 0)] * 32 + [(0, 0, 255)] * 32
        async with asyncio.timeout(5):
            while [shown_by(light, tile) for tile in (0, 1)] != [halves, halves]:
                await asyncio.sleep(0.02)
        assert virtual(core, "first").active
        assert virtual(core, "second").active
        assert virtual(core, "second").segments == [["tiles", 64, 127, False]]


async def test_tiles_that_played_nothing_are_right_once_they_play(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    light = tiles(LIFX_EXAMPLE)
    config: dict[str, object] = {
        "devices": [stored_tiles(192, 10)],
        "virtuals": [own_virtual(191, 10, None)],
    }
    async with (
        on_the_network(light) as port,
        started_with(monkeypatch, port, config) as core,
    ):
        own = virtual(core, "own")
        effect = core.effects.create(
            ledfx=core, type="single_color", config=cfg({"color": "#ff0000"})
        )
        own.set_effect(effect)
        await until_lit(light, *[(255, 0, 0)] * 3)
        assert own.config.rows == 24
        assert own.segments == [["tiles", 0, 383, False]]
