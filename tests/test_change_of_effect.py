"""What a light shows while it changes from one effect to another, or to none. The
tests look at every frame that is sent."""

from collections.abc import Callable, Iterator, Mapping
from contextvars import Context
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import EffectPart, replace_model
from ledfx.effects import Effect
from ledfx.effects.blender import Blender
from ledfx.effects.temporal import TemporalEffect
from ledfx.events import EffectClearedEvent, Events, VirtualPauseEvent, is_automated
from ledfx.transitions import Transitions
from ledfx.virtuals import Virtual, VirtualChanges
from tests.test_utilities.drawn_room import STRIP, DrawnRoom, Frame, drawn_room
from tests.test_utilities.virtuals_core import (
    add_virtual,
    another_light,
    cfg,
    reload_virtual,
)

PIXELS = 8
FRAMES = 20  # of a whole change
MODES = [mode for mode in Transitions if mode != "None"]
RED, GREEN, BLUE = np.eye(3) * 255


@pytest.fixture
def room(monkeypatch: pytest.MonkeyPatch) -> Iterator[DrawnRoom]:
    yield from drawn_room(monkeypatch, {"flush_on_deactivate": True}, pixels=PIXELS)


@pytest.fixture
def strip(room: DrawnRoom) -> Virtual:
    light = room.core.virtuals.get_or_raise(STRIP)
    # A hair less than so many frames: the clock's sums are rounded.
    light.take_transition("Add", (FRAMES - 1e-3) / light.refresh_rate)
    return light


def color(rgb: Frame) -> Mapping[str, object]:
    return {"color": "#" + "".join(f"{int(part):02x}" for part in rgb)}


def change_to(
    room: DrawnRoom, rgb: Frame, light: VirtualId = STRIP, fallback: float | None = None
) -> None:
    room.core.virtuals.set_effect(
        light, "single_color", cfg(color(rgb)), fallback=fallback
    )


def frames(room: DrawnRoom, light: Virtual, count: int) -> list[Frame]:
    """The next frames of light, drawn as fast as it asks for."""
    fps = light.refresh_rate
    room.take_frames()
    room.draw(count / fps, fps=fps)
    return room.take_frames()


def mixed(old: Frame, new: Frame, weight: float) -> Frame:
    return np.tile(new * weight + old * (1 - weight), (PIXELS, 1))


def assert_mixes(sent: list[Frame], old: Frame, new: Frame, first: int = 1) -> None:
    """One frame after another, sent goes from old to new. first: which frame of the
    change the first one is."""
    for number, frame in enumerate(sent, first):
        expected = mixed(old, new, min(number / FRAMES, 1))
        np.testing.assert_allclose(frame, expected, atol=0.05)


def effects_of(room: DrawnRoom) -> list[Effect]:
    return list(room.core.effects.values())


# ---- one effect after another


@pytest.mark.parametrize("mode", MODES)
def test_each_way_to_change_at_its_begin_middle_and_end(
    room: DrawnRoom, strip: Virtual, mode: str
) -> None:
    strip.take_transition(mode, strip.config.transition_time)
    change_to(room, BLUE)
    # What is random in it is made anew when the light takes up an effect.
    transitions = strip.transitions

    sent = frames(room, strip, FRAMES + 5)

    for number in (1, 9, 19, 20, 25):
        expected = np.tile(BLUE, (PIXELS, 1))
        old = np.tile(RED, (PIXELS, 1))
        if number < FRAMES:
            transitions[mode](transitions, expected, old, number / FRAMES)
        np.testing.assert_allclose(sent[number - 1], expected, atol=0.05)


def test_the_drawing_forgets_how_slow_the_old_one_was(
    room: DrawnRoom, strip: Virtual
) -> None:
    forgets = room.core.drawing.draws_something_else
    forgets.reset_mock()
    change_to(room, BLUE)
    forgets.assert_called_once_with(strip._frames)


def test_the_drawing_hears_of_other_settings(room: DrawnRoom, strip: Virtual) -> None:
    """Whether one drawing thread is better or two has to be found out again."""
    hears = room.core.drawing.has_changed
    hears.reset_mock()
    effect = strip.active_effect
    assert isinstance(effect, Effect)
    assert strip.try_to_change(effect, {"brightness": 0.5})
    hears.assert_called_once_with(strip._frames)


