"""LIFX Mirror support: detection, Front/Back virtuals and the buffer scatter.

The Mirror reports a 4x13 matrix, but its 52 buffer positions hold two
interleaved 25-zone rings plus two unused positions. LedFx drives it as a
50-pixel strip (front ring, then back ring reversed so both run the same
way) and scatters each frame into the buffer, so each pixel's color must
land at the buffer position lifx-async's layout gives its zone.

The end-to-end test swaps the session's emulated Ceiling for a Mirror on
127.0.0.1, so it runs last: after the LIFX API tests in test_apis.py have
deleted the DDP test jig and the Ceiling device that share that address.
"""

import asyncio
import logging
import time
from collections.abc import Coroutine, Generator, Iterator
from contextlib import contextmanager
from typing import TypeVar
from unittest.mock import AsyncMock, patch

import numpy as np
import pytest
import requests
from lifx.exceptions import LifxError, LifxTimeoutError
from lifx_emulator import EmulatedLifxServer
from lifx_emulator.devices import EmulatedLifxDevice
from lifx_emulator.factories import create_device
from lifx_emulator.protocol.protocol_types import LightHsbk

from ledfx.devices.lifx import LedOrder, LifxDevice, mirror_positions
from tests import conftest
from tests.test_utilities.consts import SERVER_PATH
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import settle
from tests.test_utilities.fake_lifx import (
    MIRROR_LAYOUT,
    MIRROR_PRODUCT_ID,
    MIRROR_SERIAL,
    MIRRORS,
    a_mirror_on_the_network,
)
from tests.test_utilities.test_utils import delete_virtuals

BUFFER_SIZE = 4 * 13
UNUSED_POSITIONS = sorted(
    set(range(BUFFER_SIZE))
    - set(MIRROR_LAYOUT.front_positions)
    - set(MIRROR_LAYOUT.back_positions)
)

API = f"http://{SERVER_PATH}/api"
DEVICE_NAME = "CI LIFX Mirror"
FRONT_NAME = f"{DEVICE_NAME}-Front"
BACK_NAME = f"{DEVICE_NAME}-Back"

HUE_RED = 0
HUE_BLUE = 43690  # 240 degrees as a LIFX uint16 hue


T = TypeVar("T")


def _on_emulator(coro: Coroutine[object, object, T], timeout: float = 5) -> T:
    """Run a coroutine on the emulator's event loop and wait for it."""
    loop = conftest.lifx_emulator_loop
    assert loop is not None
    return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)


@pytest.fixture
def emulated_mirror(live_ledfx: None) -> Iterator[EmulatedLifxDevice]:
    """Swap the emulator's Ceiling for a Mirror, and put the Ceiling back after."""
    if conftest.lifx_emulator_server is None:
        pytest.skip("LIFX emulator is not running")
    server: EmulatedLifxServer = conftest.lifx_emulator_server

    # Free 127.0.0.1 in LedFx: one device per IP
    delete_virtuals(SERVER_PATH, ["CI Test Jig", "CI LIFX Test"])

    async def swap_in() -> EmulatedLifxDevice:
        await server.remove_device(conftest.LIFX_TEST_SERIAL)
        mirror = create_device(product_id=MIRROR_PRODUCT_ID, serial=MIRROR_SERIAL)
        server.add_device(mirror)
        return mirror

    async def swap_out() -> None:
        await server.remove_device(MIRROR_SERIAL)
        server.add_device(
            create_device(
                product_id=176,
                serial=conftest.LIFX_TEST_SERIAL,
                tile_count=1,
                tile_width=conftest.LIFX_TEST_MATRIX_WIDTH,
                tile_height=conftest.LIFX_TEST_MATRIX_HEIGHT,
            )
        )

    mirror = _on_emulator(swap_in())
    try:
        yield mirror
    finally:
        delete_virtuals(SERVER_PATH, [FRONT_NAME, BACK_NAME, DEVICE_NAME])
        _on_emulator(swap_out())


def _buffer(mirror: EmulatedLifxDevice) -> list[LightHsbk]:
    """The Mirror's visible buffer, in Set64 position order."""
    return list(mirror.state.tile_devices[0]["colors"])


def _rings_show(buffer: list[LightHsbk]) -> bool:
    """True once the front is red, the back is blue and unused positions are off."""
    front = [buffer[p] for p in MIRROR_LAYOUT.front_positions]
    back = [buffer[p] for p in MIRROR_LAYOUT.back_positions]
    unused = [buffer[p] for p in UNUSED_POSITIONS]
    return (
        all(c.brightness > 0 and c.hue == HUE_RED for c in front)
        and all(c.brightness > 0 and abs(c.hue - HUE_BLUE) <= 1 for c in back)
        and all(c.brightness == 0 for c in unused)
    )


