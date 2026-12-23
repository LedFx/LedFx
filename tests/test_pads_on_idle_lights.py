"""A pad on a light without an effect: the light shows the pad's plain colour, and is
dark again after it. One that is switched off stays off."""

import json
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from aiohttp.test_utils import TestClient, TestServer

from ledfx.api.venue_override import VenueOverrideEndpoint
from ledfx.configuration.fields import DeviceIdStr, VirtualIdStr
from ledfx.configuration.models import Segment, VenueColorPads, VenuePad, replace_model
from ledfx.derived_changes import DerivedChanges
from ledfx.effect_builder.description import read_description
from ledfx.effect_builder.effect import BuiltEffect
from ledfx.effect_builder.version import version_of
from ledfx.events import Event, Events, Resource, ResourceChangedEvent
from ledfx.integrations.dmx_input import DMXInput
from ledfx.venues import VenueManager
from ledfx.virtuals import PadNotShown, Virtual
from tests.test_utilities.virtuals_core import (
    FakeDevice,
    add_venue,
    add_virtual,
    cfg,
    enter_safe_mode,
    running_core,
)
from tests.v1_golden.harness import build_app

BIRD = VirtualIdStr("dj bird")  # the whole strip
MIRROR = VirtualIdStr("mirror")  # its first 10 pixels
EMPTY = VirtualIdStr("empty")  # no pixels
MATRIX = VirtualIdStr("matrix")
STAGE = "stage"
RED = [255.0, 0.0, 0.0]
BLUE = [0.0, 0.0, 255.0]
BLACK = [0.0, 0.0, 0.0]
# running_core stops the drawing thread from calling it: here a test asks for each
# frame.
draw_frame = Virtual.draw_frame


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """The venue "stage" has every light, and the pads red, blue and a gradient."""
    for ledfx in running_core(monkeypatch):
        ledfx.events.automated = Events(ledfx).automated
        ledfx.venues = VenueManager(ledfx)
        for virtual in ledfx.virtuals.values():
            config = replace_model(virtual.config, transition_time=0)
            virtual.replace_config(config)
        add_venue(ledfx, STAGE, "Stage", 1, 3)
        gradient = "linear-gradient(90deg, #ff0000 0%, #0000ff 100%)"
        pads = [
            VenuePad(color="#ff0000"),
            VenuePad(color="#0000ff"),
            VenuePad(gradient=gradient),
        ]
        _have_lights(ledfx, MATRIX)
        ledfx.venues.update(STAGE, color_pads=VenueColorPads(rows=1, cols=3, pads=pads))
        yield ledfx


def _have_lights(core: MagicMock, *virtual_ids: VirtualIdStr) -> None:
    core.venues.update(STAGE, virtual_ids=virtual_ids)


def _light(core: MagicMock, virtual_id: VirtualIdStr = MATRIX) -> Virtual:
    return core.virtuals.get_or_raise(virtual_id)


def _start_effect(core: MagicMock, virtual_id: VirtualIdStr = MATRIX) -> None:
    """One that draws green with its first frame."""
    saved = core.saved_effects.entries()
    if not saved:
        solid = {"id": "a", "type": "solid", "params": {"color": "#00ff00"}}
        green = read_description({"version": 1, "nodes": [solid], "output": "a"})
        saved = [core.saved_effects.create("Green", green)]
    core.virtuals.set_effect(virtual_id, saved[0].id, cfg({}))


def _next_frame(virtual: Virtual) -> list[list[float]]:
    virtual.assembled_frame = None
    draw_frame(virtual)
    assert virtual.assembled_frame is not None, "no frame"
    return virtual.assembled_frame.tolist()


def _next_color(virtual: Virtual) -> list[float]:
    return _next_frame(virtual)[0]


def _is_dark(virtual: Virtual) -> bool:
    """It draws nothing, and the last that it showed is black."""
    shown = virtual._shown_frame
    return not virtual.runs and (shown is None or not shown.any())


def _not_shown_on(core: MagicMock) -> dict[str, PadNotShown]:
    return core.venues.pad_not_shown_on(STAGE)


def _has_its_pixels(virtual: Virtual) -> bool:
    """Whether its frames reach the lights: the device knows its segments."""
    (device,) = virtual._devices
    assert isinstance(device, FakeDevice)
    return virtual.id in device.overlapping_virtuals("nobody", [(0, 999)])


