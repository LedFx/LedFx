"""Deactivate to black (#2117): when a device's last active virtual stops,
the device sends one black frame before it deactivates. When everything is
paused, each device in use sends one."""

import threading
from collections.abc import Iterator, Mapping
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.configuration.fields import VirtualIdStr
from ledfx.devices import Device, DeviceManager
from ledfx.events import DeviceUpdateEvent, VirtualUpdateEvent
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


def test_pausing_everything_sends_black_once(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames = lamp(ledfx, monkeypatch)
    left = add_virtual(ledfx, "left", "left", [["lamp", 0, 1, False]], effect=SOLID)
    right = add_virtual(ledfx, "right", "right", [["lamp", 2, 3, False]], effect=SOLID)
    left.flush(lit(2))
    right.flush(lit(2))
    sent = len(frames)

    ledfx.virtuals.set_paused(True)
    # Pausing again changes nothing.
    ledfx.virtuals.set_paused(True)

    assert len(frames) == sent + 1 and is_black(frames[-1])
    assert ledfx.devices.get("lamp").is_active()

    ledfx.virtuals.set_paused(False)
    assert len(frames) == sent + 1


def test_the_previews_turn_black_too(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    strip.flush(lit(4))
    ledfx.events.has_listeners.return_value = True
    ledfx.preview_sampler.wants_virtual.return_value = False
    ledfx.preview_sampler.wants_device.return_value = False
    ledfx.events.fire_event.reset_mock()

    ledfx.virtuals.set_paused(True)

    fired = [call.args[0] for call in ledfx.events.fire_event.call_args_list]
    shown = [
        event.pixels
        for event in fired
        if isinstance(event, VirtualUpdateEvent | DeviceUpdateEvent)
    ]
    assert len(shown) == 2 and all(is_black(pixels) for pixels in shown)


def test_pausing_everything_keeps_the_last_frame_when_the_setting_is_off(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledfx.config.flush_on_deactivate = False
    frames = lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    strip.flush(lit(4))

    ledfx.virtuals.set_paused(True)

    assert len(frames) == 1


def test_a_device_in_no_use_sends_nothing_when_everything_pauses(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames = lamp(ledfx, monkeypatch)
    ledfx.virtuals.set_paused(True)
    assert frames == []


def test_black_comes_after_a_frame_that_was_being_drawn(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames = lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    drawing, paused = threading.Event(), threading.Event()

    def draw_a_frame() -> None:
        with strip.lock:
            drawing.set()
            assert paused.wait(5)
            strip.flush(lit(4))

    renderer = threading.Thread(target=draw_a_frame)
    renderer.start()
    assert drawing.wait(5)
    # The loop waits for the frame: let it end once the pause has begun.
    threading.Timer(0.05, paused.set).start()
    ledfx.virtuals.set_paused(True)
    renderer.join(5)

    assert len(frames) == 2 and frames[0].any() and is_black(frames[1])


def test_a_test_pattern_stays_when_everything_pauses(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames = lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    device = ledfx.devices.get("lamp")
    assert isinstance(device, Device)
    device.show_pattern(lit(4))
    strip.flush(np.full((4, 3), 9.0))

    ledfx.virtuals.set_paused(True)
    assert (frames[-1] == lit(4)).all()

    # What shows once it ends is black, not the frame from before the pause.
    device.end_pattern()
    shown = device.assemble_frame()
    assert shown is not None and is_black(shown)


def test_the_previews_are_black_also_under_a_test_pattern(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing gives them another frame when the pattern ends in the pause."""
    lamp(ledfx, monkeypatch)
    add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    ledfx.devices.get("lamp").show_pattern(lit(4))
    ledfx.events.has_listeners.return_value = True
    ledfx.preview_sampler.wants_virtual.return_value = False
    ledfx.preview_sampler.wants_device.return_value = False
    ledfx.events.fire_event.reset_mock()

    ledfx.virtuals.set_paused(True)

    fired = [call.args[0] for call in ledfx.events.fire_event.call_args_list]
    shown = [event.pixels for event in fired if isinstance(event, DeviceUpdateEvent)]
    assert len(shown) == 1 and is_black(shown[0])


def test_a_virtual_made_during_a_pause_waits_for_its_end(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_paused(True)
    new = ledfx.virtuals.create(id="new", config={"name": "new"}, ledfx=ledfx)
    assert new._paused

    ledfx.virtuals.set_paused(False)
    assert not new._paused


def test_a_light_whose_send_fails_leaves_the_others_black(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = ledfx.devices.create(
        id="broken",
        type="dummy",
        config={"name": "broken", "pixel_count": 4},
        context=context_of_core(ledfx),
    )
    monkeypatch.setattr(broken, "flush", MagicMock(side_effect=OSError("gone")))
    frames = lamp(ledfx, monkeypatch)
    for device_id in ("broken", "lamp"):
        add_virtual(
            ledfx,
            f"on-{device_id}",
            device_id,
            [[device_id, 0, 3, False]],
            effect=SOLID,
        )

    ledfx.virtuals.set_paused(True)

    assert len(frames) == 1 and is_black(frames[0])
