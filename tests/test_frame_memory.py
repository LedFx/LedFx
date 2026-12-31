"""On Windows, the frames of a very large light use the same memory again and again, but
never that of a frame which something still reads. The tests have it so on all systems."""

import gc
from collections.abc import Callable, Iterator
from typing import cast

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.devices import Device
from ledfx.effects.utils.frame_memory import KEPT, FrameMemory
from ledfx.events import Event, VirtualUpdateEvent
from ledfx.virtuals import Virtual
from tests.test_utilities.drawn_room import STRIP, DrawnRoom, drawn_room
from tests.test_utilities.virtuals_core import cfg

Pixels = NDArray[np.floating]

LARGE = 5000  # LEDs


@pytest.fixture(autouse=True)
def memory_is_used_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "ledfx.effects.utils.frame_memory.USED_AGAIN_FROM", LARGE * 3 * 8
    )


def lit(level: float, leds: int = LARGE) -> Pixels:
    return np.full((leds, 3), level)


def place_of(pixels: Pixels) -> int:
    """Where in memory it begins."""
    return pixels.__array_interface__["data"][0]


# ---- the memory


def test_the_next_copy_gets_the_memory_of_one_that_is_gone() -> None:
    memory = FrameMemory()
    copy = memory.copy_of(lit(1))
    place = place_of(copy)
    del copy

    following = memory.copy_of(lit(2))

    assert place_of(following) == place
    np.testing.assert_array_equal(following, lit(2))


PARTS: dict[str, Callable[[Pixels], object]] = {
    "all of it": lambda copy: copy,
    "some LEDs": lambda copy: copy[5:20],
    "a part of a part": lambda copy: copy[::-1][:, 1][3:],
    "in another shape": lambda copy: copy.reshape(-1),
    "as bytes for a library": memoryview,
    "in another type": lambda copy: copy.view(np.uint8),
}


@pytest.mark.parametrize("part", PARTS)
def test_nothing_writes_over_a_copy_that_is_kept(part: str) -> None:
    memory = FrameMemory()
    kept = PARTS[part](memory.copy_of(np.random.default_rng(1).random((LARGE, 3))))
    before = np.array(kept)

    for level in range(3 * KEPT):
        memory.copy_of(lit(level))

    np.testing.assert_array_equal(np.array(kept), before)


def test_a_light_of_another_size_gets_other_memory() -> None:
    memory = FrameMemory()
    for leds in (LARGE, 2 * LARGE, LARGE + 1):
        for level in (1, 2, 3):
            np.testing.assert_array_equal(
                memory.copy_of(lit(level, leds)), lit(level, leds)
            )


def test_it_keeps_no_more_than_a_few() -> None:
    memory = FrameMemory()
    late = [memory.copy_of(lit(1)) for _ in range(5 * KEPT)]
    late.clear()
    gc.collect()
    assert len(memory._free) == KEPT


# ---- everything that reads a frame, on a light that goes on


def turn_blue(light: Virtual) -> None:
    effect = light.running_effect
    assert effect is not None
    effect.update_config({"color": "#0000ff"})


@pytest.fixture
def room(monkeypatch: pytest.MonkeyPatch) -> Iterator[DrawnRoom]:
    for room in drawn_room(monkeypatch, pixels=LARGE):
        # A mock keeps all that it is called with.
        room.core.events.has_listeners.return_value = False
        room.core.preview_sampler.wants_virtual.return_value = False
        room.core.preview_sampler.wants_device.return_value = False
        room.core.events.fire_event.reset_mock()
        room.core.preview_sampler.submit.reset_mock()
        yield room


def of_an_event(room: DrawnRoom, light: Virtual) -> Pixels:
    """It comes on the loop, which can be late."""
    events = room.core.events

    def is_heard(kind: str) -> bool:
        return kind == Event.VIRTUAL_UPDATE

    events.has_listeners.side_effect = is_heard
    room.draw(1 / 60)
    events.has_listeners.side_effect = None
    event = events.fire_event.call_args.args[0]
    events.fire_event.reset_mock()
    assert isinstance(event, VirtualUpdateEvent)
    return event.pixels


def of_a_preview(room: DrawnRoom, light: Virtual) -> Pixels:
    """It waits for its turn, and a thread of its own makes the picture."""
    sampler = room.core.preview_sampler
    sampler.wants_virtual.return_value = True
    room.draw(1 / 60)
    sampler.wants_virtual.return_value = False
    pixels = sampler.submit.call_args.args[2]
    sampler.submit.reset_mock()
    return pixels


def of_the_device(room: DrawnRoom, light: Virtual) -> Pixels:
    """What a sender sends is a copy of this."""
    device = cast(Device, room.core.devices.get("lamp"))
    assert device._pixels is not None
    assert not np.shares_memory(device._pixels, light.assembled_frame)
    return device._pixels.copy()


# What has a frame, or a part of it, while the light draws the next ones.
READERS: dict[str, Callable[[DrawnRoom, Virtual], Pixels | None]] = {
    "a Blender": lambda _room, light: light.undimmed_frame,
    "Radial": lambda _room, light: light.assembled_frame,
    "an event": of_an_event,
    "a preview": of_a_preview,
    "a device": of_the_device,
    "a preview that starts": lambda _room, light: light.shown_frame(),
}


@pytest.mark.parametrize("reader", READERS)
def test_a_reader_can_take_its_time(room: DrawnRoom, reader: str) -> None:
    light = room.core.virtuals.get_or_raise(STRIP)
    red = np.tile((255, 0, 0), (LARGE, 1))
    frame = READERS[reader](room, light)
    assert frame is not None

    turn_blue(light)
    places = set[int]()
    for _ in range(30):
        room.draw(1 / 60)
        assert light.assembled_frame is not None
        places.add(place_of(light.assembled_frame))

    assert light.assembled_frame[0].tolist() == [0, 0, 255]
    np.testing.assert_array_equal(frame, red)
    assert len(places) <= 3, "the frames use the same memory again"


def test_a_pause_keeps_what_the_light_shows(room: DrawnRoom) -> None:
    """The light draws on meanwhile, unseen."""
    room.core.config.flush_on_deactivate = False
    light = room.core.virtuals.get_or_raise(STRIP)
    room.core.virtuals.set_paused(True)
    turn_blue(light)
    room.draw(0.5)

    shown = light.shown_frame()

    assert shown is not None
    np.testing.assert_array_equal(shown, np.tile((255, 0, 0), (LARGE, 1)))


def test_both_effects_of_a_transition_have_their_own(room: DrawnRoom) -> None:
    light = room.core.virtuals.get_or_raise(STRIP)
    light.take_transition("Add", 1)
    room.core.virtuals.set_effect(STRIP, "single_color", cfg({"color": "#0000ff"}))
    room.take_frames()

    room.draw(0.5)

    for frame in room.take_frames():
        red, _, blue = frame[0]
        assert red + blue == pytest.approx(255) and 0 < blue < 255
        np.testing.assert_array_equal(frame, np.tile(frame[0], (LARGE, 1)))
