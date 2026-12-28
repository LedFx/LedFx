"""Notices about what LedFx works out from the virtuals."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import DeviceId, VirtualId
from ledfx.configuration.models import (
    EffectPart,
    IntegrationEntry,
    Scene,
    Segment,
    VenueColorPads,
    VenuePad,
    replace_model,
)
from ledfx.derived_changes import LOOK_EVERY_S, DerivedChanges
from ledfx.effect_builder.description import read_description
from ledfx.effect_builder.effect import BuiltEffect
from ledfx.effect_builder.version import version_of
from ledfx.events import (
    DeviceGeometryChangedEvent,
    EffectClearedEvent,
    EffectSetEvent,
    EffectUpdatedEvent,
    Event,
    Events,
    Resource,
    ResourceChangedEvent,
    VirtualConfigUpdateEvent,
    VirtualPauseEvent,
    VirtualRemovedEvent,
)
from ledfx.integrations import IntegrationManager
from ledfx.integrations.wled_audio_sync import WledAudioSync
from ledfx.scenes import SceneManager
from ledfx.venues import VenueManager
from tests.test_utilities.fake_loop import FakeLoop
from tests.test_utilities.virtuals_core import add_venue, cfg, running_core

DERIVED = (Resource.SCENE, Resource.PRESET, Resource.DEVICE)
BIRD = VirtualId("dj bird")


class Lights:
    """dj bird, which a slider changes, and what is said of the rest."""

    def __init__(self, core: MagicMock) -> None:
        core.loop = self.loop = FakeLoop()
        core.events = Events(core)
        core.config.scenes["calm"] = Scene.model_validate(
            {
                "name": "Calm",
                "virtuals": {
                    BIRD: {
                        "action": "activate",
                        "type": "rainbow",
                        "config": {"speed": 2.0},
                    }
                },
            }
        )
        core.scenes = SceneManager(core)
        core.virtuals.set_effect(BIRD, "rainbow", cfg({"speed": 1.0}))
        self.core = core
        self.changes = DerivedChanges(core)
        self._said: list[tuple[str, str | None]] = []
        core.events.add_listener(self._listen, Event.RESOURCE_CHANGED)
        self.loop.run_ready()

    def _listen(self, event: ResourceChangedEvent) -> None:
        if event.resource in DERIVED:
            self._said.append((event.resource, event.id))

    def speed(self, speed: float) -> None:
        self.core.virtuals.patch_effect(BIRD, cfg({"speed": speed}))

    def save_effect(self) -> str:
        """One that somebody built, with a color to set. Its type."""
        built = read_description(
            {
                "version": 1,
                "nodes": [{"id": "a", "type": "solid", "params": {"color": "#ff0000"}}],
                "output": "a",
                "dials": [{"id": "color", "node": "a", "param": "color"}],
            }
        )
        return self.core.saved_effects.create("Mine", built).id

    def said(self, *, after: float = 0.0) -> list[tuple[str, str | None]]:
        """What was said since the last call, in the seconds that pass now."""
        self.loop.advance(after)
        self.loop.run_ready()
        said = list(self._said)
        self._said.clear()
        return said


@pytest.fixture
def lights(monkeypatch: pytest.MonkeyPatch) -> Iterator[Lights]:
    for core in running_core(monkeypatch):
        yield Lights(core)


def test_a_scene_becomes_active_and_no_longer_is(lights: Lights) -> None:
    lights.changes.watch([Resource.SCENE])
    lights.speed(2.0)
    assert lights.said(after=LOOK_EVERY_S) == [("scene", "calm")]
    lights.speed(3.0)
    assert lights.said(after=LOOK_EVERY_S) == [("scene", "calm")]


def test_a_slider_that_changes_nothing_else_says_nothing(lights: Lights) -> None:
    lights.changes.watch([Resource.SCENE])
    looks = MagicMock(wraps=lights.core.scenes.active_ids)
    lights.core.scenes.active_ids = looks
    for step in range(100):  # two seconds
        lights.speed(3.0 + step / 100)
        assert lights.said(after=0.02) == []
    assert looks.call_count <= 2 / LOOK_EVERY_S + 1


def test_a_preset_is_shown_by_a_light(lights: Lights) -> None:
    lights.core.presets.create("rainbow", "Fast", {"speed": 9.0})
    lights.changes.watch([Resource.PRESET])
    lights.said()
    lights.speed(9.0)
    assert lights.said(after=LOOK_EVERY_S) == [("preset", "rainbow")]
    lights.speed(8.0)
    assert lights.said(after=LOOK_EVERY_S) == [("preset", "rainbow")]


def test_a_preset_is_shown_by_a_part(lights: Lights) -> None:
    virtuals = lights.core.virtuals
    mask = EffectPart(type="rainbow")
    virtuals.set_effect(VirtualId("matrix"), "blender", cfg({}), parts={"mask": mask})
    lights.changes.watch([Resource.PRESET])
    lights.said()
    virtuals.patch_part(VirtualId("matrix"), "mask", cfg({"speed": 7.0}))
    assert lights.said(after=LOOK_EVERY_S) == [("preset", "rainbow")]


def test_a_saved_effect_that_runs_already_shows_its_presets(lights: Lights) -> None:
    mine = lights.save_effect()
    lights.core.presets.create(mine, "Blue", {"color": "#0000ff"})
    lights.core.virtuals.set_effect(BIRD, mine, cfg({"color": "#0000ff"}))
    lights.changes.watch(DERIVED)
    lights.said()
    lights.core.virtuals.patch_effect(BIRD, cfg({"color": "#00ff00"}))
    assert lights.said(after=LOOK_EVERY_S) == [("preset", mine)]


def test_a_saved_effect_starts_and_the_last_light_leaves_it(lights: Lights) -> None:
    mine = lights.save_effect()
    lights.changes.watch([Resource.PRESET])
    lights.said()
    lights.core.virtuals.set_effect(BIRD, mine, cfg({}))  # its preset "reset"
    assert ("preset", mine) in lights.said(after=LOOK_EVERY_S)
    lights.core.virtuals.set_effect(BIRD, "rainbow", cfg({"speed": 7.0}))
    assert lights.said(after=LOOK_EVERY_S) == [("preset", mine)]


def test_an_effect_that_is_saved_and_deleted_while_a_client_watches(
    lights: Lights,
) -> None:
    lights.changes.watch([Resource.PRESET])
    mine = lights.save_effect()
    lights.said(after=LOOK_EVERY_S)
    lights.core.virtuals.set_effect(BIRD, mine, cfg({}))
    assert ("preset", mine) in lights.said(after=LOOK_EVERY_S)
    lights.core.virtuals.set_effect(BIRD, "rainbow", cfg({"speed": 7.0}))
    lights.said(after=LOOK_EVERY_S)
    lights.core.saved_effects.delete(mine)
    lights.said(after=LOOK_EVERY_S)
    lights.speed(6.0)
    assert lights.said(after=LOOK_EVERY_S) == []


def test_a_watch_that_fails_leaves_nothing_behind(
    lights: Lights, monkeypatch: pytest.MonkeyPatch
) -> None:
    listeners = dict(lights.core.events._listeners)
    with monkeypatch.context() as broken:
        broken.setattr(lights.core.presets, "drawn", MagicMock(side_effect=OSError))
        with pytest.raises(OSError):
            lights.changes.watch(DERIVED)
    assert lights.core.events._listeners == listeners
    lights.changes.look_at(Resource.SCENE)
    assert lights.said() == []
    lights.speed(2.0)
    lights.changes.watch(DERIVED)()  # one that comes and goes
    assert lights.core.events._listeners == listeners


def test_a_virtual_joins_a_device_and_stops_there(lights: Lights) -> None:
    lights.changes.watch([Resource.DEVICE])
    empty = VirtualId("empty")
    lights.core.virtuals.set_segments(empty, [Segment("matrix", 0, 9, False)])
    assert lights.said(after=LOOK_EVERY_S) == [("device", "matrix")]
    lights.core.virtuals.set_active(BIRD, False)
    assert lights.said(after=LOOK_EVERY_S) == [("device", "strip")]


def test_a_light_says_that_it_can_show_fewer_frames(lights: Lights) -> None:
    """As a Twinkly does once LedFx has read it."""
    lights.changes.watch([Resource.DEVICE])
    lights.core.devices.get("strip").max_refresh_rate = 25
    lights.core.events.fire_event(DeviceGeometryChangedEvent(DeviceId("strip")))
    assert lights.said(after=LOOK_EVERY_S) == [("device", "strip")]


def test_a_change_back_from_what_a_client_read_is_said(lights: Lights) -> None:
    """It read active: true between two looks."""
    lights.changes.watch([Resource.SCENE])
    lights.speed(2.0)
    lights.changes.look_at(Resource.SCENE)  # as the route does
    assert lights.said() == [("scene", "calm")]
    lights.speed(3.0)
    assert lights.said(after=LOOK_EVERY_S) == [("scene", "calm")]


def test_whoever_comes_later_costs_the_first_nothing(lights: Lights) -> None:
    lights.changes.watch([Resource.SCENE])
    lights.speed(2.0)
    lights.changes.watch([Resource.SCENE])
    assert lights.said() == [("scene", "calm")]


def test_nothing_is_worked_out_while_nobody_watches(lights: Lights) -> None:
    listeners = dict(lights.core.events._listeners)
    stops = [lights.changes.watch(DERIVED) for _ in range(2)]
    lights.speed(2.0)
    lights.loop.run_ready()
    stops[0]()
    stops[0]()  # a second time does nothing
    assert lights.loop.armed_timers
    stops[1]()
    assert lights.loop.armed_timers == []
    assert lights.core.events._listeners == listeners
    lights.speed(3.0)
    assert lights.said(after=1) == []


def test_what_is_new_is_said_by_whoever_made_it(lights: Lights) -> None:
    lights.changes.watch([Resource.SCENE])
    lights.core.config.scenes["new"] = Scene.model_validate(
        {"name": "New", "virtuals": {BIRD: {"action": "ignore"}}}
    )
    lights.core.events.fire_event(ResourceChangedEvent(Resource.SCENE, "new"))
    assert lights.said(after=LOOK_EVERY_S) == [("scene", "new")]


@pytest.mark.parametrize(
    "cause",
    [
        DeviceGeometryChangedEvent(DeviceId("strip")),
        EffectClearedEvent(BIRD),
        EffectSetEvent("Rainbow", "rainbow", BIRD, "rainbow", True, False),
        EffectUpdatedEvent("rainbow", BIRD),
        VirtualConfigUpdateEvent(BIRD, {}),
        VirtualPauseEvent(BIRD, True),
        VirtualRemovedEvent(BIRD),
        ResourceChangedEvent(Resource.COLOR, "usr_red0000000"),
        ResourceChangedEvent(Resource.EFFECT, "usr_waves00000"),
        ResourceChangedEvent(Resource.GRADIENT, "usr_dusk000000"),
        ResourceChangedEvent(Resource.PRESET, "rainbow"),
        ResourceChangedEvent(Resource.SCENE, "calm"),
        ResourceChangedEvent(Resource.VIRTUAL, BIRD),
    ],
    ids=lambda cause: getattr(cause, "resource", cause.event_type),
)
def test_what_can_move_one_of_them_is_looked_into(lights: Lights, cause: Event) -> None:
    lights.changes.watch(DERIVED)
    lights.core.events.fire_event(cause)
    lights.loop.run_ready()
    assert lights.loop.armed_timers


def test_two_lights_that_swap_a_preset(lights: Lights) -> None:
    """Each of them has a list of presets that changes."""
    matrix = VirtualId("matrix")
    lights.core.presets.create("rainbow", "Fast", {"speed": 9.0})
    lights.core.virtuals.set_effect(matrix, "rainbow", cfg({"speed": 9.0}))
    lights.changes.watch([Resource.PRESET])
    lights.said()
    lights.speed(9.0)
    lights.core.virtuals.patch_effect(matrix, cfg({"speed": 1.0}))
    assert lights.said(after=LOOK_EVERY_S) == [("preset", "rainbow")]


def test_a_read_looks_only_at_what_it_shows(
    lights: Lights, monkeypatch: pytest.MonkeyPatch
) -> None:
    lights.changes.watch(DERIVED)
    lights.said()
    compared = MagicMock(wraps=lights.core.scenes.active_ids)
    monkeypatch.setattr(lights.core.scenes, "active_ids", compared)
    lights.speed(2.0)
    lights.changes.look_at(Resource.DEVICE)
    compared.assert_not_called()
    # The scene's own notice still comes.
    assert ("scene", "calm") in lights.said(after=LOOK_EVERY_S)


def test_what_moves_none_of_them_is_not_looked_into(lights: Lights) -> None:
    lights.changes.watch(DERIVED)
    lights.core.events.fire_event(ResourceChangedEvent(Resource.PAD_SET, "club"))
    lights.loop.run_ready()
    assert lights.loop.armed_timers == []


def test_a_look_compares_first_what_differed_the_last_time(
    lights: Lights, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With many lights and scenes that is most of the work saved."""
    entry = {"action": "activate", "type": "rainbow", "config": {"speed": 1.0}}
    lights.core.config.scenes["both"] = Scene.model_validate(
        {"name": "Both", "virtuals": {"matrix": entry, BIRD: entry}}
    )
    lights.core.virtuals.set_effect(VirtualId("matrix"), "rainbow", cfg({"speed": 1.0}))
    lights.changes.watch([Resource.SCENE])
    lights.speed(3.0)
    assert lights.said(after=LOOK_EVERY_S) == [("scene", "both")]
    compared = MagicMock(wraps=lights.core.scenes.started_effect)
    monkeypatch.setattr(lights.core.scenes, "started_effect", compared)
    lights.speed(4.0)
    assert lights.said(after=LOOK_EVERY_S) == []
    assert compared.call_count == 2  # dj bird's entry in each of the two scenes
    lights.speed(1.0)
    assert lights.said(after=LOOK_EVERY_S) == [("scene", "both")]