@pytest.mark.order("last")
def test_mirror_end_to_end(emulated_mirror: EmulatedLifxDevice) -> None:
    # Detection: a Mirror is a 50-zone "mirror" device, not a 4x13 matrix
    resp = requests.post(
        f"{API}/devices",
        json={
            "type": "lifx",
            "config": {
                "name": DEVICE_NAME,
                "ip_address": "127.0.0.1",
                "port": conftest.lifx_emulator_port,
            },
        },
        timeout=30,
    )
    assert resp.status_code == 200, resp.text
    device = resp.json()["device"]
    config = device["config"]
    assert config["lifx_class"] == "MirrorLight"
    assert config["lifx_type"] == "mirror"
    assert config["serial"] == MIRROR_SERIAL
    assert config["pixel_count"] == MIRROR_LAYOUT.zone_count == 50

    # A 25-pixel strip virtual for each ring
    virtuals = requests.get(f"{API}/virtuals", timeout=10).json()["virtuals"]
    by_name = {virtual["config"]["name"]: virtual for virtual in virtuals.values()}
    rings = {
        FRONT_NAME: (0, 24),
        BACK_NAME: (25, 49),
    }
    for name, (start, end) in rings.items():
        virtual = by_name[name]
        assert virtual["auto_generated"] is True
        assert virtual["pixel_count"] == 25
        assert virtual["segments"] == [[device["id"], start, end, False]]

    # Scatter: each ring's color lands at its buffer positions, and the
    # two unused positions stay black
    for name, color in ((FRONT_NAME, "#ff0000"), (BACK_NAME, "#0000ff")):
        resp = requests.post(
            f"{API}/virtuals/{by_name[name]['id']}/effects",
            json={"type": "single_color", "config": {"color": color}},
            timeout=10,
        )
        assert resp.status_code == 200, resp.text

    deadline = time.monotonic() + 10
    while not _rings_show(_buffer(emulated_mirror)):
        if time.monotonic() > deadline:
            pytest.fail(
                f"Mirror buffer never showed red/blue rings: {_buffer(emulated_mirror)}"
            )
        time.sleep(0.1)


BUFFER_ORDER = LedOrder(tile_size=(4, 13), places=tuple(range(BUFFER_SIZE)))


def test_each_buffer_position_shows_its_zone_and_the_unused_ones_stay_dark():
    pixels = BUFFER_ORDER.mirror_pixels(MIRROR_LAYOUT)
    for zone, position in enumerate(mirror_positions(MIRROR_LAYOUT)):
        assert pixels[position] == zone
    dark = [position for position, pixel in enumerate(pixels) if pixel is None]
    assert dark == UNUSED_POSITIONS


def test_a_mirror_maps_each_zone_to_its_buffer_position():
    # Front zones 0-24, then back zones 49-25 so both rings run the same way
    assert mirror_positions(MIRROR_LAYOUT).tolist() == list(
        MIRROR_LAYOUT.front_positions + MIRROR_LAYOUT.back_positions[::-1]
    )


def test_a_mirror_runs_both_rings_in_the_same_direction():
    positions = mirror_positions(MIRROR_LAYOUT)
    # Columns 0-1 carry the front ring and columns 2-3 the back ring, so
    # pixel k of each ring must sit in the same row, two columns apart
    for k in range(25):
        front_row, front_col = divmod(int(positions[k]), 4)
        back_row, back_col = divmod(int(positions[25 + k]), 4)
        assert (back_row, back_col) == (front_row, front_col + 2), k


@contextmanager
def a_mirror_whose_layout(read: AsyncMock) -> Generator[None, None, None]:
    """A FakeMirror on the network, whose LedOrder read reads."""
    with (
        a_mirror_on_the_network(),
        patch("ledfx.devices.lifx.read_led_order", read),
    ):
        yield


def mirror_device() -> LifxDevice:
    config = LifxDevice.Config.model_validate(
        {"name": DEVICE_NAME, "ip_address": "127.0.0.1"}
    )
    return LifxDevice(device_context(), config)


async def test_a_mirror_is_powered_on_and_off_with_its_stream():
    with a_mirror_whose_layout(AsyncMock(return_value=BUFFER_ORDER)):
        device = mirror_device()
        await device.async_initialize()
        device.activate()
        await settle(device)
        assert device.online
        assert device.config.pixel_count == MIRROR_LAYOUT.zone_count
        assert MIRRORS.powered == [True]
        await device.async_shutdown()
    assert MIRRORS.powered == [True, False]
    assert MIRRORS.closed == 1


async def test_a_failed_mirror_connection_closes_the_mirror_and_sends_nothing():
    read = AsyncMock(side_effect=LifxError("no reply"))
    with a_mirror_whose_layout(read):
        device = mirror_device()
        device.activate()
        await settle(device)
        device.flush(np.full((device.pixel_count, 3), 255.0))
        assert not device.online
        assert MIRRORS.closed == 1
        await device.async_shutdown()


def _connect_warning(caplog: pytest.LogCaptureFixture) -> logging.LogRecord:
    (record,) = [
        r
        for r in caplog.records
        if r.name == "ledfx.devices.output_supervisor" and r.levelno == logging.WARNING
    ]
    return record


async def test_an_unreachable_device_logs_one_line_without_a_traceback(
    caplog: pytest.LogCaptureFixture,
):
    read = AsyncMock(side_effect=LifxTimeoutError("no response"))
    with (
        caplog.at_level(logging.WARNING),
        a_mirror_whose_layout(read),
    ):
        device = mirror_device()
        device.activate()
        await settle(device)
        await device.async_shutdown()

    record = _connect_warning(caplog)
    assert "could not read its layout: no response" in record.getMessage()
    assert not record.exc_info


async def test_an_unexpected_connection_error_keeps_its_traceback(
    caplog: pytest.LogCaptureFixture,
):
    read = AsyncMock(side_effect=LifxError("no reply"))
    with (
        caplog.at_level(logging.WARNING),
        a_mirror_whose_layout(read),
    ):
        device = mirror_device()
        device.activate()
        await settle(device)
        await device.async_shutdown()

    assert _connect_warning(caplog).exc_info