def _draft(core: MagicMock) -> BuiltEffect:
    """One that draws green."""
    solid = {"id": "a", "type": "solid", "params": {"color": "#00ff00"}}
    green = read_description({"version": 1, "nodes": [solid], "output": "a"})
    return BuiltEffect(core, {}, version_of(green, core.palette))


def _finish_clearing(virtual: Virtual) -> None:
    """The fake loop calls nothing later."""
    virtual.flush_pending_clear_frame()
    virtual._ledfx.virtuals._pause_after_fade(virtual)


# ---- a light without an effect ------------------------------------------------


def test_it_shows_the_pad_and_is_dark_after_it(core: MagicMock) -> None:
    light = _light(core)
    core.venues.activate_override(STAGE, 0)
    assert _next_frame(light) == [RED] * light.pixel_count
    core.venues.activate_override(STAGE, 1)
    assert _next_color(light) == BLUE
    assert _not_shown_on(core) == {}

    core.venues.clear_override(STAGE)
    assert _is_dark(light)
    assert not any(device.is_active() for device in light._devices)


def test_a_gradient_goes_along_its_pixels(core: MagicMock) -> None:
    core.venues.activate_override(STAGE, 2)
    frame = _next_frame(_light(core))
    assert (frame[0], frame[-1]) == (RED, BLUE)


def test_its_brightness_counts(core: MagicMock) -> None:
    light = _light(core)
    light.replace_config(replace_model(light.config, max_brightness=0.5))
    core.config.global_brightness = 0.5
    core.venues.activate_override(STAGE, 0)
    assert _next_color(light) == [255 / 4, 0.0, 0.0]
    assert _next_color(light) == [255 / 4, 0.0, 0.0]  # not darker with each frame


def test_nothing_else_about_it_changes(core: MagicMock) -> None:
    def stored() -> str:
        entries = [entry.model_dump(mode="json") for entry in core.config.virtuals]
        return json.dumps(entries)

    light, before = _light(core), stored()
    core.config_store.request_save.reset_mock()
    core.venues.activate_override(STAGE, 0)
    assert (light.active, light.running_effect) == (False, None)
    core.venues.clear_override(STAGE)
    assert stored() == before
    core.config_store.request_save.assert_not_called()


def test_safe_mode_allows_it(core: MagicMock) -> None:
    enter_safe_mode(core)
    core.venues.activate_override(STAGE, 0)
    assert _next_color(_light(core)) == RED


def test_an_effect_that_starts_is_tinted_and_leaves_the_plain_colour(
    core: MagicMock,
) -> None:
    light = _light(core)
    core.venues.activate_override(STAGE, 0)
    _start_effect(core)
    core.virtuals.check_and_deactivate_devices()
    assert light.active
    assert _has_its_pixels(light)
    assert _next_color(light) == RED
    core.virtuals.clear_effect(MATRIX)
    _finish_clearing(light)
    assert not light.active
    assert _next_color(light) == RED
    core.venues.clear_override(STAGE)
    assert _is_dark(light)


def test_a_draft_goes_on_after_the_pad(core: MagicMock) -> None:
    light = _light(core)
    core.venues.activate_override(STAGE, 0)
    core.virtuals.show_draft(MATRIX, _draft(core), MagicMock())
    assert _next_color(light) == [0.0, 255.0, 0.0]
    assert _not_shown_on(core) == {MATRIX: PadNotShown.DRAFT}
    core.venues.clear_override(STAGE)
    assert light.runs
    assert _has_its_pixels(light)
    assert _next_color(light) == [0.0, 255.0, 0.0]


def test_an_effect_runs_on_after_the_pad(core: MagicMock) -> None:
    light = _light(core)
    core.venues.activate_override(STAGE, 0)
    _start_effect(core)
    core.venues.clear_override(STAGE)
    assert light.active
    assert _next_color(light) == [0.0, 255.0, 0.0]


def test_a_gradient_effect_that_is_cleared_leaves_the_plain_colour(
    core: MagicMock,
) -> None:
    """Such an effect took the pad's colour itself, so no frame was made of it."""
    core.virtuals.set_effect(MATRIX, "rainbow", cfg({}))
    core.virtuals.set_effect(MATRIX, "gradient", cfg({}))
    core.venues.activate_override(STAGE, 0)
    core.virtuals.clear_effect(MATRIX)
    _finish_clearing(_light(core))
    assert _next_color(_light(core)) == RED


