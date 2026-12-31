"""A draft on a light: shown in place of the light's effect, which stays where it
is. Nobody else sees a difference, and nothing of it is stored."""

import json
from collections.abc import Callable, Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import GlobalEffectUpdate, Segment, replace_model
from ledfx.drafts import LightLost
from ledfx.effect_builder.description import Description, read_description
from ledfx.effect_builder.effect import BuiltEffect
from ledfx.effect_builder.version import version_of
from ledfx.effects import Effect
from ledfx.effects.another_light import picture_of
from ledfx.errors import Conflict, NotFound
from ledfx.events import EffectSetEvent, Events, VirtualPauseEvent
from ledfx.virtuals import OffBecause, Virtual, VirtualChanges, VirtualManager
from tests.test_utilities.sentences import refused_with
from tests.test_utilities.virtuals_core import (
    FakeDevice,
    add_virtual,
    cfg,
    enter_safe_mode,
    running_core,
    temporary_effects_of,
)

BIRD = VirtualId("dj bird")  # the whole strip
MIRROR = VirtualId("mirror")  # its first 10 pixels
EMPTY = VirtualId("empty")
MATRIX = VirtualId("matrix")
RED = [255.0, 0.0, 0.0]
GREEN = [0.0, 255.0, 0.0]
# running_core stops the drawing thread from calling it: here a test asks for each
# frame.
draw_frame = Virtual.draw_frame


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for ledfx in running_core(monkeypatch):
        ledfx.events.automated = Events(ledfx).automated
        for virtual in ledfx.virtuals.values():
            _set_transition(virtual, 0)
        yield ledfx


def _set_transition(virtual: Virtual, seconds: float) -> None:
    virtual.replace_config(replace_model(virtual.config, transition_time=seconds))


def _solid(color: str) -> Description:
    return read_description(
        {
            "version": 1,
            "nodes": [{"id": "a", "type": "solid", "params": {"color": color}}],
            "output": "a",
        }
    )


class _Light:
    """A light that shows a draft, and what its owner is told."""

    def __init__(self, core: MagicMock, virtual_id: VirtualId) -> None:
        self.virtual: Virtual = core.virtuals.get_or_raise(virtual_id)
        self.lost: list[LightLost] = []
        self.draft = BuiltEffect(core, {}, version_of(_solid("#ff0000"), core.palette))
        core.virtuals.show_draft(virtual_id, self.draft, self.lost.append)

    @property
    def shows_draft(self) -> bool:
        return self.virtual.draft is self.draft


def _green(core: MagicMock, virtual_id: VirtualId = BIRD) -> Effect:
    """An effect of the light's own, which draws green with its first frame."""
    saved = core.saved_effects.entries()
    if not saved:
        saved = [core.saved_effects.create("Green", _solid("#00ff00"))]
    core.virtuals.set_effect(virtual_id, saved[0].id, cfg({}))
    effect = core.virtuals.get_or_raise(virtual_id).active_effect
    assert isinstance(effect, Effect)
    return effect


def _next_frame(virtual: Virtual) -> list[list[float]]:
    virtual.assembled_frame = None
    draw_frame(virtual)
    assert virtual.assembled_frame is not None, "no frame"
    return virtual.assembled_frame.tolist()


def _next_color(virtual: Virtual) -> list[float]:
    """Of the first pixel, in the next frame that the light sends."""
    return _next_frame(virtual)[0]


def _stored(core: MagicMock) -> str:
    return json.dumps([entry.model_dump(mode="json") for entry in core.config.virtuals])


def _device(core: MagicMock, device_id: str = "strip") -> FakeDevice:
    return core.devices.get(device_id)


def _fired(core: MagicMock, kind: type) -> list[object]:
    events = [call.args[0] for call in core.events.fire_event.call_args_list]
    return [event for event in events if isinstance(event, kind)]


# ---- shown in place of the effect --------------------------------------------