def test_none_cuts(room: DrawnRoom, strip: Virtual) -> None:
    strip.take_transition("None", 1)
    change_to(room, BLUE)
    assert_mixes(frames(room, strip, 3), BLUE, BLUE)
    assert len(effects_of(room)) == 1


def test_the_first_frame_shows_the_new_effect(room: DrawnRoom, strip: Virtual) -> None:
    """Also if the drawing gets to it before it gets to the effect's first step."""

    def next_frame() -> Frame:
        room.take_frames()
        room.loop.advance(1 / strip.refresh_rate)
        strip.draw_frame()
        [frame] = room.take_frames()
        return frame

    change_to(room, BLUE)
    assert_mixes([next_frame()], RED, BLUE)  # not RED and black
    strip.take_transition("None", 1)
    change_to(room, GREEN)
    assert_mixes([next_frame()], GREEN, GREEN)
    change_to(room, RED, fallback=1)
    assert_mixes([next_frame()], RED, RED)
    room.core.virtuals.fire_fallback(STRIP)
    assert_mixes([next_frame()], GREEN, GREEN)


def test_a_light_that_gets_dark_is_black_after_another_grouping(
    room: DrawnRoom, strip: Virtual, caplog: pytest.LogCaptureFixture
) -> None:
    """Its old effect is gone by then, and only a placeholder is left."""
    room.core.virtuals.clear_effect(STRIP)
    frames(room, strip, 3)
    strip.replace_config(replace_model(strip.config, grouping=2))
    assert np.all(np.array(frames(room, strip, 2)) == 0)
    assert "frame render failed" not in caplog.text


def test_the_old_effect_runs_until_the_end(room: DrawnRoom, strip: Virtual) -> None:
    old = strip.active_effect
    assert old is not None
    change_to(room, BLUE)
    frames(room, strip, FRAMES - 1)
    assert old.is_active and len(effects_of(room)) == 2
    frames(room, strip, 1)
    assert not old.is_active and effects_of(room) == [strip.active_effect]


def test_the_old_effect_is_gone_from_the_picture_when_the_loop_is_late(
    room: DrawnRoom, strip: Virtual
) -> None:
    change_to(room, BLUE)
    frames(room, strip, FRAMES - 1)
    for _ in range(3):  # the loop runs nothing meanwhile
        room.loop.advance(1 / strip.refresh_rate)
        strip.draw_frame()
    assert_mixes(room.take_frames()[-3:], BLUE, BLUE)


@pytest.mark.parametrize("method", ["_render", "get_pixels"])
def test_an_effect_that_fails_as_it_leaves_makes_way_at_once(
    room: DrawnRoom,
    strip: Virtual,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    method: str,
) -> None:
    old = strip.active_effect
    assert old is not None
    monkeypatch.setattr(old, method, MagicMock(side_effect=ValueError("broken")))
    frames(room, strip, FRAMES)
    caplog.clear()
    change_to(room, BLUE)
    sent = frames(room, strip, FRAMES)
    assert len(sent) == FRAMES  # also in the frame that failed
    assert_mixes(sent, BLUE, BLUE)
    assert not old.is_active and effects_of(room) == [strip.active_effect]
    assert len([r for r in caplog.records if r.levelname == "ERROR"]) == 1


