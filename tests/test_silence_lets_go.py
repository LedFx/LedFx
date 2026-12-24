"""silence_scene.let_go: when the music stops, LedFx stops sending to the lights,
and takes them back when it returns."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio

from ledfx.configuration.fields import DeviceId, VirtualId
from ledfx.configuration.models import OneshotParams, Scene, SilenceSceneConfig
from ledfx.devices import Device, DeviceManager
from ledfx.effect_builder.description import read_description
from ledfx.effect_builder.effect import BuiltEffect
from ledfx.effect_builder.version import version_of
from ledfx.events import EffectCycleCompleteEvent
from ledfx.integrations.dmx_input import DMXInput
from ledfx.playlists import PlaylistManager
from ledfx.scenes import SceneManager
from ledfx.settings import Settings
from ledfx.silence_scene import SilenceSceneController
from ledfx.venues import VenueManager
from ledfx.virtuals import Virtual
from tests.test_silence_scene import _AudioService as AudioService
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import (
    add_virtual,
    cfg,
    deliver_events,
    install_virtuals,
    no_render,
    stop_virtuals,
)

STRIP = VirtualId("strip")
OTHER = VirtualId("other")


@pytest_asyncio.fixture
async def ledfx(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> AsyncIterator[MagicMock]:
    """A 4 px lamp with rainbow on it, the scenes "party" and "quiet" that put
    gradient there, and the setting on."""
    monkeypatch.setattr(Virtual, "draw_frame", no_render)
    ledfx = fake_ledfx({})
    deliver_events(ledfx)  # first: the virtuals keep the events they are given
    install_virtuals(ledfx)
    ledfx.config_dir = str(tmp_path)
    ledfx.audio_service = AudioService()
    ledfx.devices = DeviceManager(ledfx, context_of_core(ledfx))
    ledfx.settings = Settings(ledfx)
    for scene_id in ("party", "quiet"):
        ledfx.config.scenes[scene_id] = Scene.model_validate(
            {
                "name": scene_id,
                "virtuals": {"strip": {"type": "gradient", "config": {}}},
            }
        )
    ledfx.scenes = SceneManager(ledfx)
    ledfx.playlists = PlaylistManager(ledfx)
    ledfx.config.silence_scene = SilenceSceneConfig(
        enabled=True, timeout_seconds=60, let_go=True
    )
    ledfx.devices.create(
        id="lamp",
        type="dummy",
        config={"name": "lamp", "pixel_count": 4},
        context=context_of_core(ledfx),
    )
    rainbow: Mapping[str, object] = {"type": "rainbow", "config": {}}
    add_virtual(ledfx, "strip", "Strip", [["lamp", 0, 3, False]], effect=rainbow)
    await settle()
    yield ledfx
    await ledfx.playlists.stop()
    stop_virtuals(ledfx)


async def settle() -> None:
    """What was started runs, and its events are delivered."""
    for _ in range(8):
        await asyncio.sleep(0)


def is_sent_to(ledfx: MagicMock) -> bool:
    lamp = ledfx.devices.get("lamp")
    assert isinstance(lamp, Device)
    return lamp._supervisor.wanted


def running_effect(ledfx: MagicMock) -> str:
    return ledfx.virtuals.get_or_raise(STRIP).active_effect.type


async def the_music_stops(ledfx: MagicMock) -> SilenceSceneController:
    """The timeout is over too."""
    controller = SilenceSceneController(ledfx)
    ledfx.silence_scene = controller
    controller.start_monitoring()
    await silence(controller)
    return controller


async def silence(controller: SilenceSceneController) -> None:
    controller.report_volume(0.0)
    await settle()
    controller._cancel_timer()
    controller._timeout_elapsed()
    await settle()


async def sound(controller: SilenceSceneController) -> None:
    controller.report_volume(1.0)
    await settle()


async def start_playlist(ledfx: MagicMock) -> None:
    """Plays "party", then "quiet", a minute each."""
    playlist = await ledfx.playlists.create_or_replace(
        {
            "name": "Evening",
            "items": [{"scene_id": "party"}, {"scene_id": "quiet"}],
            "default_duration_ms": 60_000,
        }
    )
    assert await ledfx.playlists.start(playlist["id"])
    await settle()


async def test_the_lights_are_let_go_and_taken_back(
    ledfx: MagicMock, tmp_path: Path
) -> None:
    controller = await the_music_stops(ledfx)
    assert not is_sent_to(ledfx)
    assert controller.shown.lights_let_go
    assert controller.shown.state == "silence_active"
    assert not controller.shown.recovery_pending
    assert running_effect(ledfx) == "rainbow"
    assert not list(tmp_path.iterdir())

    await sound(controller)
    assert is_sent_to(ledfx)
    assert not controller.shown.lights_let_go
    assert controller.shown.state == "normal"
    assert running_effect(ledfx) == "rainbow"

    await silence(controller)
    assert not is_sent_to(ledfx)
    controller.stop_monitoring()


async def test_the_playlist_waits_for_the_music(ledfx: MagicMock) -> None:
    await start_playlist(ledfx)
    controller = await the_music_stops(ledfx)
    assert (await ledfx.playlists.get_state())["paused"] is True

    await sound(controller)
    assert (await ledfx.playlists.get_state())["paused"] is False
    controller.stop_monitoring()


async def test_a_playlist_paused_before_stays_paused(ledfx: MagicMock) -> None:
    await start_playlist(ledfx)
    await ledfx.playlists.pause()
    await settle()
    controller = await the_music_stops(ledfx)

    await sound(controller)
    assert is_sent_to(ledfx)
    assert (await ledfx.playlists.get_state())["paused"] is True
    controller.stop_monitoring()


async def set_effect(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(STRIP, "single_color", cfg({}))


async def activate_scene(ledfx: MagicMock) -> None:
    ledfx.scenes.activate("party")


async def activate_a_scene_without_effects(ledfx: MagicMock) -> None:
    """Its activation is all that tells of it."""
    ledfx.config.scenes["quiet"] = Scene.model_validate({"name": "Quiet"})
    ledfx.scenes.activate("quiet")


@pytest.mark.parametrize(
    "act",
    [set_effect, activate_scene, activate_a_scene_without_effects, start_playlist],
)
async def test_what_a_person_starts_takes_the_lights_back(
    ledfx: MagicMock, act: Callable[[MagicMock], Awaitable[None]]
) -> None:
    controller = await the_music_stops(ledfx)
    assert not is_sent_to(ledfx)

    await act(ledfx)
    await settle()

    assert is_sent_to(ledfx)
    assert controller.shown.state == "normal"
    assert not controller.shown.lights_let_go
    controller.stop_monitoring()


async def flash(ledfx: MagicMock) -> None:
    ledfx.virtuals.oneshot(STRIP, OneshotParams(hold_ms=100))


async def flash_all(ledfx: MagicMock) -> None:
    ledfx.virtuals.oneshot(None, OneshotParams(hold_ms=100))


async def force_a_color(ledfx: MagicMock) -> None:
    ledfx.virtuals.force_color(STRIP, "#ffffff")


def stage(ledfx: MagicMock) -> str:
    """The id of a venue with a pad and the strip."""
    ledfx.venues = VenueManager(ledfx)
    venue_id, _ = ledfx.venues.create("Stage", rows=1, cols=1, virtual_ids=[STRIP])
    return venue_id


async def press_a_pad(ledfx: MagicMock) -> None:
    venue_id = stage(ledfx)
    ledfx.venues.activate_override(venue_id, 0)


async def press_a_pad_on_a_desk(ledfx: MagicMock) -> None:
    button = {"name": "Button", "type": "trigger", "venue_id": stage(ledfx)}
    desk = DMXInput(
        ledfx, DMXInput.Config(), False, [{**button, "channels": [1], "pad_index": 0}]
    )
    for value in (0, 255):
        desk._on_dmx("10.0.0.2", 0, bytes([value]))
        desk._process()


@pytest.mark.parametrize(
    "act",
    [flash, flash_all, force_a_color, press_a_pad, press_a_pad_on_a_desk],
)
async def test_what_a_person_asks_to_see_takes_the_lights_back(
    ledfx: MagicMock, act: Callable[[MagicMock], Awaitable[None]]
) -> None:
    controller = await the_music_stops(ledfx)
    assert not is_sent_to(ledfx)

    await act(ledfx)
    await settle()

    assert is_sent_to(ledfx)
    assert controller.shown.state == "normal"
    controller.stop_monitoring()


async def test_only_a_wash_that_changes_takes_the_lights_back(
    ledfx: MagicMock,
) -> None:
    """A desk sends all the time, also the same."""
    ledfx.venues = VenueManager(ledfx)
    channels = {"dimmer": 1, "r": 2, "g": 3, "b": 4}
    mapping = {"name": "Wash", "type": "fixture", "virtual_id": "strip"}
    desk = DMXInput(
        ledfx, DMXInput.Config(), False, [{**mapping, "channels": channels}]
    )

    async def send(dimmer: int) -> None:
        desk._on_dmx("10.0.0.2", 0, bytes([dimmer, 255, 0, 0]))
        desk._process()
        await settle()

    await send(100)
    await send(100)
    controller = await the_music_stops(ledfx)

    await send(100)
    assert not is_sent_to(ledfx)
    await send(0)  # there is nothing to see
    assert not is_sent_to(ledfx)
    await send(120)
    assert is_sent_to(ledfx)
    controller.stop_monitoring()


async def test_a_desk_that_comes_back_takes_the_lights_back(
    ledfx: MagicMock,
) -> None:
    """Also with the wash it had when it stopped sending."""
    ledfx.venues = VenueManager(ledfx)
    channels = {"dimmer": 1, "r": 2, "g": 3, "b": 4}
    mapping = {"name": "Wash", "type": "fixture", "virtual_id": "strip"}
    desk = DMXInput(
        ledfx, DMXInput.Config(), False, [{**mapping, "channels": channels}]
    )
    for _ in range(2):
        desk._on_dmx("10.0.0.2", 0, bytes([100, 255, 0, 0]))
        desk._process()
    desk._release_all()  # it has been silent for too long
    controller = await the_music_stops(ledfx)
    assert not is_sent_to(ledfx)

    desk._on_dmx("10.0.0.2", 0, bytes([100, 255, 0, 0]))
    desk._process()
    await settle()

    assert is_sent_to(ledfx)
    controller.stop_monitoring()


async def test_a_flash_leaves_the_silence_scene_on(ledfx: MagicMock) -> None:
    """It shows there, as LedFx still sends."""
    ledfx.settings.update({"silence_scene": {"scene_id": "quiet"}})
    controller = await the_music_stops(ledfx)
    if controller._operation is not None:
        await controller._operation
    assert controller.state == "silence_active"

    await flash(ledfx)
    await settle()

    assert controller.state == "silence_active"
    controller.stop_monitoring()


async def test_clearing_an_effect_ends_the_silence_scene(ledfx: MagicMock) -> None:
    """LedFx still sends then, so the user sees what they changed."""
    ledfx.settings.update({"silence_scene": {"scene_id": "quiet"}})
    controller = await the_music_stops(ledfx)
    if controller._operation is not None:
        await controller._operation
    assert controller.state == "silence_active"

    ledfx.virtuals.clear_effect(STRIP)
    await settle()

    assert controller.state == "normal"
    controller.stop_monitoring()


async def test_brightness_and_a_pause_take_nothing_back(ledfx: MagicMock) -> None:
    controller = await the_music_stops(ledfx)

    ledfx.settings.update({"global_brightness": 0.5})
    ledfx.virtuals.set_paused(True)
    ledfx.virtuals.set_paused(False)
    await settle()

    assert not is_sent_to(ledfx)
    controller.stop_monitoring()


def add_a_second_light(ledfx: MagicMock) -> None:
    ledfx.devices.create(
        id="other",
        type="dummy",
        config={"name": "other", "pixel_count": 4},
        context=context_of_core(ledfx),
    )
    rainbow: Mapping[str, object] = {"type": "rainbow", "config": {}}
    add_virtual(ledfx, OTHER, "Other", [["other", 0, 3, False]], effect=rainbow)


async def clear_an_effect(ledfx: MagicMock) -> None:
    ledfx.virtuals.clear_effect(OTHER)


async def delete_a_virtual(ledfx: MagicMock) -> None:
    ledfx.virtuals.remove(OTHER)


async def delete_a_device(ledfx: MagicMock) -> None:
    ledfx.virtuals.remove_device(DeviceId("other"))


@pytest.mark.parametrize("act", [clear_an_effect, delete_a_virtual, delete_a_device])
async def test_what_shows_nothing_new_leaves_the_other_lights_let_go(
    ledfx: MagicMock, act: Callable[[MagicMock], Awaitable[None]]
) -> None:
    add_a_second_light(ledfx)
    await settle()
    controller = await the_music_stops(ledfx)

    await act(ledfx)
    await settle()

    assert controller.shown.lights_let_go
    assert not is_sent_to(ledfx)

    await sound(controller)
    assert is_sent_to(ledfx)
    controller.stop_monitoring()


@pytest.mark.parametrize("delete", [delete_a_virtual, delete_a_device])
async def test_deleting_a_light_that_another_one_shows_takes_nothing_back(
    ledfx: MagicMock, delete: Callable[[MagicMock], Awaitable[None]]
) -> None:
    """The effect on the light that stays forgets the deleted one by itself: nobody
    asked for light, so the playlist still waits for the sound."""
    add_a_second_light(ledfx)
    ledfx.config.scenes["party"] = Scene.model_validate(
        {
            "name": "party",
            "virtuals": {"strip": {"type": "blender", "config": {"mask": OTHER}}},
        }
    )
    await start_playlist(ledfx)
    blender = ledfx.virtuals.get_or_raise(STRIP).active_effect
    assert blender.config.mask == OTHER
    controller = await the_music_stops(ledfx)
    assert controller.shown.lights_let_go

    await delete(ledfx)
    await settle()

    assert blender.config.mask == ""
    assert controller.shown.lights_let_go
    assert not is_sent_to(ledfx)
    await sound(controller)
    assert is_sent_to(ledfx)
    assert (await ledfx.playlists.get_state())["paused"] is False
    controller.stop_monitoring()


async def delete_a_device_with_a_part_of_the_strip(ledfx: MagicMock) -> None:
    strip = ledfx.virtuals.get_or_raise(STRIP)
    strip.update_segments([["lamp", 0, 3, False], ["other", 0, 3, False]])
    await delete_a_device(ledfx)
    assert strip.pixel_count == 4


@pytest.mark.parametrize("scene_id", ["quiet", None])
@pytest.mark.parametrize(
    "delete",
    [delete_a_virtual, delete_a_device, delete_a_device_with_a_part_of_the_strip],
)
async def test_deleting_a_light_does_not_end_the_silence_scene(
    ledfx: MagicMock,
    delete: Callable[[MagicMock], Awaitable[None]],
    scene_id: str | None,
) -> None:
    """Without a scene the lights are dark."""
    ledfx.config.silence_scene = SilenceSceneConfig.model_validate(
        {"enabled": True, "timeout_seconds": 60, "scene_id": scene_id}
    )
    add_a_second_light(ledfx)
    await start_playlist(ledfx)
    controller = await the_music_stops(ledfx)
    if controller._operation is not None:
        await controller._operation
    assert controller.state == "silence_active"

    await delete(ledfx)
    await settle()

    assert controller.state == "silence_active"
    assert (await ledfx.playlists.get_state())["paused"] is True
    await sound(controller)
    if controller._operation is not None:
        await controller._operation
    assert controller.state == "normal"
    assert not controller.shown.recovery_pending
    assert ledfx.virtuals.get_or_raise(STRIP).active
    assert ledfx.playlists._active_index == 0
    assert (await ledfx.playlists.get_state())["paused"] is False
    controller.stop_monitoring()


async def delete_the_light_of_the_draft(ledfx: MagicMock, draft: BuiltEffect) -> None:
    ledfx.virtuals.remove(OTHER)


async def end_the_draft(ledfx: MagicMock, draft: BuiltEffect) -> None:
    """As when its time is over."""
    ledfx.virtuals.end_draft(OTHER, draft)


@pytest.mark.parametrize("end", [delete_the_light_of_the_draft, end_the_draft])
async def test_a_draft_that_goes_takes_nothing_back(
    ledfx: MagicMock, end: Callable[[MagicMock, BuiltEffect], Awaitable[None]]
) -> None:
    """The light that it had taken the pixels from gets them back, but nobody
    switched that light on."""
    add_virtual(ledfx, OTHER, "Other", [["lamp", 0, 3, False]])
    nothing_drawn = read_description({"version": 1, "nodes": [], "output": None})
    draft = BuiltEffect(ledfx, {}, version_of(nothing_drawn, ledfx.palette))
    await start_playlist(ledfx)
    ledfx.virtuals.show_draft(OTHER, draft, MagicMock())
    strip = ledfx.virtuals.get_or_raise(STRIP)
    assert not strip.active
    controller = await the_music_stops(ledfx)
    assert controller.shown.lights_let_go

    await end(ledfx, draft)
    await settle()

    assert strip.active
    assert controller.shown.lights_let_go
    assert not is_sent_to(ledfx)
    await sound(controller)
    assert is_sent_to(ledfx)
    assert (await ledfx.playlists.get_state())["paused"] is False
    controller.stop_monitoring()


async def test_a_light_that_is_deleted_during_the_timeout_does_not_end_it(
    ledfx: MagicMock,
) -> None:
    add_a_second_light(ledfx)
    controller = SilenceSceneController(ledfx)
    controller.start_monitoring()
    controller.report_volume(0.0)
    await settle()
    assert controller.state == "silence_pending"

    ledfx.virtuals.remove(OTHER)
    await settle()

    assert controller.state == "silence_pending"
    controller.stop_monitoring()


@pytest.mark.parametrize("by", ["its time", "its cycle"])
@pytest.mark.parametrize("let_go", [True, False])
async def test_a_temporary_effect_that_ends_does_not_end_the_silence(
    ledfx: MagicMock, let_go: bool, by: str
) -> None:
    if not let_go:  # a scene that leaves the light alone
        ledfx.settings.update({"silence_scene": {"scene_id": "quiet"}})
        ledfx.config.scenes["quiet"] = Scene.model_validate({"name": "Quiet"})
    ledfx.virtuals.set_effect(STRIP, "single_color", cfg({}), fallback=60)
    await settle()
    controller = await the_music_stops(ledfx)
    if controller._operation is not None:
        await controller._operation
    assert controller.state == "silence_active"

    effects = ledfx.virtuals._temporary_effects
    temporary = effects.running_on(ledfx.virtuals.get_or_raise(STRIP))
    assert temporary is not None
    if by == "its time":
        effects._time_is_up(temporary)
    else:
        effect = temporary.effect
        effects._on_effect_cycle_complete(
            EffectCycleCompleteEvent(STRIP, effect.id, effect.instance_number)
        )
    await settle()

    assert running_effect(ledfx) == "rainbow"
    assert controller.state == "silence_active"
    assert is_sent_to(ledfx) is not let_go
    controller.stop_monitoring()


async def test_after_what_a_person_does_the_playlist_stays_paused(
    ledfx: MagicMock,
) -> None:
    await start_playlist(ledfx)
    controller = await the_music_stops(ledfx)

    await set_effect(ledfx)
    await settle()
    await sound(controller)

    assert is_sent_to(ledfx)
    assert (await ledfx.playlists.get_state())["paused"] is True
    controller.stop_monitoring()


async def test_a_failure_while_letting_go_takes_the_lights_back(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    await start_playlist(ledfx)
    monkeypatch.setattr(
        ledfx.playlists, "pause", AsyncMock(side_effect=RuntimeError("no"))
    )

    controller = await the_music_stops(ledfx)
    await settle()

    assert is_sent_to(ledfx)
    assert controller.shown.state == "normal"
    controller.stop_monitoring()


async def test_a_light_that_a_person_switches_on_takes_the_lights_back(
    ledfx: MagicMock,
) -> None:
    ledfx.virtuals.set_active(STRIP, False)
    await settle()
    controller = await the_music_stops(ledfx)

    ledfx.virtuals.set_active(STRIP, True)
    await settle()

    assert is_sent_to(ledfx)
    controller.stop_monitoring()


async def test_a_light_that_a_person_switches_off_takes_nothing_back(
    ledfx: MagicMock,
) -> None:
    controller = await the_music_stops(ledfx)

    ledfx.virtuals.set_active(STRIP, False)
    await settle()

    assert ledfx.devices.lights_let_go
    assert controller.shown.lights_let_go
    controller.stop_monitoring()


async def test_a_skip_takes_the_lights_back_and_the_playlist_goes_on(
    ledfx: MagicMock,
) -> None:
    await start_playlist(ledfx)
    controller = await the_music_stops(ledfx)

    await ledfx.playlists.next()
    await settle()

    assert is_sent_to(ledfx)
    playing = await ledfx.playlists.get_state()
    assert playing["scene_id"] == "quiet"
    assert playing["paused"] is False
    controller.stop_monitoring()


async def test_sound_while_the_playlist_is_being_paused_takes_the_lights_back(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    await start_playlist(ledfx)
    pause = ledfx.playlists.pause

    async def slow_pause() -> bool:
        ledfx.silence_scene.report_volume(1.0)
        await settle()
        return await pause()

    monkeypatch.setattr(ledfx.playlists, "pause", slow_pause)
    controller = await the_music_stops(ledfx)
    await settle()

    assert is_sent_to(ledfx)
    assert controller.shown.state == "normal"
    assert (await ledfx.playlists.get_state())["paused"] is False
    controller.stop_monitoring()


async def test_choosing_a_scene_instead_shows_the_silence_scene(
    ledfx: MagicMock,
) -> None:
    controller = await the_music_stops(ledfx)

    ledfx.settings.update({"silence_scene": {"scene_id": "quiet"}})
    await settle()
    assert is_sent_to(ledfx)
    assert running_effect(ledfx) == "rainbow"
    assert controller.state == "silence_pending"

    controller._cancel_timer()
    controller._timeout_elapsed()
    assert controller._operation is not None
    await controller._operation
    assert running_effect(ledfx) == "gradient"
    assert is_sent_to(ledfx)
    controller.stop_monitoring()


async def test_choosing_to_let_go_instead_ends_the_silence_scene(
    ledfx: MagicMock,
) -> None:
    ledfx.settings.update({"silence_scene": {"scene_id": "quiet"}})
    controller = await the_music_stops(ledfx)
    assert controller._operation is not None or controller.state == "silence_active"
    if controller._operation is not None:
        await controller._operation
    assert running_effect(ledfx) == "gradient"

    ledfx.settings.update({"silence_scene": {"scene_id": None, "let_go": True}})
    await settle()
    while controller._operation is not None:
        await asyncio.sleep(0.01)
    assert running_effect(ledfx) == "rainbow"
    controller._cancel_timer()
    controller._timeout_elapsed()
    await settle()

    assert not is_sent_to(ledfx)
    controller.stop_monitoring()


async def test_switching_the_silence_scene_off_takes_the_lights_back(
    ledfx: MagicMock,
) -> None:
    controller = await the_music_stops(ledfx)

    ledfx.settings.update({"silence_scene": {"enabled": False}})
    await settle()

    assert is_sent_to(ledfx)
    assert controller.state == "normal"
    controller.stop_monitoring()