def test_the_light_shows_the_draft_and_then_its_effect_again(core: MagicMock) -> None:
    effect = _green(core)
    light = _Light(core, BIRD)
    assert _next_color(light.virtual) == RED
    assert light.virtual.active_effect is effect

    core.virtuals.end_draft(BIRD, light.draft)
    assert _next_color(light.virtual) == GREEN
    assert light.virtual.active_effect is effect
    assert light.lost == []


def test_it_takes_the_lights_back_that_the_silence_let_go(core: MagicMock) -> None:
    """Effects are often made while no music plays."""
    core.silence_scene = MagicMock()
    _Light(core, BIRD)
    core.silence_scene.someone_asks_for_light.assert_called_once_with()


def test_nobody_else_hears_of_an_effect(core: MagicMock) -> None:
    _green(core)
    core.events.fire_event.reset_mock()
    stored = _stored(core)
    light = _Light(core, BIRD)
    assert _stored(core) == stored
    core.virtuals.end_draft(BIRD, light.draft)
    assert _stored(core) == stored
    assert _fired(core, EffectSetEvent) == []
    assert _fired(core, VirtualPauseEvent) == []


@pytest.mark.parametrize("has_effect", [False, True])
def test_a_light_that_is_off_runs_for_the_draft_only(
    core: MagicMock, has_effect: bool
) -> None:
    virtual = core.virtuals.get_or_raise(BIRD)
    if has_effect:
        _green(core)
        core.virtuals.set_active(BIRD, False)
    stored = _stored(core)
    light = _Light(core, BIRD)
    assert _next_color(virtual) == RED
    assert _device(core).is_active()
    assert not virtual.active

    frames_before = _device(core).frames
    core.virtuals.end_draft(BIRD, light.draft)
    assert _device(core).frames == frames_before + 1  # black
    assert not _device(core).is_active()
    assert _device(core).segments == []
    assert draw_frame(virtual) is None
    assert _stored(core) == stored


def test_a_preview_that_starts_shows_it(core: MagicMock) -> None:
    """Also of a light that runs only for the draft."""
    core.config.flush_on_deactivate = True
    light = _Light(core, BIRD)
    _next_color(light.virtual)
    shown = light.virtual.shown_frame()
    assert shown is not None
    assert shown[0].tolist() == RED
    core.virtuals.end_draft(BIRD, light.draft)
    dark = light.virtual.shown_frame()
    assert dark is not None
    assert not dark.any()


def test_its_frames_are_timed_as_an_effects_are(core: MagicMock) -> None:
    core.frame_timer = MagicMock()
    light = _Light(core, BIRD)
    _next_color(light.virtual)
    core.frame_timer.drew.assert_called_once()


def test_a_venue_does_not_tint_it(core: MagicMock) -> None:
    _green(core)
    light = _Light(core, BIRD)
    light.virtual.set_color_override("#0000ff")
    assert _next_color(light.virtual) == RED


def test_brightness_and_the_dmx_wash_work_as_always(core: MagicMock) -> None:
    light = _Light(core, BIRD)
    light.virtual.replace_config(
        replace_model(light.virtual.config, max_brightness=0.5)
    )
    assert _next_color(light.virtual) == [127.5, 0.0, 0.0]
    light.virtual.set_dmx_wash((1, 2, 3))
    assert _next_color(light.virtual) == [1.0, 2.0, 3.0]


