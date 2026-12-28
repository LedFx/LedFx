"""A part of a Blender that shows another light (ledfx/effects/another_light.py)."""

import sys
import threading
from collections.abc import Iterator
from types import FrameType
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray
from PIL import Image
from typing_extensions import override

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import EffectPart, Segment, replace_model
from ledfx.effects import Effect, another_light
from ledfx.effects.another_light import AnotherLight, picture_of
from ledfx.effects.blender import Blender
from ledfx.effects.oneshots.oneshot import Flash
from ledfx.effects.temporal import TemporalEffect
from ledfx.errors import Invalid
from ledfx.virtuals import GlobalEffectUpdate, Virtual
from tests.test_utilities.virtuals_core import add_virtual, cfg, running_core

if TYPE_CHECKING:
    from _typeshed import TraceFunction

MATRIX = VirtualId("matrix")
OTHER = VirtualId("other")
BLACK, RED, GREEN = (0, 0, 0), (255, 0, 0), (0, 128, 0)
# running_core takes it away, so that nothing draws but the test.
DRAW_FRAME = Virtual.draw_frame
WHITE = {"color": "white", "modulate": False}


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """ "matrix", of 4 rows by 16, has the Blender, and "other" is one of 2 by 8."""
    for core in running_core(monkeypatch):
        core.config.global_brightness = 1.0
        resize(core.virtuals.get(MATRIX), rows=4)
        resize(add_virtual(core, OTHER, "Other", [["strip", 0, 15, False]]), rows=2)
        yield core


def resize(light: Virtual, **settings: object) -> None:
    settings = {"transition_time": 0, **settings}
    light.replace_config(replace_model(light.config, **settings))


def plain(color: str) -> EffectPart:
    return EffectPart(type="single_color", config={"color": color, "modulate": False})


def shows_other(**settings: object) -> EffectPart:
    return EffectPart(type="another_light", config={"virtual_id": OTHER, **settings})


def blend(ledfx: MagicMock, **parts: EffectPart) -> Blender:
    """A Blender that shows its foreground, red, but for the parts given."""
    chosen = {"mask": plain("white"), "foreground": plain("red"), **parts}
    chosen.setdefault("background", plain("black"))
    ledfx.virtuals.set_effect(MATRIX, "blender", cfg({}), parts=chosen)
    blender = ledfx.virtuals.get(MATRIX).active_effect
    assert isinstance(blender, Blender)
    return blender


def step(effect: Effect | None) -> None:
    if isinstance(effect, TemporalEffect):
        effect.step()


def draw(light: Virtual) -> NDArray[np.floating]:
    """The next frame of the light."""
    step(light.active_effect)
    light.assembled_frame = None
    DRAW_FRAME(light)
    assert light.assembled_frame is not None
    return light.assembled_frame


def picture(blender: Blender) -> NDArray[np.floating]:
    for part in blender.parts.values():
        step(part)
    blender._render()
    assert blender.pixels is not None
    return blender.pixels.reshape(blender.shape.rows, blender.shape.columns, 3)


def in_two_halves(light: Virtual) -> None:
    """The light shows red in its left half and green in its right one."""
    row = [RED] * 4 + [GREEN] * 4
    light.assembled_frame = np.array(row * 2, dtype=float)


def test_it_is_stretched(ledfx: MagicMock) -> None:
    in_two_halves(ledfx.virtuals.get(OTHER))
    shown = picture(blend(ledfx, foreground=shows_other()))
    assert shown.shape == (4, 16, 3)
    assert np.all(shown[:, :5] == RED)
    assert np.all(shown[:, 11:] == GREEN)


def test_it_is_repeated(ledfx: MagicMock) -> None:
    in_two_halves(ledfx.virtuals.get(OTHER))
    shown = picture(blend(ledfx, foreground=shows_other(fit="tile")))
    for start in (0, 8):
        assert np.all(shown[:, start : start + 4] == RED)
        assert np.all(shown[:, start + 4 : start + 8] == GREEN)


