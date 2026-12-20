"""Deactivate to black (#2117): when a device's last active virtual stops,
the device sends one black frame before it deactivates."""

from collections.abc import Iterator, Mapping
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.configuration.fields import VirtualIdStr
from ledfx.devices import Device, DeviceManager
from ledfx.virtuals import Virtual
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import (
    add_virtual,
    install_virtuals,
    no_render,
    stop_virtuals,
)

SOLID: Mapping[str, object] = {"type": "singleColor", "config": {}}


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    monkeypatch.setattr(Virtual, "thread_function", no_render)
    core = install_virtuals(fake_ledfx({"flush_on_deactivate": True}))
    core.devices = DeviceManager(core, context_of_core(core))
    yield core
    stop_virtuals(core)


def lamp(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> list[NDArray[np.float64]]:
    """A 4 px dummy device "lamp"; returns the frames it flushes."""
    device = ledfx.devices.create(
        id="lamp",
        type="dummy",
        config={"name": "lamp", "pixel_count": 4},
        context=context_of_core(ledfx),
    )
    assert isinstance(device, Device)
    frames: list[NDArray[np.float64]] = []

    def record(data: NDArray[np.float64]) -> None:
        frames.append(data.copy())

    monkeypatch.setattr(device, "flush", record)
    return frames


def lit(pixel_count: int) -> NDArray[np.float64]:
    return np.full((pixel_count, 3), 200.0)


def is_black(frame: NDArray[np.float64]) -> bool:
    return frame.shape == (4, 3) and not frame.any()


def test_pausing_the_last_virtual_sends_black(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames = lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    strip.flush(lit(4))
    assert len(frames) == 1 and frames[0].any()

    ledfx.virtuals.set_active(VirtualIdStr("strip"), False)

    assert not ledfx.devices.get("lamp").is_active()
    assert len(frames) == 2 and is_black(frames[1])


def test_pausing_keeps_the_last_frame_when_deactivate_to_black_is_off(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledfx.config.flush_on_deactivate = False
    frames = lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    strip.flush(lit(4))

    ledfx.virtuals.set_active(VirtualIdStr("strip"), False)

    assert not ledfx.devices.get("lamp").is_active()
    assert len(frames) == 1


def test_clearing_the_effect_sends_black_once(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # clear_frame flushes its own black frame before it deactivates.
    frames = lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    strip.flush(lit(4))

    ledfx.virtuals.clear_all_effects([VirtualIdStr("strip")])

    assert not ledfx.devices.get("lamp").is_active()
    assert len(frames) == 2 and is_black(frames[1])


def test_a_virtual_still_running_keeps_the_device_and_its_frames(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames = lamp(ledfx, monkeypatch)
    left = add_virtual(ledfx, "left", "left", [["lamp", 0, 1, False]], effect=SOLID)
    right = add_virtual(ledfx, "right", "right", [["lamp", 2, 3, False]], effect=SOLID)
    left.flush(lit(2))
    right.flush(lit(2))
    sent = len(frames)

    # right still runs and flushes the cleared half
    ledfx.virtuals.set_active(VirtualIdStr("left"), False)
    assert ledfx.devices.get("lamp").is_active()
    assert len(frames) == sent

    right.flush(lit(2))
    assert not frames[-1][:2].any() and frames[-1][2:].all()

    # one black frame, none left over from left's pause
    ledfx.virtuals.clear_all_effects([VirtualIdStr("right")])
    assert not ledfx.devices.get("lamp").is_active()
    assert len(frames) == sent + 2 and is_black(frames[-1])


def test_a_clear_during_a_send_is_not_counted_as_sent(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The render thread sends a lit frame; while it is being sent, the loop
    # clears the virtual's segment. That frame was composed before the
    # clear, so the black is still owed.
    frames = lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    device = ledfx.devices.get("lamp")
    assert isinstance(device, Device)

    def send_while_cleared(data: NDArray[np.float64]) -> None:
        frames.append(data.copy())
        if len(frames) == 1:
            device.clear_virtual_segments(strip.id)

    monkeypatch.setattr(device, "flush", send_while_cleared)
    strip.flush(lit(4))
    assert len(frames) == 1 and frames[0].any()

    device.flush_cleared_frame()

    assert len(frames) == 2 and is_black(frames[1])