def test_a_draft_that_fails_gives_way_to_the_effect_in_the_same_frame(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    _green(core)
    light = _Light(core, BIRD)
    monkeypatch.setattr(light.draft.running, "on", MagicMock(side_effect=ValueError))
    assert _next_color(light.virtual) == GREEN
    assert light.draft.is_dark


def test_a_venue_tints_the_effect_that_shows_for_a_failed_draft(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    _green(core)
    light = _Light(core, BIRD)
    light.virtual.set_color_override("#0000ff")
    monkeypatch.setattr(light.draft.running, "on", MagicMock(side_effect=ValueError))
    assert _next_color(light.virtual) == [0.0, 0.0, 255.0]


def test_a_failed_draft_on_a_light_without_an_effect_is_black(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not the last picture that it drew."""
    light = _Light(core, BIRD)
    assert _next_color(light.virtual) == RED
    monkeypatch.setattr(light.draft.running, "on", MagicMock(side_effect=ValueError))
    assert _next_color(light.virtual) == [0.0, 0.0, 0.0]


def test_a_transition_does_not_wait_under_the_draft(core: MagicMock) -> None:
    """Its last frame would be drawn when the draft is gone."""
    _set_transition(core.virtuals.get_or_raise(BIRD), 5)
    _green(core)
    core.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    assert core.virtuals.get_or_raise(BIRD).leaving_effect is not None
    light = _Light(core, BIRD)
    assert light.virtual.leaving_effect is None
    with core.events.automated():
        _green(core)
    assert light.virtual.leaving_effect is None
    core.virtuals.end_draft(BIRD, light.draft)
    assert _next_color(light.virtual) == GREEN


def test_it_follows_the_size_of_the_light(core: MagicMock) -> None:
    light = _Light(core, BIRD)
    for grouping in (5, 1):
        config = replace_model(light.virtual.config, grouping=grouping)
        core.virtuals.set_config(BIRD, config)
        assert _next_frame(light.virtual) == [RED] * (50 // grouping)
    core.virtuals.set_segments(BIRD, [Segment("strip", 0, 19, False)])
    assert _next_frame(light.virtual) == [RED] * 20
    assert _device(core).segments == [(BIRD, 0, 19)]
    assert light.shows_draft


def test_it_follows_the_frequencies_of_the_light(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    light = _Light(core, BIRD)
    changed = MagicMock()
    monkeypatch.setattr(light.draft, "frequency_range_changed", changed)
    config = replace_model(light.virtual.config, frequency_min=100)
    core.virtuals.set_config(BIRD, config)
    changed.assert_called_once_with()


# ---- a person or LedFx itself ------------------------------------------------


def _set(virtuals: VirtualManager) -> None:
    virtuals.set_effect(BIRD, "single_color", cfg({"color": "#00ff00"}))


def _set_for_a_while(virtuals: VirtualManager) -> None:
    virtuals.set_effect(BIRD, "single_color", cfg({}), fallback=5)


def _patch(virtuals: VirtualManager) -> None:
    virtuals.patch_effect(BIRD, cfg({"brightness": 0.5}))


def _clear(virtuals: VirtualManager) -> None:
    virtuals.clear_effect(BIRD)


def _reset(virtuals: VirtualManager) -> None:
    virtuals.reset_effect(BIRD)


def _randomize(virtuals: VirtualManager) -> None:
    virtuals.randomize_effect(BIRD)


def _set_all(virtuals: VirtualManager) -> None:
    virtuals.set_effect_all("rainbow", None, [BIRD])


def _copy_to_it(virtuals: VirtualManager) -> None:
    virtuals.copy_effect(MATRIX, [BIRD])


def _change_all(virtuals: VirtualManager) -> None:
    virtuals.apply_global_config(GlobalEffectUpdate(brightness=0.5))


def _clear_all(virtuals: VirtualManager) -> None:
    virtuals.clear_all_effects()


def _end_what_is_temporary(virtuals: VirtualManager) -> None:
    virtuals.fire_fallback(BIRD)


def _forget_what_runs(virtuals: VirtualManager) -> None:
    effect = virtuals.get_or_raise(BIRD).active_effect
    assert isinstance(effect, Effect)
    virtuals.delete_effect_history(BIRD, effect.type)


Change = Callable[[VirtualManager], None]
CHANGES: list[Change] = [
    _set,
    _set_for_a_while,
    _patch,
    _clear,
    _reset,
    _randomize,
    _set_all,
    _copy_to_it,
    _change_all,
    _clear_all,
    _forget_what_runs,
    _end_what_is_temporary,
]


@pytest.mark.parametrize("change", CHANGES)
def test_a_person_who_changes_the_effect_gets_the_light(
    core: MagicMock, change: Change
) -> None:
    _green(core)
    _green(core, MATRIX)
    light = _Light(core, BIRD)
    change(core.virtuals)
    assert not light.shows_draft
    assert light.lost == [LightLost.EFFECT]


@pytest.mark.parametrize("change", CHANGES)
def test_what_ledfx_starts_itself_runs_under_the_draft(
    core: MagicMock, change: Change
) -> None:
    _green(core)
    _green(core, MATRIX)
    light = _Light(core, BIRD)
    with core.events.automated():
        change(core.virtuals)
    assert light.shows_draft
    assert light.lost == []
    assert _next_color(light.virtual) == RED


def test_an_effect_that_starts_under_the_draft_takes_no_pixels_twice(
    core: MagicMock,
) -> None:
    light = _Light(core, BIRD)  # it had no effect
    with core.events.automated():
        _set(core.virtuals)
    assert light.shows_draft
    assert light.virtual.active
    assert _device(core).segments == [(BIRD, 0, 49)]


def test_a_light_that_is_cleared_under_the_draft_is_dark_after_it(
    core: MagicMock,
) -> None:
    _green(core)
    light = _Light(core, BIRD)
    frames_before = _device(core).frames
    with core.events.automated():
        core.virtuals.clear_all_effects()
    assert _device(core).frames == frames_before  # no black over the draft
    assert not light.virtual.active
    assert _device(core).is_active()
    assert _next_color(light.virtual) == RED
    core.virtuals.end_draft(BIRD, light.draft)
    assert not _device(core).is_active()


def test_a_change_that_is_refused_leaves_the_draft(core: MagicMock) -> None:
    light = _Light(core, BIRD)
    with pytest.raises(Conflict):
        core.virtuals.patch_effect(BIRD, cfg({"brightness": 0.5}))
    assert light.shows_draft


def test_turning_the_light_off_or_on(core: MagicMock) -> None:
    _green(core)
    light = _Light(core, BIRD)
    core.virtuals.set_active(BIRD, True)  # as it is
    assert light.shows_draft
    core.virtuals.set_active(BIRD, False)
    assert light.lost == [LightLost.OFF]
    assert not _device(core).is_active()

    light = _Light(core, BIRD)
    core.virtuals.patch(BIRD, VirtualChanges(active=True))
    assert light.lost == [LightLost.EFFECT]
    assert _next_color(light.virtual) == GREEN


def test_turning_off_a_light_that_was_off_ends_the_draft(core: MagicMock) -> None:
    light = _Light(core, BIRD)
    core.virtuals.set_active(BIRD, False)
    assert light.lost == [LightLost.OFF]
    assert not _device(core).is_active()


# ---- the pixels ----------------------------------------------------------------


def test_another_draft_takes_its_place(core: MagicMock) -> None:
    first = _Light(core, BIRD)
    second = _Light(core, BIRD)
    assert first.lost == [LightLost.OTHER_DRAFT]
    assert second.shows_draft
    assert not first.draft.is_active
    core.virtuals.end_draft(BIRD, first.draft)  # late: it is not there any more
    assert second.shows_draft


@pytest.mark.parametrize("automated", [False, True])
def test_another_light_takes_the_pixels(core: MagicMock, automated: bool) -> None:
    light = _Light(core, BIRD)
    if automated:
        with core.events.automated():
            _green(core, MIRROR)
    else:
        _green(core, MIRROR)
    assert light.lost == [LightLost.OTHER_LIGHT]
    assert not light.virtual.runs
    assert not light.virtual.active  # it was off, and nobody turned it on
    assert _device(core).segments == [(MIRROR, 0, 9)]


def test_the_light_in_its_way_comes_back_after_it(core: MagicMock) -> None:
    _green(core, MIRROR)
    mirror = core.virtuals.get_or_raise(MIRROR)
    light = _Light(core, BIRD)
    assert not mirror.active
    assert mirror.off_because == OffBecause(MIRROR, BIRD, "same_leds")
    assert core.virtuals.will_run(MIRROR)
    assert _device(core).segments == [(BIRD, 0, 49)]

    core.virtuals.end_draft(BIRD, light.draft)
    assert mirror.active
    assert mirror.off_because is None
    assert _device(core).segments == [(MIRROR, 0, 9)]
    assert _device(core).is_active()


@pytest.mark.parametrize("gets_pixels", ["before", "after"])
def test_a_shared_transition_reaches_a_light_without_pixels(
    core: MagicMock, gets_pixels: str
) -> None:
    """While a draft shows, and a temporary effect runs. Neither fades."""
    core.config.global_transitions = True
    green = _green(core)
    light = _Light(core, BIRD)
    core.virtuals.set_effect(MATRIX, "single_color", cfg({}))
    core.virtuals.set_effect(MATRIX, "rainbow", cfg({}), fallback=30)
    temporary = core.virtuals.get_or_raise(MATRIX).active_effect
    empty = core.virtuals.get_or_raise(EMPTY)

    def get_pixels() -> None:
        core.virtuals.set_segments(EMPTY, [Segment("matrix", 0, 9, False)])

    if gets_pixels == "before":
        get_pixels()
    changed = replace_model(
        light.virtual.config, transition_mode="Push", transition_time=1.5
    )
    core.virtuals.set_config(BIRD, changed)
    if gets_pixels == "after":
        get_pixels()

    assert light.shows_draft
    assert _next_color(light.virtual) == RED
    matrix = core.virtuals.get_or_raise(MATRIX)
    assert matrix.active_effect is temporary
    for virtual in (light.virtual, matrix, empty):
        config = virtual.config
        assert (config.transition_mode, config.transition_time) == ("Push", 1.5)

    # A temporary effect and a draft on the light that had no pixels.
    own = _green(core, EMPTY)
    assert empty.shown_effects() == [own]
    assert not matrix.active
    core.virtuals.set_effect(EMPTY, "rainbow", cfg({}), fallback=30)
    second = _Light(core, EMPTY)
    assert _next_color(empty) == RED
    temporary_effects_of(core).end(empty)
    assert second.shows_draft
    core.virtuals.end_draft(EMPTY, second.draft)
    assert [effect.type for effect in empty.shown_effects()] == [own.type]
    assert _next_color(empty) == GREEN

    core.virtuals.end_draft(BIRD, light.draft)
    assert light.virtual.shown_effects() == [green]
    assert _next_color(light.virtual) == GREEN


@pytest.mark.parametrize("change", [_clear, _forget_what_runs])
def test_the_light_in_its_way_comes_back_when_a_person_stops_the_effect(
    core: MagicMock, change: Change
) -> None:
    """LedFx had started one under the draft, a playlist for instance."""
    _green(core, MIRROR)
    light = _Light(core, BIRD)
    with core.events.automated():
        _green(core, BIRD)
    change(core.virtuals)
    assert light.lost == [LightLost.EFFECT]
    assert not light.virtual.active
    assert core.virtuals.get_or_raise(MIRROR).active
    assert _device(core).segments == [(MIRROR, 0, 9)]


def test_a_light_that_was_turned_off_meanwhile_does_not_come_back(
    core: MagicMock,
) -> None:
    _green(core, MIRROR)
    light = _Light(core, BIRD)
    core.virtuals.set_active(MIRROR, False)
    core.virtuals.end_draft(BIRD, light.draft)
    assert not core.virtuals.get_or_raise(MIRROR).active


def test_the_light_in_its_way_stays_off_when_a_lasting_effect_follows(
    core: MagicMock,
) -> None:
    _green(core, MIRROR)
    _Light(core, BIRD)
    _green(core, BIRD)
    assert not core.virtuals.get_or_raise(MIRROR).active
    assert not core.virtuals.will_run(MIRROR)


def test_the_light_in_the_way_of_a_temporary_effect_waits_for_the_draft_too(
    core: MagicMock,
) -> None:
    _green(core, MIRROR)
    core.virtuals.set_effect(BIRD, "rainbow", cfg({}), fallback=30)
    light = _Light(core, BIRD)
    temporary_effects_of(core).end(light.virtual)  # as its timer does
    mirror = core.virtuals.get_or_raise(MIRROR)
    assert light.shows_draft
    assert not mirror.active
    core.virtuals.end_draft(BIRD, light.draft)
    assert mirror.active


def test_a_temporary_effect_under_the_draft_does_not_lose_who_waits(
    core: MagicMock,
) -> None:
    _green(core, MIRROR)
    light = _Light(core, BIRD)
    with core.events.automated():
        core.virtuals.set_effect(BIRD, "rainbow", cfg({}), fallback=30)
        core.virtuals.clear_effect(BIRD)
        light.virtual.clear_frame()  # as its timer does
    assert light.shows_draft
    core.virtuals.end_draft(BIRD, light.draft)
    assert core.virtuals.get_or_raise(MIRROR).active


def test_what_the_draft_displaced_makes_way_again(core: MagicMock) -> None:
    """The draft leaves for a third light. The one it displaced is in the way of
    that too, and must not run beside it."""
    add_virtual(core, "start", "Start", [["strip", 0, 4, False]])
    start = VirtualId("start")
    _green(core, MIRROR)
    light = _Light(core, BIRD)
    _green(core, start)
    assert light.lost == [LightLost.OTHER_LIGHT]
    assert not core.virtuals.get_or_raise(MIRROR).active
    assert _device(core).segments == [(start, 0, 4)]


def test_a_draft_on_the_displaced_light(core: MagicMock) -> None:
    _green(core, MIRROR)
    first = _Light(core, BIRD)
    assert not core.virtuals.is_switched_off(MIRROR)
    second = _Light(core, MIRROR)
    assert first.lost == [LightLost.OTHER_LIGHT]
    core.virtuals.end_draft(MIRROR, second.draft)
    assert _next_color(second.virtual) == GREEN


def test_a_light_without_pixels(core: MagicMock) -> None:
    with pytest.raises(Conflict):
        _Light(core, EMPTY)
    assert not core.virtuals.get_or_raise(EMPTY).runs
    with pytest.raises(NotFound):
        _Light(core, VirtualId("nope"))


def test_a_light_that_loses_its_pixels(core: MagicMock) -> None:
    light = _Light(core, BIRD)
    core.virtuals.set_segments(BIRD, [])
    assert light.lost == [LightLost.GONE]
    assert not _device(core).is_active()


def test_a_light_that_is_streamed_to(core: MagicMock) -> None:
    add_virtual(core, "part", "Part", [["matrix", 0, 9, False]])
    _green(core, VirtualId("part"))
    with refused_with(Conflict, "light_streamed_to"):
        _Light(core, MATRIX)


def test_a_device_does_not_count_as_streamed_to_by_its_own_light(
    core: MagicMock,
) -> None:
    light = _Light(core, MATRIX)
    assert not light.virtual.streaming


def test_the_drawing_thread_waits_while_a_draft_comes_or_goes(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = core.virtuals.get_or_raise(BIRD).lock
    # Watched on the draft alone: an effect of another test can go away now.
    draft = BuiltEffect(core, {}, version_of(_solid("#ff0000"), core.palette))
    held: list[bool] = []
    activate, deactivate = draft.activate, draft._deactivate

    def watched_activate(virtual: Virtual) -> None:
        held.append(lock.locked())
        activate(virtual)

    def watched_deactivate() -> None:
        held.append(lock.locked())
        deactivate()

    monkeypatch.setattr(draft, "activate", watched_activate)
    monkeypatch.setattr(draft, "_deactivate", watched_deactivate)
    core.virtuals.show_draft(BIRD, draft, MagicMock())
    core.virtuals.end_draft(BIRD, draft)
    assert held == [True, True]


def test_the_light_in_its_way_comes_back_when_the_other_is_deleted(
    core: MagicMock,
) -> None:
    """LedFx had started an effect under the draft, a playlist for instance."""
    _green(core, MIRROR)
    light = _Light(core, BIRD)
    with core.events.automated():
        _green(core, BIRD)
    core.virtuals.remove(BIRD)
    assert light.lost == [LightLost.GONE]
    assert core.virtuals.get_or_raise(MIRROR).active
    assert _device(core).segments == [(MIRROR, 0, 9)]


def test_a_light_that_is_deleted(core: MagicMock) -> None:
    light = _Light(core, BIRD)
    core.virtuals.remove(BIRD)
    assert light.lost == [LightLost.GONE]
    assert _device(core).segments == []
    core.virtuals.end_draft(BIRD, light.draft)  # late


# ---- pause, safe mode, stop --------------------------------------------------


def test_safe_mode_allows_it(core: MagicMock) -> None:
    enter_safe_mode(core)
    light = _Light(core, BIRD)
    core.virtuals.end_draft(BIRD, light.draft)


def test_a_device_stays_on_until_the_last_step(core: MagicMock) -> None:
    """The end of a draft can be one step of many."""
    light = _Light(core, BIRD)
    with core.virtuals.turning_devices_off_afterwards():
        core.virtuals.end_draft(BIRD, light.draft)
        assert _device(core).is_active()
    assert not _device(core).is_active()


@pytest.mark.parametrize("pixel_count", [50, 20])
def test_a_device_that_is_set_up_anew(core: MagicMock, pixel_count: int) -> None:
    light = _Light(core, BIRD)
    device = _device(core)
    device.pixel_count = pixel_count
    device.segments = []  # as when it has built its output again
    core.virtuals.fit_to_device("strip")
    assert device.segments == [(BIRD, 0, pixel_count - 1)]
    assert _next_frame(light.virtual) == [RED] * pixel_count


def test_a_smaller_device_pushes_it_onto_another_light(core: MagicMock) -> None:
    add_virtual(core, "end", "End", [["strip", 40, 49, False]])
    _green(core, MIRROR)
    light = _Light(core, VirtualId("end"))
    _device(core).pixel_count = 10
    core.virtuals.fit_to_device("strip")
    assert light.lost == [LightLost.OTHER_LIGHT]
    assert _device(core).segments == [(MIRROR, 0, 9)]


def test_the_global_pause_turns_its_preview_black(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    light = _Light(core, BIRD)
    core.config.flush_on_deactivate = True
    core.devices = MagicMock()
    turn_black = MagicMock()
    monkeypatch.setattr(light.virtual, "show_black_while_paused", turn_black)
    core.virtuals.set_paused(True)
    turn_black.assert_called_once_with()


def test_the_global_pause_holds_it_too(core: MagicMock) -> None:
    light = _Light(core, BIRD)
    core.virtuals.set_paused(True)
    before = _device(core).frames
    draw_frame(light.virtual)
    assert _device(core).frames == before
    core.virtuals.set_paused(False)
    draw_frame(light.virtual)
    assert _device(core).frames == before + 1


def test_nothing_shows_after_the_stop(core: MagicMock) -> None:
    light = _Light(core, BIRD)
    core.devices.deactivate_devices = MagicMock()
    core.virtuals._on_shutdown(MagicMock())
    assert light.lost == [LightLost.GONE]
    assert not light.virtual.runs
    with pytest.raises(Conflict):
        _Light(core, BIRD)
    assert not light.virtual.runs


@pytest.mark.parametrize(
    ("rows", "grouping"),
    [(1, 1), (1, 2), (1, 3), (5, 1), (5, 3)],  # 3, and 5 rows, leave pixels over
)
def test_the_blender_takes_the_picture_of_the_draft(
    core: MagicMock, rows: int, grouping: int
) -> None:
    virtual = core.virtuals.get_or_raise(MATRIX)
    core.virtuals.set_effect(MATRIX, "plasma2d", cfg({}))
    config = replace_model(virtual.config, rows=rows, grouping=grouping)
    core.virtuals.set_config(MATRIX, config)
    own = core.virtuals.get_or_raise(MATRIX).active_effect
    own.matrix = np.zeros((1, 64, 3))  # as after its first frame
    light = _Light(core, MATRIX)
    draw_frame(light.virtual)
    picture = picture_of(light.virtual)
    assert picture is not None
    assert np.asarray(picture)[0, 0].tolist() == RED