def test_a_light_that_repeats_pixels_is_taken_whole(ledfx: MagicMock) -> None:
    other = ledfx.virtuals.get(OTHER)
    ledfx.virtuals.set_config(OTHER, replace_model(other.config, grouping=4))
    other.assembled_frame = np.array([RED, GREEN] * 2, dtype=float)
    shown = picture(blend(ledfx, foreground=shows_other(fit="tile")))
    assert np.all(shown[:, :4] == RED)
    assert np.all(shown[:, 4:8] == GREEN)


def test_a_matrix_effect_is_taken_before_its_light_dims_it(ledfx: MagicMock) -> None:
    other = ledfx.virtuals.get(OTHER)
    resize(other, max_brightness=0.5)
    ledfx.virtuals.set_effect(OTHER, "texter2d", cfg({"test": True}))
    draw(other)
    drawn = np.asarray(other.active_effect.get_matrix())
    shown = picture(blend(ledfx, foreground=shows_other(fit="tile")))
    assert drawn.max() > 127
    np.testing.assert_array_equal(shown[:2, :8], drawn)


def test_a_matrix_effect_is_repeated_as_its_light_shows_it(ledfx: MagicMock) -> None:
    """With groups of 4 it draws 2x2 for the 2 rows of 8 LEDs."""
    other = ledfx.virtuals.get(OTHER)
    ledfx.virtuals.set_config(OTHER, replace_model(other.config, grouping=4))
    ledfx.virtuals.set_effect(OTHER, "texter2d", cfg({"test": True}))
    draw(other)
    drawn = np.asarray(other.active_effect.get_matrix())
    assert drawn.shape == (2, 2, 3)
    assert not np.array_equal(drawn[:, 0], drawn[:, 1])
    shown = picture(blend(ledfx, foreground=shows_other(fit="tile")))
    np.testing.assert_array_equal(shown[:2, :8], np.repeat(drawn, 4, axis=1))


WHITE_BEHIND = {"background_color": "#ffffff", "background_mode": "overwrite"}


def test_a_pads_color_over_a_matrix_effect_is_shown(ledfx: MagicMock) -> None:
    """This effect has no gradient that could take it."""
    other = ledfx.virtuals.get(OTHER)
    ledfx.virtuals.set_effect(OTHER, "imagespin", cfg(WHITE_BEHIND))
    draw(other)
    blender = blend(ledfx, foreground=shows_other(fit="tile"))
    assert picture(blender)[:2, :8, 1:].any()
    other.set_color_override("#ff0000")
    draw(other)
    shown = picture(blender)[:2, :8]
    assert shown[..., 0].any()
    assert not shown[..., 1:].any()
    other.clear_color_override()
    draw(other)
    assert picture(blender)[:2, :8, 1:].any()


def test_a_dmx_wash_over_a_matrix_effect_is_shown(ledfx: MagicMock) -> None:
    ledfx.config.global_brightness = 0.5
    other = ledfx.virtuals.get(OTHER)
    ledfx.virtuals.set_effect(OTHER, "texter2d", cfg({"test": True}))
    other.set_dmx_wash([200, 100, 0])
    draw(other)
    assert np.all(picture(blend(ledfx, foreground=shows_other())) == [200, 100, 0])


@pytest.mark.parametrize("brightness", [1.0, 0.5, 0.3])
def test_the_main_brightness_counts_once(ledfx: MagicMock, brightness: float) -> None:
    ledfx.config.global_brightness = brightness
    other = ledfx.virtuals.get(OTHER)
    resize(other, max_brightness=0.8)
    ledfx.virtuals.set_effect(OTHER, "single_color", cfg(WHITE))
    np.testing.assert_allclose(draw(other), 255 * 0.8 * brightness)

    assert np.all(picture(blend(ledfx, foreground=shows_other())) == 204)
    np.testing.assert_allclose(draw(ledfx.virtuals.get(MATRIX)), 204 * brightness)