def test_an_effect_without_a_picture_as_it_leaves_makes_way_at_once(
    room: DrawnRoom, strip: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = strip.active_effect
    assert old is not None
    monkeypatch.setattr(old, "get_pixels", MagicMock(return_value=None))
    change_to(room, BLUE)
    sent = frames(room, strip, FRAMES)
    assert len(sent) == FRAMES  # also in the frame that failed
    assert_mixes(sent, BLUE, BLUE)


def test_a_change_during_a_change_leaves_from_the_newer_effect(
    room: DrawnRoom, strip: Virtual
) -> None:
    oldest = strip.active_effect
    assert oldest is not None
    change_to(room, BLUE)
    frames(room, strip, FRAMES // 2)
    change_to(room, GREEN)
    assert not oldest.is_active
    assert_mixes(frames(room, strip, FRAMES + 3), BLUE, GREEN)
    assert effects_of(room) == [strip.active_effect]


def test_another_mode_counts_at_once_and_another_time_from_the_next_change(
    room: DrawnRoom, strip: Virtual
) -> None:
    change_to(room, BLUE)
    assert_mixes(frames(room, strip, FRAMES // 2), RED, BLUE)
    strip.take_transition("Slide", 5)
    slid = frames(room, strip, 1)[0]
    assert (slid == slid.round()).all() and (slid[0] == RED).all()
    strip.take_transition("Add", 5)
    assert_mixes(frames(room, strip, FRAMES), RED, BLUE, first=FRAMES // 2 + 2)


def test_other_pixels_end_a_change(room: DrawnRoom, strip: Virtual) -> None:
    change_to(room, BLUE)
    frames(room, strip, FRAMES // 2)
    strip.replace_config(replace_model(strip.config, grouping=2))
    assert_mixes(frames(room, strip, 3), BLUE, BLUE)
    assert effects_of(room) == [strip.active_effect]


def test_all_lights_share_the_time_with_global_transitions(
    room: DrawnRoom, strip: Virtual
) -> None:
    room.add_device("desk", PIXELS)
    desk = room.add_light("desk", ["desk", 0, PIXELS - 1, False])
    room.core.config.global_transitions = True
    twice_as_long = replace_model(
        desk.config, transition_time=2 * strip.config.transition_time
    )
    room.core.virtuals.patch(desk.id, VirtualChanges(config=twice_as_long))
    change_to(room, BLUE)
    sent = frames(room, strip, FRAMES)
    np.testing.assert_allclose(sent[-1], mixed(RED, BLUE, 0.5), atol=0.05)


def test_what_others_read_from_a_light_is_the_mix(
    room: DrawnRoom, strip: Virtual
) -> None:
    """Radial and Blender draw with assembled_frame."""
    change_to(room, BLUE)
    for number in range(1, FRAMES + 3):
        sent = frames(room, strip, 1)[0]
        assert strip.assembled_frame is not None
        np.testing.assert_allclose(strip.assembled_frame, sent)
        assert_mixes([sent], RED, BLUE, first=number)


@pytest.mark.parametrize(
    "effect",
    [
        {"type": "blender", "config": {}, "parts": {"mask": another_light(STRIP)}},
        {"type": "radial", "config": {"source_virtual": STRIP}},
    ],
)
def test_a_light_that_draws_with_another_one_keeps_its_last_picture(
    room: DrawnRoom, strip: Virtual, effect: dict[str, object]
) -> None:
    room.add_device("desk", PIXELS)
    add_virtual(
        room.core, "desk", "desk", [["desk", 0, PIXELS - 1, False]], effect=effect
    )
    frames(room, strip, 3)
    room.core.virtuals.set_active(STRIP, False)
    frames(room, strip, 3 * FRAMES)
    assert strip.assembled_frame is not None
    np.testing.assert_allclose(strip.assembled_frame, mixed(RED, RED, 1))


# ---- a light that was off


def off_by_hand(room: DrawnRoom) -> None:
    room.core.virtuals.set_active(STRIP, False)


def off_by_another_light(room: DrawnRoom) -> None:
    """That one takes the LEDs, and is off again itself."""
    room.add_light("other", ["lamp", 0, PIXELS - 1, False], effect=BLACK_EFFECT)
    room.draw(1)
    room.core.virtuals.set_active(VirtualId("other"), False)


def off_since_ledfx_started(room: DrawnRoom) -> None:
    room.core.virtuals.set_active(STRIP, False)
    frames(room, room.core.virtuals.get_or_raise(STRIP), 3 * FRAMES)
    reload_virtual(room.core, STRIP)


BLACK_EFFECT = {"type": "single_color", "config": {"color": "#000000"}}


def step_the_parts_of(light: Virtual) -> None:
    blender = light.active_effect
    assert isinstance(blender, Blender)
    for part in blender.parts.values():
        assert isinstance(part, TemporalEffect)
        part.step()


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(
    "turn_off", [off_by_hand, off_by_another_light, off_since_ledfx_started]
)
@pytest.mark.parametrize("effect_type", ["single_color", "blender"])
def test_an_effect_on_a_light_that_is_off_begins_from_black(
    room: DrawnRoom,
    strip: Virtual,
    mode: str,
    turn_off: Callable[[DrawnRoom], None],
    effect_type: str,
) -> None:
    turn_off(room)
    light = room.core.virtuals.get_or_raise(STRIP)
    light.take_transition(mode, strip.config.transition_time)
    frames(room, light, 3 * FRAMES)
    assert not light.runs and isinstance(light.active_effect, Effect)

    if effect_type == "blender":
        blue = EffectPart(type="single_color", config=dict(color(BLUE)))
        white = EffectPart(type="single_color", config={"color": "#ffffff"})
        parts = {"mask": white, "foreground": blue, "background": blue}
        room.core.virtuals.set_effect(STRIP, "blender", cfg({}), parts=parts)
        step_the_parts_of(light)
    else:
        change_to(room, BLUE)
    sent = frames(room, light, FRAMES + 3)

    # Nothing of the red one. "Through White" does show white.
    assert not any((frame[:, 0] > frame[:, 1]).any() for frame in sent)
    assert_mixes(sent[-1:], BLUE, BLUE)
    if mode == "Add" and effect_type == "single_color":
        assert_mixes(sent, 0 * RED, BLUE)
    assert room.core.effects.get(light.active_effect.id) is light.active_effect
    assert light.leaving_effect is None


@pytest.mark.parametrize("mode", ["None", "Add"])
def test_on_a_light_that_was_off_only_the_begin_of_a_fade_is_black(
    room: DrawnRoom, strip: Virtual, mode: str
) -> None:
    """The first frame comes before the effect's first step."""
    strip.take_transition(mode, strip.config.transition_time)
    room.core.virtuals.set_active(STRIP, False)
    frames(room, strip, 3 * FRAMES)
    change_to(room, BLUE)
    room.take_frames()
    room.loop.advance(1 / strip.refresh_rate)
    strip.draw_frame()
    sent = [*room.take_frames(), *frames(room, strip, FRAMES + 3)]
    if mode == "None":
        assert_mixes(sent, BLUE, BLUE)
    else:
        assert_mixes(sent, 0 * RED, BLUE)


def test_a_blender_on_a_light_that_is_off_does_not_come_back(
    room: DrawnRoom, strip: Virtual
) -> None:
    red = EffectPart(type="single_color", config=dict(color(RED)))
    parts = {"mask": red, "foreground": red, "background": red}
    room.core.virtuals.set_effect(STRIP, "blender", cfg({}), parts=parts)
    step_the_parts_of(strip)
    assert_mixes(frames(room, strip, 2 * FRAMES)[-1:], RED, RED)
    room.core.virtuals.set_active(STRIP, False)
    frames(room, strip, 3 * FRAMES)
    change_to(room, BLUE)
    assert_mixes(frames(room, strip, FRAMES + 3), 0 * RED, BLUE)
    assert effects_of(room) == [strip.active_effect]


def test_a_light_that_still_fades_out_goes_on_from_there(
    room: DrawnRoom, strip: Virtual
) -> None:
    room.core.virtuals.set_active(STRIP, False)
    before = frames(room, strip, FRAMES // 2)[-1]
    change_to(room, BLUE)
    after = frames(room, strip, 1)[0]
    assert abs(after[0, 0] - before[0, 0]) < 2 * 255 / FRAMES


# ---- temporary effects


def test_a_temporary_effect_cuts_in_and_out(room: DrawnRoom, strip: Virtual) -> None:
    change_to(room, BLUE, fallback=1)
    assert_mixes(frames(room, strip, 5), BLUE, BLUE)
    room.core.virtuals.fire_fallback(STRIP)
    assert_mixes(frames(room, strip, 5), RED, RED)


def test_a_temporary_effect_ends_a_change(room: DrawnRoom, strip: Virtual) -> None:
    change_to(room, BLUE)
    frames(room, strip, FRAMES // 2)
    change_to(room, GREEN, fallback=1)
    assert_mixes(frames(room, strip, 5), GREEN, GREEN)
    room.core.virtuals.fire_fallback(STRIP)
    assert_mixes(frames(room, strip, 5), BLUE, BLUE)


def test_a_temporary_effect_that_is_stopped_leaves_no_fade(
    room: DrawnRoom, strip: Virtual
) -> None:
    change_to(room, BLUE, fallback=60)
    frames(room, strip, 5)
    room.core.virtuals.clear_effect(STRIP)
    assert not any(frame.any() for frame in frames(room, strip, FRAMES))
    assert not strip.active and not effects_of(room)


# ---- an effect that is stopped


def assert_is_off(room: DrawnRoom, strip: Virtual) -> None:
    assert not strip.active and strip.running_effect is None
    assert not effects_of(room)
    assert room.loop.armed_timers == []
    assert not frames(room, strip, 5)


def test_a_stopped_effect_fades_out_and_then_the_light_is_off(
    room: DrawnRoom, strip: Virtual
) -> None:
    events = list[object]()
    room.core.events.fire_event.side_effect = events.append
    room.core.virtuals.clear_effect(STRIP)
    assert [type(e) for e in events] == [EffectClearedEvent]
    assert strip.active and strip.running_effect is None

    assert_mixes(frames(room, strip, FRAMES // 2), RED, 0 * RED)
    assert strip.active
    rest = frames(room, strip, FRAMES // 2 + 3)

    assert_mixes(rest, RED, 0 * RED, first=FRAMES // 2 + 1)
    assert not rest[-1].any()
    assert_is_off(room, strip)
    assert sum(isinstance(e, EffectClearedEvent) for e in events) == 1
    assert sum(isinstance(e, VirtualPauseEvent) for e in events) == 1


def test_an_effect_that_is_stopped_during_a_change(
    room: DrawnRoom, strip: Virtual
) -> None:
    change_to(room, BLUE)
    frames(room, strip, FRAMES // 2)
    room.core.virtuals.clear_effect(STRIP)
    sent = frames(room, strip, FRAMES + 3)
    assert_mixes(sent, BLUE, 0 * BLUE)
    assert_is_off(room, strip)


def test_the_end_of_an_automatic_stop_is_automatic_too(
    room: DrawnRoom, strip: Virtual
) -> None:
    """A silence scene ends when somebody else changes a light."""
    automatic = list[bool]()

    def look(event: object) -> None:
        if isinstance(event, VirtualPauseEvent):
            automatic.append(is_automated())

    room.core.events.fire_event.side_effect = look
    with Events.automated(room.core.events):
        room.core.virtuals.clear_effect(STRIP)
    # The drawing thread has a context of its own.
    Context().run(frames, room, strip, FRAMES + 3)
    assert automatic == [True]


def test_a_light_that_draws_no_more_is_off_after_an_effect_is_stopped(
    room: DrawnRoom, strip: Virtual
) -> None:
    room.core.virtuals.clear_effect(STRIP)
    room.loop.advance(strip.config.transition_time + 0.3)
    assert not room.take_frames()[-1].any()
    assert_is_off(room, strip)


def test_an_effect_that_is_stopped_on_a_light_without_leds(
    room: DrawnRoom, strip: Virtual
) -> None:
    room.core.virtuals.set_segments(STRIP, [])
    room.core.virtuals.clear_effect(STRIP)
    frames_of_the_next_second(room)
    assert not strip.active and not effects_of(room)


def test_an_effect_that_starts_while_another_one_fades_out(
    room: DrawnRoom, strip: Virtual
) -> None:
    room.core.virtuals.clear_effect(STRIP)
    frames(room, strip, FRAMES // 2)
    change_to(room, GREEN)
    assert_mixes(frames(room, strip, 2 * FRAMES), 0 * RED, GREEN)
    assert strip.active and effects_of(room) == [strip.active_effect]


@pytest.mark.parametrize("mode", ["Add", "None"])
def test_a_new_effect_right_after_a_stop_shows_no_off(
    room: DrawnRoom, strip: Virtual, mode: str
) -> None:
    strip.take_transition(mode, strip.config.transition_time)
    events = list[object]()
    room.core.events.fire_event.side_effect = events.append
    room.take_frames()
    room.core.virtuals.clear_effect(STRIP)
    change_to(room, GREEN)
    assert not room.take_frames()
    assert_mixes(frames(room, strip, FRAMES)[-1:], GREEN, GREEN)
    assert strip.active
    assert not any(isinstance(e, VirtualPauseEvent) and e.paused for e in events)


def test_an_effect_that_is_stopped_on_a_light_that_is_off(
    room: DrawnRoom, strip: Virtual
) -> None:
    room.core.virtuals.set_active(STRIP, False)
    frames(room, strip, 3 * FRAMES)
    room.core.virtuals.clear_effect(STRIP)
    assert not frames(room, strip, FRAMES + 3)
    assert_is_off(room, strip)


@pytest.mark.parametrize("transition", [("None", 1), ("Add", 0)])
def test_an_effect_that_is_stopped_without_a_transition(
    room: DrawnRoom, strip: Virtual, transition: tuple[str, float]
) -> None:
    strip.take_transition(*transition)
    room.core.virtuals.clear_effect(STRIP)
    assert not any(frame.any() for frame in frames(room, strip, 2))
    assert_is_off(room, strip)


# ---- what else can happen meanwhile


def test_a_pause_of_the_sending_during_a_change(
    room: DrawnRoom, strip: Virtual
) -> None:
    change_to(room, BLUE)
    frames(room, strip, FRAMES // 4)
    room.core.virtuals.set_paused(True)
    assert not any(frame.any() for frame in frames(room, strip, FRAMES // 4))
    room.core.virtuals.set_paused(False)
    assert_mixes(frames(room, strip, FRAMES), RED, BLUE, first=2 * (FRAMES // 4) + 1)
    assert effects_of(room) == [strip.active_effect]


def test_an_effect_that_is_stopped_ends_in_a_pause_too(
    room: DrawnRoom, strip: Virtual
) -> None:
    room.core.virtuals.clear_effect(STRIP)
    frames(room, strip, FRAMES // 4)
    room.core.virtuals.set_paused(True)
    frames(room, strip, FRAMES)
    room.core.virtuals.set_paused(False)
    assert_is_off(room, strip)


@pytest.mark.parametrize("stops", [False, True])
def test_a_light_that_is_deleted_meanwhile(
    room: DrawnRoom, strip: Virtual, stops: bool
) -> None:
    if stops:
        room.core.virtuals.clear_effect(STRIP)
    else:
        change_to(room, BLUE)
    frames(room, strip, FRAMES // 2)
    room.core.virtuals.remove(STRIP)
    assert not effects_of(room) and room.loop.armed_timers == []
    assert not room.sent["lamp"][-1].any()
    assert not frames_of_the_next_second(room)


def frames_of_the_next_second(room: DrawnRoom) -> list[Frame]:
    room.take_frames()
    room.draw(1)
    return room.take_frames()


def test_a_light_that_is_switched_off_during_a_change(
    room: DrawnRoom, strip: Virtual
) -> None:
    change_to(room, BLUE)
    frames(room, strip, FRAMES // 2)
    room.core.virtuals.set_active(STRIP, False)
    assert not strip.active
    frames(room, strip, 3 * FRAMES)
    room.core.virtuals.set_active(STRIP, True)
    last = frames(room, strip, 3 * FRAMES)[-1]
    assert_mixes([last], BLUE, BLUE)
    assert effects_of(room) == [strip.active_effect]


# ---- the time that it takes


def test_a_change_takes_as_long_as_it_says_on_a_slow_light(
    room: DrawnRoom, strip: Virtual
) -> None:
    strip.take_transition("Add", 1)
    change_to(room, BLUE)
    room.take_frames()
    room.draw(0.5, fps=10)
    halfway = room.take_frames()[-1]
    assert 0.4 * 255 < halfway[0, 2] < 0.6 * 255
    room.draw(0.6, fps=10)
    assert_mixes(room.take_frames()[-1:], BLUE, BLUE)
    assert effects_of(room) == [strip.active_effect]


def test_a_stopped_effect_gets_dark_step_by_step_on_a_slow_light(
    room: DrawnRoom, strip: Virtual
) -> None:
    strip.take_transition("Add", 1)
    room.core.virtuals.clear_effect(STRIP)
    room.take_frames()
    room.draw(1.3, fps=10)
    levels = [float(frame.max()) / 255 for frame in room.take_frames()]
    steps = -np.diff([1, *levels])
    assert levels[-1] == 0 and steps.max() < 0.11
    assert_is_off(room, strip)


def test_another_frame_rate_during_a_change_makes_no_jump(
    room: DrawnRoom, strip: Virtual
) -> None:
    strip.take_transition("Add", 1)
    change_to(room, BLUE)
    room.take_frames()
    room.draw(0.5)
    room.core.devices.get("lamp").update_config({"refresh_rate": 20})
    strip.invalidate_cached_props()
    room.draw(0.6, fps=20)
    levels = [float(frame[0, 2]) / 255 for frame in room.take_frames()]
    assert np.diff([0, *levels]).max() < 0.06 and levels[-1] == 1