def test_it_follows_the_size_of_the_light(core: MagicMock) -> None:
    light = _light(core)
    core.venues.activate_override(STAGE, 0)
    core.virtuals.set_segments(MATRIX, [Segment("matrix", 0, 6, False)])
    assert _next_frame(light) == [RED] * 7
    light.replace_config(replace_model(light.config, grouping=2))
    assert _next_frame(light) == [RED] * 4


def test_a_grouping_that_was_set_while_the_light_was_dark(core: MagicMock) -> None:
    light = _light(core)
    light.replace_config(replace_model(light.config, grouping=2))
    core.venues.activate_override(STAGE, 2)
    assert len(_next_frame(light)) == light.pixel_count / 2


def test_a_light_that_joins_or_leaves(core: MagicMock) -> None:
    core.venues.activate_override(STAGE, 0)
    _have_lights(core, BIRD)
    assert _is_dark(_light(core, MATRIX))
    assert _next_color(_light(core, BIRD)) == RED
    core.venues.set_paused(STAGE, True)
    assert _is_dark(_light(core, BIRD))
    core.venues.set_paused(STAGE, False)
    core.venues.activate_override(STAGE, 0)
    core.venues.delete(STAGE)
    assert _is_dark(_light(core, BIRD))


def test_a_light_that_is_deleted(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    own = add_virtual(core, "spare", "Spare", [["strip", 20, 29, False]])
    _have_lights(core, VirtualIdStr("spare"))
    core.venues.activate_override(STAGE, 0)
    assert own.runs
    forget = core.virtuals._forget_references
    was_dark: list[bool] = []

    def note_and_forget(virtual_id: VirtualIdStr) -> None:
        was_dark.append(_is_dark(own))
        forget(virtual_id)

    monkeypatch.setattr(core.virtuals, "_forget_references", note_and_forget)
    core.virtuals.remove(VirtualIdStr("spare"))
    assert was_dark == [True], "dark before its devices are turned off"
    assert _is_dark(own)


def test_the_dmx_wash_goes_first(core: MagicMock) -> None:
    light = _light(core)
    core.venues.activate_override(STAGE, 0)
    light.set_dmx_wash((0, 0, 255), 1.0)
    assert _next_color(light) == BLUE
    light.clear_dmx_wash()
    assert _next_color(light) == RED


def test_a_colour_without_a_pad_lights_nothing(core: MagicMock) -> None:
    """A DMX mapping's own colour or wash does what it did."""
    light = _light(core)
    light.set_color_override("#ff0000")
    light.set_dmx_wash((255, 0, 0), 1.0)
    core.virtuals.check_and_deactivate_devices()
    assert not light.runs


def test_nothing_shows_after_the_stop(core: MagicMock) -> None:
    light = _light(core)
    core.venues.activate_override(STAGE, 0)
    assert _next_color(light) == RED
    core.devices.deactivate_devices = MagicMock()
    core.virtuals._on_shutdown(MagicMock())
    assert _is_dark(light)
    core.virtuals.check_and_deactivate_devices()
    assert not light.runs


@pytest.mark.parametrize("frame_hangs", [False, True])
def test_the_stop_makes_it_dark(core: MagicMock, frame_hangs: bool) -> None:
    light = _light(core)
    core.venues.activate_override(STAGE, 0)
    assert _next_color(light) == RED
    core.virtuals._blank_for_shutdown(light, frame_hangs=frame_hangs)
    assert not light.runs


async def test_a_pad_that_v1_presses(core: MagicMock) -> None:
    """Its answers are in tests/v1_golden/venues/override.json, as they were."""
    url = f"/api/venues/{STAGE}/override"
    app = build_app(core, [VenueOverrideEndpoint])
    async with TestClient(TestServer(app)) as client:
        await client.post(url, json={"pad_index": 0})
        assert _next_color(_light(core)) == RED
        await client.delete(url)
        assert _is_dark(_light(core))


# ---- a light that is switched off ---------------------------------------------


def test_a_light_that_is_switched_off_stays_off(core: MagicMock) -> None:
    light = _light(core)
    _start_effect(core)
    core.virtuals.set_active(MATRIX, False)
    core.venues.activate_override(STAGE, 0)
    assert not light.runs
    assert _not_shown_on(core) == {MATRIX: PadNotShown.SWITCHED_OFF}
    core.virtuals.set_active(MATRIX, True)
    assert _next_color(light) == RED
    assert _not_shown_on(core) == {}
    core.virtuals.set_active(MATRIX, False)
    assert not light.runs


def test_a_light_that_is_blanked_stays_dark(core: MagicMock) -> None:
    """Its effect is still stored: it is no light without one. The silence scene
    leaves lights like that too."""
    _start_effect(core)
    core.venues.activate_override(STAGE, 0)
    core.virtuals.clear_all_effects()
    assert _is_dark(_light(core))
    assert _not_shown_on(core) == {MATRIX: PadNotShown.SWITCHED_OFF}


def test_without_a_pad_nothing_is_named(core: MagicMock) -> None:
    _start_effect(core)
    core.virtuals.set_active(MATRIX, False)
    assert _not_shown_on(core) == {}


def test_the_venue_tells_when_that_changes(core: MagicMock) -> None:
    _start_effect(core)
    core.venues.activate_override(STAGE, 0)
    changes = DerivedChanges(core)
    stop = changes.watch([Resource.PAD_SET])
    core.events.fire_event.reset_mock()
    core.virtuals.set_active(MATRIX, False)
    changes.look_at(Resource.PAD_SET)
    changes.look_at(Resource.PAD_SET)
    fired = [call.args[0] for call in core.events.fire_event.call_args_list]
    told = [
        event.id
        for event in fired
        if isinstance(event, ResourceChangedEvent)
        and event.resource is Resource.PAD_SET
    ]
    assert told == [STAGE]
    stop()


# ---- pixels that another light has ---------------------------------------------


def test_it_takes_no_pixels_from_a_light_that_runs(core: MagicMock) -> None:
    _have_lights(core, MIRROR)
    _start_effect(core, BIRD)
    core.venues.activate_override(STAGE, 0)
    assert _light(core, BIRD).active
    assert not _light(core, MIRROR).runs
    assert _not_shown_on(core) == {MIRROR: PadNotShown.PIXELS_IN_USE}

    core.virtuals.set_active(BIRD, False)
    assert _next_color(_light(core, MIRROR)) == RED
    assert _not_shown_on(core) == {}


@pytest.mark.parametrize("fallback_s", [None, 5.0])
def test_it_gives_way_to_a_light_that_starts(
    core: MagicMock, fallback_s: float | None
) -> None:
    _have_lights(core, MIRROR)
    core.venues.activate_override(STAGE, 0)
    assert _light(core, MIRROR).runs
    core.virtuals.set_effect(
        BIRD, "single_color", cfg({"color": "#00ff00"}), fallback=fallback_s
    )
    assert _light(core, BIRD).active
    assert not _light(core, MIRROR).runs
    core.virtuals.clear_effect(BIRD)
    _finish_clearing(_light(core, BIRD))
    assert _next_color(_light(core, MIRROR)) == RED


def test_a_light_that_starts_takes_a_draft_and_the_pad_under_it_off(
    core: MagicMock,
) -> None:
    _have_lights(core, MIRROR)
    core.venues.activate_override(STAGE, 0)
    core.virtuals.show_draft(MIRROR, _draft(core), MagicMock())
    _start_effect(core, BIRD)
    assert _light(core, BIRD).active
    assert not _light(core, MIRROR).runs
    assert _not_shown_on(core) == {MIRROR: PadNotShown.PIXELS_IN_USE}


def test_a_light_that_waited_for_its_pixels_gets_them_back(core: MagicMock) -> None:
    """BIRD runs an effect for a while on the pixels of MIRROR, which has one too. A
    third light, without one, must not take them in between."""
    add_virtual(core, "idle", "Idle", [["strip", 0, 9, False]])
    _have_lights(core, VirtualIdStr("idle"))
    _start_effect(core, MIRROR)
    core.virtuals.set_effect(BIRD, "single_color", cfg({}), fallback=5.0)
    assert not _light(core, MIRROR).active
    core.venues.activate_override(STAGE, 0)
    core.virtuals.fire_fallback(BIRD)
    assert _light(core, MIRROR).active
    assert not _light(core, VirtualIdStr("idle")).runs


def test_it_keeps_no_light_from_running_again(core: MagicMock) -> None:
    idle = add_virtual(core, "idle", "Idle", [["strip", 0, 9, False]])
    _have_lights(core, VirtualIdStr("idle"))
    _start_effect(core, MIRROR)
    mirror = _light(core, MIRROR)
    mirror.deactivate()  # as for the temporary effect of another light
    core.venues.activate_override(STAGE, 0)
    assert idle.runs
    assert core.virtuals.running_in_the_way_of(mirror) == []
    core.virtuals.run_again(mirror)
    assert mirror.active
    assert _has_its_pixels(mirror)
    assert _is_dark(idle)


def test_two_lights_on_the_same_pixels(core: MagicMock) -> None:
    _have_lights(core, BIRD, MIRROR)
    core.venues.activate_override(STAGE, 0)
    assert _light(core, BIRD).runs
    assert _not_shown_on(core) == {MIRROR: PadNotShown.PIXELS_IN_USE}


def test_new_segments_pause_no_light_that_runs(core: MagicMock) -> None:
    core.venues.activate_override(STAGE, 0)
    _start_effect(core, MIRROR)
    core.virtuals.set_segments(MATRIX, [Segment("strip", 0, 4, False)])
    assert _light(core, MIRROR).active
    assert not _light(core).runs


def test_a_light_without_pixels(core: MagicMock) -> None:
    _have_lights(core, EMPTY)
    core.venues.activate_override(STAGE, 0)
    assert not _light(core, EMPTY).runs
    assert _not_shown_on(core) == {EMPTY: PadNotShown.NO_PIXELS}


def test_a_light_that_is_on_without_pixels(core: MagicMock) -> None:
    _start_effect(core)
    core.virtuals.set_segments(MATRIX, [])
    core.venues.activate_override(STAGE, 0)
    assert _light(core).active
    assert _not_shown_on(core) == {MATRIX: PadNotShown.NO_PIXELS}


def test_a_device_that_gets_smaller_pauses_no_light_for_a_pad(core: MagicMock) -> None:
    """Both lights end on its last pixel then."""
    idle = add_virtual(core, "idle", "Idle", [["strip", 20, 29, False]])
    runs = add_virtual(core, "runs", "Runs", [["strip", 30, 39, False]])
    _have_lights(core, VirtualIdStr("idle"))
    _start_effect(core, VirtualIdStr("runs"))
    core.venues.activate_override(STAGE, 0)
    assert idle.runs
    core.devices.get_or_raise("strip").pixel_count = 25
    core.virtuals.fit_to_device(DeviceIdStr("strip"))
    assert runs.active
    assert _has_its_pixels(runs)
    assert _is_dark(idle)


def test_a_device_that_is_set_up_anew(core: MagicMock) -> None:
    core.venues.activate_override(STAGE, 0)
    core.virtuals.fit_to_device(DeviceIdStr("matrix"))
    light = _light(core)
    assert _next_frame(light) == [RED] * light.pixel_count
    (device,) = light._devices
    assert isinstance(device, FakeDevice)
    assert device.overlapping_virtuals("nobody", [(0, 999)]) == {MATRIX}


# ---- a pad that DMX presses ----------------------------------------------------


def _press(integration: DMXInput, value: int) -> None:
    integration._on_dmx("192.0.2.7", 0, bytes([value]))
    integration._process()


BUTTON: dict[str, object] = {
    "id": "dmx_0000000001",
    "name": "Button",
    "type": "trigger",
    "channels": [1],
    "venue_id": STAGE,
    "pad_index": 0,
}


def _desk(core: MagicMock, *mappings: dict[str, object]) -> DMXInput:
    return DMXInput(core, DMXInput.Config(), False, list(mappings))


@pytest.mark.parametrize("showed_another_pad", [False, True])
def test_a_light_that_holds_off_dmx_joins_a_pad_that_dmx_pressed(
    core: MagicMock, showed_another_pad: bool
) -> None:
    """It gets no frame of it."""
    bird = _light(core, BIRD)
    if showed_another_pad:
        add_venue(core, "bar", "Bar", 1, 1)
        core.venues.update("bar", virtual_ids=[BIRD])
        core.venues.activate_override("bar", 0)
    core.virtuals.set_dmx_paused(BIRD, True)
    integration = _desk(core, BUTTON)
    _press(integration, 0)
    _press(integration, 255)
    core.venues.update(STAGE, virtual_ids=[MATRIX, BIRD], move=True)
    assert _is_dark(bird)
    assert bird.color_override is None
    assert _not_shown_on(core) == {BIRD: PadNotShown.DMX_PAUSED}
    _press(integration, 255)
    core.virtuals.set_dmx_paused(BIRD, False)
    _press(integration, 255)
    assert _next_color(bird) == RED


def test_a_light_that_joins_and_lets_dmx_in_at_once_shows_the_pad(
    core: MagicMock,
) -> None:
    """No DMX came between, so its mapping never saw it paused."""
    bird = _light(core, BIRD)
    core.virtuals.set_dmx_paused(BIRD, True)
    integration = _desk(core, BUTTON)
    _press(integration, 0)
    _press(integration, 255)
    core.venues.update(STAGE, virtual_ids=[MATRIX, BIRD], move=True)
    core.virtuals.set_dmx_paused(BIRD, False)
    _press(integration, 255)
    assert _next_color(bird) == RED


@pytest.mark.parametrize(
    "mapping",
    [
        {"type": "color", "channels": [1, 2, 3], "virtual_id": MATRIX},
        {"type": "fixture", "channels": [4, 1, 2, 3], "virtual_id": MATRIX},
    ],
    ids=["color", "wash"],
)
def test_a_light_that_a_desk_gives_another_colour_is_named(
    core: MagicMock, mapping: dict[str, object]
) -> None:
    """And whoever watches the pads hears of it."""
    core.venues.activate_override(STAGE, 0)
    integration = _desk(core, {**mapping, "id": "dmx_0000000002"})
    _press(integration, 0)
    told: list[str] = []

    def note(event: Event) -> None:
        if isinstance(event, ResourceChangedEvent):
            told.append("changed")

    core.derived_changes.look_soon.side_effect = lambda: told.append("look")
    core.events.fire_event.side_effect = note
    integration._on_dmx("192.0.2.7", 0, bytes([0, 0, 255, 255]))
    integration._process()
    assert _next_color(_light(core)) == BLUE
    assert _not_shown_on(core) == {MATRIX: PadNotShown.DMX_COLOR}
    assert len(told) == 1

    told.clear()
    integration._on_dmx("192.0.2.7", 0, bytes([0, 0, 200, 255]))
    integration._process()
    assert told == []  # not of every shade
    integration._release_all()
    assert _next_color(_light(core)) == RED
    assert _not_shown_on(core) == {}
    assert len(told) == 1


def test_a_desk_that_sends_the_colour_of_the_pad(core: MagicMock) -> None:
    """The desk still sets it, so nobody has to hear of a shade that is the same."""
    core.venues.activate_override(STAGE, 0)
    mapping = {"type": "color", "channels": [1, 2, 3], "virtual_id": MATRIX}
    integration = _desk(core, {**mapping, "id": "dmx_0000000002"})
    _press(integration, 0)
    _press(integration, 200)
    assert _not_shown_on(core) == {MATRIX: PadNotShown.DMX_COLOR}
    _press(integration, 255)
    assert _next_color(_light(core)) == RED
    assert _not_shown_on(core) == {MATRIX: PadNotShown.DMX_COLOR}

    core.events.fire_event.reset_mock()
    integration._release_all()
    assert _not_shown_on(core) == {}
    [told] = core.events.fire_event.call_args_list
    assert (told.args[0].resource, told.args[0].id) == (Resource.VIRTUAL, MATRIX)


def test_a_light_that_holds_off_dmx_gets_no_pad_from_a_second_input(
    core: MagicMock,
) -> None:
    mapping = {"type": "color", "channels": [1, 2, 3], "virtual_id": MATRIX}
    colors = _desk(core, {**mapping, "id": "dmx_0000000002"})
    buttons = _desk(core, BUTTON)
    for integration in (colors, buttons):
        _press(integration, 0)
    _press(colors, 200)
    core.virtuals.set_dmx_paused(MATRIX, True)
    _press(buttons, 255)
    colors._release_all()
    assert _light(core).color_override is None
    assert _is_dark(_light(core))
    assert _not_shown_on(core) == {MATRIX: PadNotShown.DMX_PAUSED}


def test_a_pad_that_dmx_presses(core: MagicMock) -> None:
    integration = _desk(core, BUTTON)
    light = _light(core)
    _press(integration, 0)
    _press(integration, 255)
    assert _next_color(light) == RED

    # The pause of a light holds off DMX, also while the button is down.
    light.set_dmx_paused(True)
    _press(integration, 255)
    assert _is_dark(light)
    assert _not_shown_on(core) == {MATRIX: PadNotShown.DMX_PAUSED}
    light.set_dmx_paused(False)
    _press(integration, 255)
    assert _next_color(light) == RED
    _press(integration, 0)
    assert _is_dark(light)