def test_the_main_brightness_counts_once_while_ledfx_sends_nothing(
    ledfx: MagicMock,
) -> None:
    """The lights are drawn on, for the previews."""
    ledfx.config.global_brightness = 0.5
    ledfx.virtuals.set_effect(OTHER, "single_color", cfg(WHITE))
    ledfx.virtuals.set_paused(True)
    np.testing.assert_allclose(draw(ledfx.virtuals.get(OTHER)), 127.5)
    assert np.all(picture(blend(ledfx, foreground=shows_other())) == 255)


def test_nobody_sees_a_frame_before_it_has_its_color(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Blender can be drawn on another thread, at the same time as this light."""
    ledfx.config.global_brightness = 0.5
    ledfx.virtuals.set_effect(OTHER, "single_color", cfg(WHITE))
    other = ledfx.virtuals.get(OTHER)
    draw(other)
    seen: list[NDArray[np.floating]] = []
    undimmed_until_then: list[NDArray[np.floating]] = []

    class Watched(Virtual):
        @override
        def __setattr__(self, name: str, value: object) -> None:
            if name == "_assembled":
                assert isinstance(value, tuple)
                seen.append(np.array(value[0]))
                undimmed_until_then.append(np.array(self.undimmed_frame))
            super().__setattr__(name, value)

    monkeypatch.setattr(other, "__class__", Watched)
    other.set_color_override("#ff0000")
    DRAW_FRAME(other)
    assert len(seen) == 1
    np.testing.assert_allclose(seen[0], [[127.5, 0, 0]] * 16)
    np.testing.assert_allclose(undimmed_until_then[0], 255)


def test_nobody_sees_half_a_flash(ledfx: MagicMock) -> None:
    """It comes into the frame that this light shows already. Looked at before each
    line of Flash.apply, as another thread may do."""
    ledfx.virtuals.set_effect(OTHER, "single_color", cfg(WHITE))
    other = ledfx.virtuals.get(OTHER)
    draw(other)
    other.add_oneshot(Flash([255, 255, 255], 0, 60_000, 0, 1))
    seen: list[float] = []

    def look(frame: FrameType, event: str, arg: object) -> "TraceFunction | None":
        if frame.f_code is not Flash.apply.__code__:
            return None
        assert other.assembled_frame is not None
        seen.append(float(other.assembled_frame.min()))
        return look

    traced_before = sys.gettrace()
    sys.settrace(look)
    try:
        other.flush()
    finally:
        sys.settrace(traced_before)

    assert set(seen) == {255.0}


def test_it_doesnt_wait_for_a_frame_of_the_other_light(ledfx: MagicMock) -> None:
    """That is drawn at the same time on another thread, may take long, or hang."""
    ledfx.virtuals.set_effect(OTHER, "texter2d", cfg({"test": True}))
    other = ledfx.virtuals.get(OTHER)
    draw(other)
    blender = blend(ledfx, foreground=shows_other())
    shown: list[NDArray[np.floating]] = []
    drawing = threading.Thread(
        target=lambda: shown.append(picture(blender)), daemon=True
    )
    with other.active_effect.lock:  # as its frame has it
        other.active_effect.matrix = Image.new("RGB", (8, 2))
        drawing.start()
        drawing.join(5)
        assert not drawing.is_alive()
    # Its last picture, not the black one it has just begun.
    assert shown[0].any()


def test_two_lights_that_show_each_other_are_drawn_side_by_side(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each asks for the other's picture in the middle of its own frame."""
    in_the_middle = threading.Barrier(2)

    def once_both_draw(light: Virtual) -> Image.Image | None:
        in_the_middle.wait(5)
        return picture_of(light)

    monkeypatch.setattr(another_light, "picture_of", once_both_draw)
    blend(ledfx, foreground=shows_other())
    shows_matrix = {
        "mask": plain("white"),
        "foreground": shows_other(virtual_id=MATRIX),
    }
    ledfx.virtuals.set_effect(OTHER, "blender", cfg({}), parts=shows_matrix)
    both = [
        threading.Thread(target=DRAW_FRAME, args=(ledfx.virtuals.get(light),))
        for light in (MATRIX, OTHER)
    ]
    for thread in both:
        thread.daemon = True
        thread.start()
    for thread in both:
        thread.join(8)
        assert not thread.is_alive()
    assert not in_the_middle.broken


def test_a_flash_on_the_other_light_stays_white(ledfx: MagicMock) -> None:
    """It comes after the main brightness, so there is more than that lets through."""
    ledfx.config.global_brightness = 0.5
    other = ledfx.virtuals.get(OTHER)
    ledfx.virtuals.set_effect(OTHER, "single_color", cfg(WHITE))
    draw(other)[:] = 255
    assert np.all(picture(blend(ledfx, foreground=shows_other())) == 255)


@pytest.mark.parametrize("name", Blender.PARTS)
def test_without_a_picture_all_is_dark(ledfx: MagicMock, name: str) -> None:
    other = ledfx.virtuals.get(OTHER)
    light = {name: shows_other()}
    blender = blend(ledfx, **light)
    assert np.all(picture(blender) == BLACK)  # it has shown nothing yet
    other.assembled_frame = np.full((16, 3), 255.0)
    # A white mask, a white foreground, or a background that nobody sees.
    assert np.all(picture(blender)[0, 0] == (255 if name == "foreground" else RED))

    ledfx.virtuals.patch_part(MATRIX, name, cfg({"virtual_id": ""}))
    assert np.all(picture(blender) == BLACK)
    ledfx.virtuals.patch_part(MATRIX, name, cfg({"virtual_id": "gone"}))
    assert np.all(picture(blender) == BLACK)
    assert np.all(np.asarray(blender.shown_parts[name]) == 0)


def test_a_frame_from_before_the_light_grew_is_not_taken(ledfx: MagicMock) -> None:
    other = ledfx.virtuals.get(OTHER)
    blender = blend(ledfx, foreground=shows_other())
    other.assembled_frame = np.full((8, 3), 255.0)
    assert np.all(picture(blender) == BLACK)


def test_only_a_part(ledfx: MagicMock) -> None:
    effects = ledfx.effects
    assert effects.knows("another_light")
    assert effects.get_class("another_light") is AnotherLight
    assert "another_light" not in effects.types()
    with pytest.raises(Invalid, match="can only be a part of another effect"):
        ledfx.virtuals.set_effect(MATRIX, "another_light", cfg({"virtual_id": OTHER}))


def test_a_light_that_a_blender_shows_is_its_helper(ledfx: MagicMock) -> None:
    ledfx.devices.get("strip").type = "dummy"
    assert ledfx.virtuals.blender_helpers() == set()
    blend(ledfx, mask=shows_other())
    assert ledfx.virtuals.blender_helpers() == {OTHER}
    ledfx.virtuals.set_segments(OTHER, [Segment("matrix", 0, 9, False)])
    assert ledfx.virtuals.blender_helpers() == set()


def test_a_light_that_goes_is_chosen_nowhere(ledfx: MagicMock) -> None:
    blender = blend(ledfx, mask=shows_other(fit="tile"))
    ledfx.virtuals.remove(OTHER)
    part = blender.parts["mask"]
    assert part.config.as_dict()["virtual_id"] == ""
    stored = ledfx.virtuals.get(MATRIX).entry.effect.parts["mask"]
    assert (stored.config["virtual_id"], stored.config["fit"]) == ("", "tile")


def test_new_colors_for_all_lights_leave_it_alone(ledfx: MagicMock) -> None:
    blender = blend(ledfx, background=shows_other())
    before = blender.parts["background"].stored_config
    ledfx.virtuals.apply_global_config(
        GlobalEffectUpdate(background_color="red", mirror=True)
    )
    assert blender.mirror
    assert blender.parts["background"].stored_config == before
