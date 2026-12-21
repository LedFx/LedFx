"""LIFX Mirror support: detection, Front/Back virtuals and the buffer scatter.

The Mirror reports a 4x13 matrix, but its 52 buffer positions hold two
interleaved 25-zone rings plus two unused positions. LedFx drives it as a
50-pixel strip (front ring, then back ring reversed so both run the same
way) and scatters each frame into the buffer, so each pixel's colour must
land at the buffer position lifx-async's layout gives its zone.

The end-to-end test swaps the session's emulated Ceiling for a Mirror on
127.0.0.1, so it runs last: after the LIFX API tests in test_apis.py have
deleted the DDP test jig and the Ceiling device that share that address.
"""

import asyncio
import logging
import time
from collections.abc import Coroutine, Iterator
from contextlib import contextmanager
from typing import TypeVar
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
import requests
from lifx.animation import AnimatorStats
from lifx.exceptions import LifxError, LifxTimeoutError
from lifx_emulator import EmulatedLifxServer
from lifx_emulator.devices import EmulatedLifxDevice
from lifx_emulator.factories import create_device
from lifx_emulator.protocol.protocol_types import LightHsbk

from ledfx.devices.lifx import (
    LifxAnimatorOutput,
    LifxDevice,
    mirror_positions,
    numpy_rgb_to_hsbk,
)
from ledfx.devices.output_supervisor import OutputLost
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

BUFFER_SIZE = 4 * 13
UNUSED_POSITIONS = sorted(
    set(range(BUFFER_SIZE))
    - set(MIRROR_LAYOUT.front_positions)
    - set(MIRROR_LAYOUT.back_positions)
)

API = f"http://{SERVER_PATH}/api"
DEVICE_NAME = "CI LIFX Mirror"
DEVICE_ID = "ci-lifx-mirror"
FRONT_ID = f"{DEVICE_ID}-front"
BACK_ID = f"{DEVICE_ID}-back"

HUE_RED = 0
HUE_BLUE = 43690  # 240 degrees as a LIFX uint16 hue


T = TypeVar("T")


def _on_emulator(coro: Coroutine[object, object, T], timeout: float = 5) -> T:
    """Run a coroutine on the emulator's event loop and wait for it."""
    loop = conftest.lifx_emulator_loop
    assert loop is not None
    return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)


def _delete_virtual(virtual_id: str) -> None:
    """Delete a virtual (or device) if it exists; a missing one is fine."""
    requests.delete(f"{API}/virtuals/{virtual_id}", timeout=10)


