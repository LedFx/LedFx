"""What lies over the effect of a light, all of it at once: in which order, and what of
it the LEDs show, the previews, and the lights that show this one."""

import threading
from collections.abc import Callable, Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.effects import Effect
from ledfx.effects.oneshots.oneshot import Flash
from ledfx.virtuals import Virtual
from tests.test_utilities.drawn_room import STRIP, DrawnRoom, Frame, drawn_room
from tests.test_utilities.virtuals_core import cfg

# Too bright and too dark for an LED, as effects may draw. Each pixel is another one.
COMES = [[400, 0, 0], [0, 200, 0], [0, 0, 100], [-20, 40, 80]]
LEAVES = [[0, 0, 400], [100, 100, 100], [0, 0, 0], [20, -5, 0]]


@pytest.fixture
def room(monkeypatch: pytest.MonkeyPatch) -> Iterator[DrawnRoom]:
    yield from drawn_room(monkeypatch)


@pytest.fixture
def light(room: DrawnRoom) -> Virtual:
    return room.core.virtuals.get_or_raise(STRIP)


@pytest.fixture
def change_halfway(
    room: DrawnRoom, light: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next frame is half LEAVES and half COMES."""
    light.take_transition("Add", 2 / light.refresh_rate)
    room.core.virtuals.set_effect(STRIP, "single_color", cfg({}))
    leaving, coming = light.leaving_effect, light.active_effect
    assert leaving is not None and coming is not None
    for effect, pixels in ((leaving, LEAVES), (coming, COMES)):
        drawn = np.array(pixels, dtype=float)
        monkeypatch.setattr(effect, "get_pixels", drawn.copy)


def next_frame(room: DrawnRoom, light: Virtual) -> Frame:
    """The next frame that the LEDs get."""
    room.take_frames()
    fps = light.refresh_rate
    room.draw(1 / fps, fps=fps)
    (frame,) = room.take_frames()
    return frame


@pytest.mark.usefixtures("change_halfway")
def test_the_offset_moves_both_effects_of_a_transition(
    room: DrawnRoom, light: Virtual
) -> None:
    light.replace_config(light.config.model_copy(update={"center_offset": 1}))

    np.testing.assert_allclose(
        next_frame(room, light),
        [[10, 20, 40], [127.5, 0, 127.5], [50, 150, 50], [0, 0, 50]],
    )


def pad(light: Virtual) -> None:
    light.set_color_override("#00ffff")


def wash(light: Virtual) -> None:
    light.set_dmx_wash((80, 40, 20), 0.5)


@pytest.mark.usefixtures("change_halfway")
@pytest.mark.parametrize(
    ("recolor", "in_frame", "before_main_brightness"),
    [
        # As bright as the brightest color of each pixel above, by a quarter.
        (
            pad,
            [[100, 5, 5], [100, 15.9375, 15.9375], [100, 18.75, 18.75]]
            + [[100, 6.25, 6.25]],
            [[200, 10, 10], [200, 31.875, 31.875], [200, 37.5, 37.5]]
            + [[200, 12.5, 12.5]],
        ),
        # Neither brightness dims it.
        (wash, [[120, 10, 5]] * 4, [[120, 10, 5]] * 4),
    ],
)
def test_all_layers_at_once(
    room: DrawnRoom,
    light: Virtual,
    monkeypatch: pytest.MonkeyPatch,
    recolor: Callable[[Virtual], None],
    in_frame: list[list[float]],
    before_main_brightness: list[list[float]],
) -> None:
    room.core.config.global_brightness = 0.5
    changes = {"center_offset": 1, "max_brightness": 0.5}
    light.replace_config(light.config.model_copy(update=changes))
    recolor(light)
    flash = Flash([200, 0, 0], 0, 60_000, 0, 1)
    assert light.add_oneshot(flash)
    monkeypatch.setattr(flash, "update", MagicMock())
    flash._weight = 0.5
    light.fade_out(Virtual.deactivate)  # as long as the transition, so halfway too

    sent = next_frame(room, light)

    assert light.assembled_frame is not None and light.undimmed_frame is not None
    np.testing.assert_allclose(light.assembled_frame, in_frame)
    np.testing.assert_allclose(light.undimmed_frame, before_main_brightness)
    np.testing.assert_allclose(sent, np.array(in_frame) / 2)


def dark_wash(light: Virtual) -> None:
    light.set_dmx_wash((0, 0, 0))


@pytest.mark.parametrize(
    ("recolor", "shown"), [(dark_wash, [0, 0, 0]), (pad, [0, 255, 255])]
)
def test_a_pause_that_ends_during_a_frame_shows_no_other_color(
    room: DrawnRoom,
    light: Virtual,
    monkeypatch: pytest.MonkeyPatch,
    recolor: Callable[[Virtual], None],
    shown: list[int],
) -> None:
    virtuals = room.core.virtuals
    light.take_transition("Add", 1)
    virtuals.set_paused(True)
    room.core.virtuals.set_effect(STRIP, "single_color", cfg({"color": "#ff0000"}))
    recolor(light)
    leaving = light.leaving_effect
    assert isinstance(leaving, Effect)
    draw = leaving.get_pixels

    def draw_while_the_pause_ends() -> NDArray[np.floating] | None:
        virtuals.set_paused(False)
        return draw()

    monkeypatch.setattr(leaving, "get_pixels", draw_while_the_pause_ends)

    np.testing.assert_allclose(next_frame(room, light), [shown] * 4, atol=0.01)


def test_a_frame_that_was_left_behind_says_nothing_of_the_next_ones_brightness(
    light: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    light.set_dmx_wash((80, 40, 20))  # which the main brightness doesn't dim
    effect = light.active_effect
    assert effect is not None
    draw = effect.get_pixels
    brightness = light._dimmed_by = 0.5

    def hang_until_left_behind() -> NDArray[np.floating] | None:
        light.lock = threading.Lock()  # as Virtual._leave_frame_behind
        return draw()

    monkeypatch.setattr(effect, "get_pixels", hang_until_left_behind)

    light.assemble_frame()

    assert light._dimmed_by == brightness