def test_a_wled_that_follows_the_sound_and_is_lit(lights: Lights) -> None:
    """Its own effects don't show then."""
    device_id = lights.core.virtuals.get(BIRD).segments[0][0]
    config = {"name": "Sound", "send_to": "chosen", "device_ids": [device_id]}
    entry = IntegrationEntry(id="sound", type="wled_audio_sync", config=config)
    lights.core.integrations = IntegrationManager(lights.core)
    lights.core.integrations.create_from_config([entry])
    said: list[str | None] = []

    def listen(event: ResourceChangedEvent) -> None:
        if event.resource is Resource.INTEGRATION:
            said.append(event.id)

    lights.core.events.add_listener(listen, Event.RESOURCE_CHANGED)
    lights.changes.watch([Resource.INTEGRATION])
    lights.speed(3.0)
    lights.loop.advance(LOOK_EVERY_S)
    assert said == []
    lights.core.virtuals.set_active(BIRD, False)
    lights.loop.advance(LOOK_EVERY_S)
    assert said == ["sound"]


def test_a_light_that_is_off_lights_a_wled_with_a_draft_or_a_pad(
    lights: Lights,
) -> None:
    core = lights.core
    core.derived_changes = lights.changes
    core.venues = VenueManager(core)
    add_venue(core, "stage", "Stage", 1, 1)
    pads = VenueColorPads(rows=1, cols=1, pads=[VenuePad(color="#ff0000")])
    core.venues.update("stage", virtual_ids=[BIRD], color_pads=pads)
    core.virtuals.clear_effect(BIRD)
    bird = core.virtuals.get(BIRD)
    bird.end_transition()
    core.virtuals.set_active(BIRD, False)
    device_id = bird.segments[0][0]
    config = {"name": "Sound", "send_to": "chosen", "device_ids": [device_id]}
    entry = IntegrationEntry(id="sound", type="wled_audio_sync", config=config)
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config([entry])
    sound = core.integrations.get("sound")
    assert isinstance(sound, WledAudioSync)
    said: list[str | None] = []

    def listen(event: ResourceChangedEvent) -> None:
        if event.resource is Resource.INTEGRATION:
            said.append(event.id)

    core.events.add_listener(listen, Event.RESOURCE_CHANGED)
    lights.changes.watch([Resource.INTEGRATION])

    def is_lit_and_told() -> tuple[bool, list[str | None]]:
        lights.loop.advance(LOOK_EVERY_S)
        lights.loop.run_ready()
        told = list(said)
        said.clear()
        return sound.lights_on() != {}, told

    assert is_lit_and_told() == (False, [])
    solid = {"id": "a", "type": "solid", "params": {"color": "#00ff00"}}
    green = read_description({"version": 1, "nodes": [solid], "output": "a"})
    draft = BuiltEffect(core, {}, version_of(green, core.palette))
    core.virtuals.show_draft(BIRD, draft, MagicMock())
    assert is_lit_and_told() == (True, ["sound"])
    core.virtuals.end_draft(BIRD, draft)
    assert is_lit_and_told() == (False, ["sound"])

    core.venues.activate_override("stage", 0)
    assert is_lit_and_told() == (True, ["sound"])
    core.virtuals.set_config(BIRD, replace_model(bird.config, preview_only=True))
    assert is_lit_and_told() == (False, ["sound"])
    core.virtuals.set_config(BIRD, replace_model(bird.config, preview_only=False))
    assert is_lit_and_told() == (True, ["sound"])
    core.venues.clear_override("stage")
    assert is_lit_and_told() == (False, ["sound"])


def test_other_resources_are_not_watched(lights: Lights) -> None:
    listeners = dict(lights.core.events._listeners)
    lights.changes.watch([Resource.COLOR, Resource.CONFIG])
    assert lights.core.events._listeners == listeners
