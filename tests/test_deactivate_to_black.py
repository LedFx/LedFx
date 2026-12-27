"""Deactivate to black (#2117): when a device's last active virtual stops,
the device sends one black frame before it deactivates. When everything is
paused, each device in use sends one."""

import asyncio
import threading
from collections.abc import Iterator, Mapping
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import Scene
from ledfx.devices import Device
from ledfx.effects import Effect
from ledfx.events import DeviceUpdateEvent, VirtualUpdateEvent
from ledfx.scenes import SceneManager
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.device_core import add_device, core_without_a_loop
from tests.test_utilities.virtuals_core import (
    add_virtual,
)

STRIP = VirtualId("strip")

SOLID: Mapping[str, object] = {"type": "single_color", "config": {}}


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    with core_without_a_loop(monkeypatch, {"flush_on_deactivate": True}) as core:
        yield core


def lamp(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> list[NDArray[np.float64]]:
    """A 4 px dummy device "lamp"; returns the frames it flushes."""
    device = add_device(ledfx, "lamp", {"pixel_count": 4})
    frames: list[NDArray[np.float64]] = []

    def record(data: NDArray[np.float64]) -> None:
        frames.append(data.copy())

    monkeypatch.setattr(device, "flush", record)
    return frames


def lit(pixel_count: int) -> NDArray[np.float64]:
    return np.full((pixel_count, 3), 200.0)


def is_black(frame: NDArray[np.floating]) -> bool:
    return frame.shape == (4, 3) and not frame.any()


def test_pausing_the_last_virtual_sends_black(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames = lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    strip.take_transition("None", 0)
    strip.flush(lit(4))
    assert len(frames) == 1 and frames[0].any()

    ledfx.virtuals.set_active(STRIP, False)

    assert not ledfx.devices.get("lamp").is_active()
    assert len(frames) == 2 and is_black(frames[1])


def test_pausing_keeps_the_last_frame_when_deactivate_to_black_is_off(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledfx.config.flush_on_deactivate = False
    frames = lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    strip.flush(lit(4))

    ledfx.virtuals.set_active(STRIP, False)

    assert not ledfx.devices.get("lamp").is_active()
    assert len(frames) == 1


def test_clearing_the_effect_sends_black_once(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # clear_frame flushes its own black frame before it deactivates.
    frames = lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    strip.flush(lit(4))

    ledfx.virtuals.clear_all_effects([STRIP])

    assert not ledfx.devices.get("lamp").is_active()
    assert len(frames) == 2 and is_black(frames[1])


def test_a_virtual_still_running_keeps_the_device_and_its_frames(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames = lamp(ledfx, monkeypatch)
    left = add_virtual(ledfx, "left", "left", [["lamp", 0, 1, False]], effect=SOLID)
    right = add_virtual(ledfx, "right", "right", [["lamp", 2, 3, False]], effect=SOLID)
    left.take_transition("None", 0)
    left.flush(lit(2))
    right.flush(lit(2))
    sent = len(frames)

    # right still runs and flushes the cleared half
    ledfx.virtuals.set_active(VirtualId("left"), False)
    assert ledfx.devices.get("lamp").is_active()
    assert len(frames) == sent

    right.flush(lit(2))
    assert not frames[-1][:2].any() and frames[-1][2:].all()

    # one black frame, none left over from left's pause
    ledfx.virtuals.clear_all_effects([VirtualId("right")])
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
            device.turn_unused_pixels_black()

    monkeypatch.setattr(device, "flush", send_while_cleared)
    strip.flush(lit(4))
    assert len(frames) == 1 and frames[0].any()

    device.flush_cleared_frame()

    assert len(frames) == 2 and is_black(frames[1])


def scene(ledfx: MagicMock, *lights: str) -> None:
    """Make and start a scene that lights these, one after the other."""
    ledfx.scenes = SceneManager(ledfx)
    ledfx.config.scenes["scene"] = Scene.model_validate(
        {"name": "Scene", "virtuals": dict.fromkeys(lights, SOLID)}
    )
    ledfx.scenes.activate("scene")


def draw_after_each_start(ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    """Once a light has started, each one that runs is drawn, as the drawing
    thread may do at any time."""
    set_effect = ledfx.virtuals.set_effect

    def set_and_draw(*args: object, **options: object) -> None:
        set_effect(*args, **options)
        for virtual in ledfx.virtuals.values():
            if virtual.runs:
                virtual.flush(lit(virtual.pixel_count))

    monkeypatch.setattr(ledfx.virtuals, "set_effect", set_and_draw)


def test_a_scene_that_lights_the_parts_of_a_light_has_no_black_between(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames = lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    add_virtual(ledfx, "left", "left", [["lamp", 0, 1, False]])
    add_virtual(ledfx, "right", "right", [["lamp", 2, 3, False]])
    strip.flush(lit(4))
    draw_after_each_start(ledfx, monkeypatch)

    scene(ledfx, "left", "right")

    assert ledfx.devices.get("lamp").active_virtuals == ["left", "right"]
    assert len(frames) > 2 and all(frame.all() for frame in frames)


def test_a_device_that_changes_hands_in_a_scene_stays_on(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames = lamp(ledfx, monkeypatch)
    add_device(ledfx, "desk", {"pixel_count": 4})
    both: list[list[object]] = [["desk", 0, 3, False], ["lamp", 0, 3, False]]
    group = add_virtual(ledfx, "group", "group", both, effect=SOLID)
    add_virtual(ledfx, "on-desk", "desk", [["desk", 0, 3, False]])
    add_virtual(ledfx, "on-lamp", "lamp", [["lamp", 0, 3, False]])
    group.flush(lit(8))
    draw_after_each_start(ledfx, monkeypatch)

    scene(ledfx, "on-desk", "on-lamp")

    assert ledfx.devices.get("lamp").is_active()
    assert len(frames) > 1 and all(frame.all() for frame in frames)


def test_a_scene_without_the_setting_still_starts_a_device_in_no_use_anew(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Between the two lights, nothing uses the lamp. What it showed before is not
    to stay on the LEDs that the scene leaves unlit."""
    ledfx.config.flush_on_deactivate = False
    frames = lamp(ledfx, monkeypatch)
    add_device(ledfx, "desk", {"pixel_count": 4})
    both: list[list[object]] = [["desk", 0, 3, False], ["lamp", 0, 3, False]]
    group = add_virtual(ledfx, "group", "group", both, effect=SOLID)
    add_virtual(ledfx, "on-desk", "desk", [["desk", 0, 1, False]])
    on_lamp = add_virtual(ledfx, "on-lamp", "lamp", [["lamp", 0, 1, False]])
    group.flush(lit(8))

    scene(ledfx, "on-desk", "on-lamp")
    on_lamp.flush(lit(2))

    assert frames[-1][:2].all() and not frames[-1][2:].any()


def test_what_a_scene_leaves_unlit_is_black_after_it(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also when the light that was to have the pixels refuses to start."""
    frames = lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    add_virtual(ledfx, "left", "left", [["lamp", 0, 1, False]])
    right = add_virtual(ledfx, "right", "right", [["lamp", 2, 3, False]])
    strip.flush(lit(4))
    monkeypatch.setattr(right, "set_effect", MagicMock(side_effect=ValueError("no")))

    scene(ledfx, "left", "right")
    ledfx.virtuals.get("left").flush(lit(2))

    assert frames[-1][:2].all() and not frames[-1][2:].any()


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


async def test_a_pause_does_not_wait_for_a_frame_that_is_being_drawn(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It may hang. What it still sends when it ends is followed by black."""
    ledfx.loop = asyncio.get_running_loop()
    frames = lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    drawing, let_go = threading.Event(), threading.Event()

    def draw_a_frame() -> None:
        with strip.lock:
            drawing.set()
            let_go.wait(5)
            strip.flush(lit(4))

    renderer = threading.Thread(target=draw_a_frame)
    renderer.start()
    assert drawing.wait(5)

    ledfx.virtuals.set_paused(True)
    assert not let_go.is_set() and renderer.is_alive()
    assert len(frames) == 1 and is_black(frames[0])

    let_go.set()
    async with asyncio.timeout(5):
        while len(frames) < 3:
            await asyncio.sleep(0.01)
    assert frames[1].any() and is_black(frames[2])
    # Once is enough.
    await asyncio.sleep(0.2)
    assert len(frames) == 3


async def test_black_follows_a_frame_that_ends_while_the_black_is_sent(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledfx.loop = asyncio.get_running_loop()
    frames = lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    drawing, black_is_sent = threading.Event(), threading.Event()

    def draw_a_frame() -> None:
        with strip.lock:
            drawing.set()
            black_is_sent.wait(5)
            strip.flush(lit(4))

    renderer = threading.Thread(target=draw_a_frame)

    def record(data: NDArray[np.float64]) -> None:
        frames.append(data.copy())
        if threading.current_thread() is not renderer and not black_is_sent.is_set():
            black_is_sent.set()
            renderer.join(5)

    monkeypatch.setattr(ledfx.devices.get("lamp"), "flush", record)
    renderer.start()
    assert drawing.wait(5)

    ledfx.virtuals.set_paused(True)
    await asyncio.sleep(0.2)

    assert len(frames) == 3 and frames[1].any() and is_black(frames[2])


@pytest.mark.parametrize("meanwhile", ["nothing", "a color", "switched off"])
async def test_what_follows_when_the_frame_has_ended(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, meanwhile: str
) -> None:
    """Black in the previews too, unless the light got a color of its own or
    was switched off since the pause."""
    ledfx.loop = asyncio.get_running_loop()
    frames = lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    held, let_go = threading.Event(), threading.Event()

    def hold_the_lock() -> None:
        with strip.lock:
            held.set()
            let_go.wait(5)

    renderer = threading.Thread(target=hold_the_lock)
    renderer.start()
    assert held.wait(5)
    ledfx.virtuals.set_paused(True)
    let_go.set()
    renderer.join(5)

    # Before the loop has looked again.
    if meanwhile == "a color":
        ledfx.virtuals.force_color(STRIP, "#ff0000")
    elif meanwhile == "switched off":
        ledfx.virtuals.set_active(STRIP, False)
    sent = len(frames)
    previews = MagicMock()
    monkeypatch.setattr(strip, "_fire_update_event", previews)
    await asyncio.sleep(0.2)

    again = 1 if meanwhile == "nothing" else 0
    assert len(frames) == sent + again
    assert previews.call_count == again
    assert frames[-1].any() == (meanwhile == "a color")
    # The look at the frame gave the lock back: the light can be drawn.
    assert strip.lock.acquire(timeout=1)
    strip.lock.release()


async def test_no_black_comes_late_once_ledfx_goes_on(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledfx.loop = asyncio.get_running_loop()
    frames = lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    held, let_go = threading.Event(), threading.Event()

    def hold_the_lock() -> None:
        with strip.lock:
            held.set()
            let_go.wait(5)

    renderer = threading.Thread(target=hold_the_lock)
    renderer.start()
    assert held.wait(5)
    ledfx.virtuals.set_paused(True)

    ledfx.virtuals.set_paused(False)
    let_go.set()
    renderer.join(5)
    strip.flush(lit(4))
    await asyncio.sleep(0.2)

    assert frames[-1].any()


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


def test_a_device_says_what_it_shows(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """For a preview that starts between two frames."""
    lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    strip.take_transition("None", 0)
    device = ledfx.devices.get("lamp")
    assert isinstance(device, Device)
    strip.flush(lit(4))

    shown = device.shown_frame()
    assert shown is not None
    assert shown.tolist() == lit(4).tolist()
    shown[:] = 0  # a copy, which the next frame does not write to either
    device.show_pattern(np.full((4, 3), 50.0))
    pattern = device.shown_frame()
    device.end_pattern()
    after = device.shown_frame()
    ledfx.virtuals.set_active(STRIP, False)

    assert pattern is not None and pattern.tolist() == [[50.0] * 3] * 4
    assert after is not None and after.tolist() == lit(4).tolist()
    assert device.shown_frame() is None


def test_a_pause_while_an_effect_fades_out_keeps_what_is_shown(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledfx.config.flush_on_deactivate = False
    lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    effect = strip.active_effect
    assert isinstance(effect, Effect)
    effect.pixels = lit(4)  # it draws in a time of its own
    ledfx.virtuals.clear_effect(strip.id)
    strip.assembled_frame = strip.assemble_frame()
    strip._fire_update_event()
    shown = strip.shown_frame()

    ledfx.virtuals.set_paused(True)  # which goes on with the fade, unseen
    for _ in range(5):
        strip.assembled_frame = strip.assemble_frame()

    assert shown is not None and shown.any()
    after = strip.shown_frame()
    assert after is not None and after.tolist() == shown.tolist()
    after[:] = 0  # a copy: the caller may do with it what it likes
    again = strip.shown_frame()
    assert again is not None and again.any()


def test_a_preview_that_starts_while_everything_is_paused_is_black(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    lamp(ledfx, monkeypatch)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    strip.assembled_frame = lit(4)
    strip.flush()
    strip._fire_update_event()

    ledfx.virtuals.set_paused(True)

    device = ledfx.devices.get("lamp")
    assert isinstance(device, Device)
    for shown in (strip.shown_frame(), device.shown_frame()):
        assert shown is not None and is_black(shown)