@pytest.fixture
def emulated_mirror() -> Iterator[EmulatedLifxDevice]:
    """Swap the emulator's Ceiling for a Mirror, and put the Ceiling back after."""
    if conftest.lifx_emulator_server is None:
        pytest.skip("LIFX emulator is not running")
    server: EmulatedLifxServer = conftest.lifx_emulator_server

    # Free 127.0.0.1 in LedFx: one device per IP
    for virtual_id in ("ci-test-jig", "ci-lifx-test"):
        _delete_virtual(virtual_id)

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
        for virtual_id in (FRONT_ID, BACK_ID, DEVICE_ID):
            _delete_virtual(virtual_id)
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
    assert device["id"] == DEVICE_ID
    config = device["config"]
    assert config["lifx_class"] == "MirrorLight"
    assert config["lifx_type"] == "mirror"
    assert config["serial"] == MIRROR_SERIAL
    assert config["pixel_count"] == MIRROR_LAYOUT.zone_count == 50

    # A 25-pixel strip virtual for each ring
    rings = {
        FRONT_ID: (0, 24),
        BACK_ID: (25, 49),
    }
    for virtual_id, (start, end) in rings.items():
        resp = requests.get(f"{API}/virtuals/{virtual_id}", timeout=10)
        assert resp.status_code == 200, resp.text
        virtual = resp.json()[virtual_id]
        assert virtual["auto_generated"] is True
        assert virtual["pixel_count"] == 25
        assert virtual["segments"] == [[DEVICE_ID, start, end, False]]

    # Scatter: each ring's colour lands at its buffer positions, and the
    # two unused positions stay black
    for virtual_id, color in ((FRONT_ID, "#ff0000"), (BACK_ID, "#0000ff")):
        resp = requests.post(
            f"{API}/virtuals/{virtual_id}/effects",
            json={"type": "singleColor", "config": {"color": color}},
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


def _mirror_output() -> tuple[LifxAnimatorOutput, MagicMock]:
    """A Mirror's output, with a mocked Animator."""
    animator = MagicMock()
    animator.pixel_count = BUFFER_SIZE
    animator.send_frame.return_value = AnimatorStats(packets_sent=1, total_time_ms=0.1)
    output = LifxAnimatorOutput(
        MagicMock(), animator, DEVICE_NAME, mirror_positions(MIRROR_LAYOUT)
    )
    return output, animator


def _distinct_zones() -> np.ndarray:
    """A distinct colour per zone, so any misplaced zone shows up."""
    return np.array(
        [[(z * 5) % 256, (z * 11 + 7) % 256, (255 - z * 3) % 256] for z in range(50)],
        dtype=float,
    )


def _scattered(zones: np.ndarray) -> list[tuple[int, int, int, int]]:
    """What the Mirror's buffer should get for zones, front ring then back
    ring reversed."""
    expected = np.zeros((BUFFER_SIZE, 3), dtype=np.uint8)
    for zone, position in enumerate(mirror_positions(MIRROR_LAYOUT)):
        expected[position] = zones[zone]
    return numpy_rgb_to_hsbk(expected)


def test_mirror_flush_scatters_each_zone_to_its_buffer_position():
    output, animator = _mirror_output()
    zones = _distinct_zones()

    output.send(zones)

    sent = animator.send_frame.call_args.args[0]
    assert len(sent) == BUFFER_SIZE
    assert sent == _scattered(zones)
    for position in UNUSED_POSITIONS:
        assert sent[position][2] == 0  # brightness


def test_mirror_flush_with_a_short_frame_leaves_the_rest_black():
    output, animator = _mirror_output()
    front_only = np.full((25, 3), 255.0)

    output.send(front_only)

    sent = animator.send_frame.call_args.args[0]
    assert len(sent) == BUFFER_SIZE
    lit = {p for p, (_, _, brightness, _) in enumerate(sent) if brightness > 0}
    assert lit == set(MIRROR_LAYOUT.front_positions)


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
def a_mirror_and_an_animator(for_matrix: AsyncMock) -> Iterator[None]:
    """A FakeMirror on the network, whose Animator is for_matrix's."""
    with (
        a_mirror_on_the_network(),
        patch("ledfx.devices.lifx.Animator.for_matrix", for_matrix),
    ):
        yield


def mirror_device() -> LifxDevice:
    config = LifxDevice.Config.model_validate(
        {"name": DEVICE_NAME, "ip_address": "127.0.0.1"}
    )
    return LifxDevice(device_context(), config)


async def test_connecting_a_mirror_streams_each_zone_to_its_buffer_position():
    animator = MagicMock(canvas_width=4, canvas_height=13, pixel_count=BUFFER_SIZE)
    animator.send_frame.return_value = AnimatorStats(packets_sent=1, total_time_ms=0.1)
    with a_mirror_and_an_animator(AsyncMock(return_value=animator)):
        device = mirror_device()
        await device.async_initialize()
        device.activate()
        await settle(device)
        zones = _distinct_zones()
        device.flush(zones)
        assert device.online
        assert device.config.pixel_count == MIRROR_LAYOUT.zone_count
        assert MIRRORS.powered == [True]
        assert animator.send_frame.call_args.args[0] == _scattered(zones)
        await device.async_shutdown()
    animator.close.assert_called_once()
    assert MIRRORS.powered == [True, False]
    assert MIRRORS.closed == 1


async def test_a_failed_mirror_connection_closes_the_mirror_and_sends_nothing():
    for_matrix = AsyncMock(side_effect=LifxError("no reply"))
    with a_mirror_and_an_animator(for_matrix):
        device = mirror_device()
        device.activate()
        await settle(device)
        device.flush(_distinct_zones())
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
    for_matrix = AsyncMock(side_effect=LifxTimeoutError("no response"))
    with (
        caplog.at_level(logging.WARNING),
        a_mirror_and_an_animator(for_matrix),
    ):
        device = mirror_device()
        device.activate()
        await settle(device)
        await device.async_shutdown()

    record = _connect_warning(caplog)
    assert "Animator creation failed: no response" in record.getMessage()
    assert not record.exc_info


async def test_an_unexpected_connection_error_keeps_its_traceback(
    caplog: pytest.LogCaptureFixture,
):
    for_matrix = AsyncMock(side_effect=LifxError("no reply"))
    with (
        caplog.at_level(logging.WARNING),
        a_mirror_and_an_animator(for_matrix),
    ):
        device = mirror_device()
        device.activate()
        await settle(device)
        await device.async_shutdown()

    assert _connect_warning(caplog).exc_info


def test_a_frame_send_timeout_loses_the_output_without_a_log_per_frame(
    caplog: pytest.LogCaptureFixture,
):
    output, animator = _mirror_output()
    animator.send_frame.side_effect = LifxTimeoutError("no response")

    with (
        caplog.at_level(logging.WARNING, logger="ledfx.devices.lifx"),
        pytest.raises(OutputLost, match="no response"),
    ):
        output.send(np.full((50, 3), 255.0))

    # The supervisor warns about the loss, once.
    assert [r for r in caplog.records if r.name == "ledfx.devices.lifx"] == []
