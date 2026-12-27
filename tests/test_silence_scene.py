"""Silence-scene control and recovery tests without audio hardware."""

import asyncio
import errno
import json
import threading
from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from operator import methodcaller
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import pytest
import pytest_asyncio

from ledfx.configuration.fields import SceneId, VirtualId
from ledfx.configuration.models import (
    EffectPart,
    GlobalEffectUpdate,
    LedFxConfig,
    Scene,
    SilenceSceneConfig,
)
from ledfx.configuration.plugin import PluginConfig
from ledfx.core import LedFxCore
from ledfx.events import (
    AudioSourceErrorEvent,
    BaseConfigUpdateEvent,
    EffectSetEvent,
    Event,
    Events,
    PlaylistAdvancedEvent,
    ResourceChangedEvent,
    SceneActivatedEvent,
    SilenceSceneEnteredEvent,
    SilenceSceneExitedEvent,
)
from ledfx.fsutil import write_atomically
from ledfx.playlists import PlaylistManager
from ledfx.scenes import SceneManager
from ledfx.silence_scene import (
    _JOURNAL_THREAD,
    ShownSilence,
    SilenceRecoverySnapshot,
    SilenceSceneController,
    SilenceSceneState,
    StartupRecoveryOutcome,
)
from ledfx.silence_scene import (
    _invalidate as invalidate,
)
from ledfx.silence_scene import (
    _read_off_because as read_off_because,
)
from ledfx.temporary_effects import PreviousEffect
from ledfx.virtuals import OffBecause
from tests.test_scenes_api_integration import V1_DELETE_ROUTES, delete_scene_through_v1
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.palette import gradient_id, saved_gradients
from tests.test_utilities.virtuals_core import (
    cfg,
    deliver_events,
    lights_shown,
    running_core,
)

MATRIX = VirtualId("matrix")
MIRROR = VirtualId("mirror")
BIRD = VirtualId("dj bird")


class _Events:
    def __init__(self) -> None:
        self.fired = []

    def add_listener(self, *_args, **_kwargs):
        return lambda: None

    def fire_event(self, event: Event) -> None:
        self.fired.append(event)

    @contextmanager
    def automated(self):
        yield


class _AudioService:
    """Stands in for the core's audio service: keeps its subscribers, and
    has measured no volume yet."""

    def __init__(self) -> None:
        self.subscribers: list[Callable[[], None]] = []

    def subscribe(self, callback: Callable[[], None]) -> None:
        self.subscribers.append(callback)

    def unsubscribe(self, callback: Callable[[], None]) -> None:
        self.subscribers.remove(callback)

    def measured_volume(self) -> float | None:
        return None


class _Playlists:
    def __init__(self):
        self.restore_results = []
        self.restore_calls = 0

    def ids(self) -> list[str]:
        return ["p1"]

    def recovery_checkpoint(self):
        return {"active": False}

    async def pause(self):
        return False

    async def restore_checkpoint(self, _checkpoint):
        self.restore_calls += 1
        if self.restore_results:
            return self.restore_results.pop(0)
        return True


class _SceneManager:
    def __init__(self, journal_path: Path) -> None:
        self.journal_path = journal_path
        self.activation_saw_durable_snapshot = False

    def get(self, scene_id: str) -> object | None:
        return object() if scene_id == "quiet" else None

    def activate(self, _scene_id, **_kwargs):
        self.activation_saw_durable_snapshot = self.journal_path.exists()
        return True


class _VirtualManager:
    def __init__(self, virtuals: Iterable[SimpleNamespace] = ()):
        self._virtuals = {virtual.id: virtual for virtual in virtuals}

    def values(self) -> list[object]:
        return list(self._virtuals.values())

    def get(self, virtual_id: str) -> object | None:
        return self._virtuals.get(virtual_id)

    def ids(self) -> list[str]:
        return list(self._virtuals)

    def lasting_effect(self, virtual_id: str) -> PreviousEffect | None:
        effect = self._virtuals[virtual_id].active_effect
        return PreviousEffect(effect.type, effect.stored_config, runs_unstored=False)

    def will_run(self, virtual_id: str) -> bool:
        return self._virtuals[virtual_id].active

    def clear_effect(self, virtual_id: str, *, store: bool = True) -> None:
        self._virtuals[virtual_id].active_effect = None

    def check_and_deactivate_devices(self) -> None:
        pass

    def turning_devices_off_afterwards(self) -> AbstractContextManager[None]:
        return nullcontext()

    def lasting_off_because(self, _virtual_id: str) -> None:
        return None

    def store_which_run(self) -> None:
        pass

    def set_runtime_active(
        self, virtual_id: str, active: bool, *, off_because: OffBecause | None = None
    ) -> None:
        self._virtuals[virtual_id].active = active

    def bring_back_effect(
        self, virtual_id: str, previous: PreviousEffect, *, run: bool
    ) -> None:
        self._virtuals[virtual_id].active_effect = SimpleNamespace(
            type=previous.type, config=previous.config
        )


class _DeviceManager:
    """Its lights stay black by themselves (see test_dark_stays_dark.py)."""

    def keep_dark(self) -> None:
        pass

    def end_dark(self) -> None:
        pass


@pytest_asyncio.fixture
async def controller_core(tmp_path: Path) -> tuple[SimpleNamespace, Path]:
    config = LedFxConfig.model_validate(
        {
            "silence_scene": {
                "enabled": True,
                "scene_id": "quiet",
                "timeout_seconds": 60,
            }
        }
    )
    journal_path = tmp_path / "silence_scene_recovery.json"
    core = SimpleNamespace(
        config_dir=str(tmp_path),
        config=config,
        audio_service=_AudioService(),
        loop=asyncio.get_running_loop(),
        events=_Events(),
        playlists=_Playlists(),
        virtuals=_VirtualManager(),
        devices=_DeviceManager(),
    )
    core.scenes = _SceneManager(journal_path)
    return core, journal_path


async def _elapse_timeout(controller: SilenceSceneController) -> None:
    controller._cancel_timer()
    controller._timeout_elapsed()
    if controller._operation is not None:
        await controller._operation


@pytest_asyncio.fixture
async def core_with_real_scenes(tmp_path: Path) -> MagicMock:
    """A core whose silence scene "quiet" (no virtuals) is held by the real
    SceneManager, with real events delivered on the running loop."""
    ledfx = fake_ledfx(
        {
            "silence_scene": {
                "enabled": True,
                "scene_id": "quiet",
                "timeout_seconds": 60,
            },
            "scenes": {"quiet": {"name": "Quiet"}},
        }
    )
    ledfx.config_dir = str(tmp_path)
    ledfx.loop = asyncio.get_running_loop()
    ledfx.events = Events(ledfx)
    ledfx.audio_service = _AudioService()
    ledfx.playlists = PlaylistManager(ledfx)
    ledfx.virtuals = _VirtualManager()
    ledfx.scenes = SceneManager(ledfx)
    return ledfx


@pytest.mark.asyncio
@pytest.mark.parametrize("route", V1_DELETE_ROUTES)
async def test_deleting_the_active_silence_scene_through_v1_restores(
    core_with_real_scenes: MagicMock, tmp_path: Path, route: str
) -> None:
    ledfx = core_with_real_scenes
    exits: list[Event] = []
    ledfx.events.add_listener(exits.append, Event.SILENCE_SCENE_EXITED)
    controller = SilenceSceneController(ledfx)
    controller.start_monitoring()
    controller.report_volume(ledfx.config.audio.min_volume)
    await asyncio.sleep(0)
    await _elapse_timeout(controller)
    assert controller.state == "silence_active"

    reply = await delete_scene_through_v1(ledfx, route, "quiet")
    assert reply.status == "success"
    await asyncio.sleep(0)  # the BaseConfigUpdateEvent reaches the controller
    if controller._operation is not None:
        await controller._operation
    await asyncio.sleep(0)  # and the SilenceSceneExitedEvent reaches us

    assert len(exits) == 1
    assert not (tmp_path / "silence_scene_recovery.json").exists()
    controller.stop_monitoring()


@pytest.fixture
def core_with_real_virtuals(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[MagicMock]:
    """running_core()'s virtuals, with a silence scene "quiet" that puts
    single_color on "matrix"."""
    for ledfx in running_core(monkeypatch):
        ledfx.config_dir = str(tmp_path)
        ledfx.audio_service = _AudioService()
        ledfx.config.silence_scene = SilenceSceneConfig(
            enabled=True, scene_id=SceneId("quiet"), timeout_seconds=60
        )
        ledfx.config.scenes["quiet"] = Scene.model_validate(
            {
                "name": "Quiet",
                "virtuals": {"matrix": {"type": "single_color", "config": {}}},
            }
        )
        ledfx.config.scenes["party"] = Scene(name="Party")
        yield ledfx


@pytest.mark.asyncio
@pytest.mark.parametrize("only_scene", ["party", "quiet"])
async def test_deleting_the_paused_playlists_only_scene_keeps_the_recovery(
    core_with_real_virtuals: MagicMock, tmp_path: Path, only_scene: str
) -> None:
    """The delete takes the playlist that silence paused along. The effects
    from before the silence still come back, without the playlist: when the
    sound does, or at once when it was the silence scene."""
    ledfx = core_with_real_virtuals
    matrix = ledfx.virtuals.get_or_raise(MATRIX)
    deliver_events(ledfx)
    ledfx.playlists = PlaylistManager(ledfx)
    ledfx.scenes = SceneManager(ledfx)
    playlist = await ledfx.playlists.create_or_replace(
        {
            "name": "Evening",
            "items": [{"scene_id": only_scene}],
            # Long enough that the scene doesn't begin again before the silence.
            "default_duration_ms": 60_000,
        }
    )
    assert await ledfx.playlists.start(playlist["id"])
    await asyncio.sleep(0)  # it plays its scene
    ledfx.virtuals.set_effect(matrix.id, "rainbow", cfg({}))
    await asyncio.sleep(0)  # the events of all this are delivered
    controller = SilenceSceneController(ledfx)
    controller.start_monitoring()
    controller.report_volume(ledfx.config.audio.min_volume)
    await asyncio.sleep(0)
    await _elapse_timeout(controller)
    assert controller.state == "silence_active"
    assert matrix.active_effect.type == "single_color"

    await ledfx.scenes.destroy(only_scene)
    await asyncio.sleep(0)  # the controller hears of it
    controller.report_volume(ledfx.config.audio.min_volume + 0.01)
    await asyncio.sleep(0)
    if controller._operation is not None:
        await controller._operation

    assert matrix.active_effect.type == "rainbow"
    assert controller.state == "normal"
    assert controller.status()["recovery_pending"] is False
    assert not (tmp_path / "silence_scene_recovery.json").exists()
    assert (await ledfx.playlists.get_state())["active_playlist"] is None
    controller.stop_monitoring()


@pytest.mark.asyncio
async def test_the_parts_of_a_blender_come_back_after_the_silence(
    core_with_real_virtuals: MagicMock,
) -> None:
    ledfx = core_with_real_virtuals
    ledfx.playlists = PlaylistManager(ledfx)
    ledfx.scenes = SceneManager(ledfx)
    parts = {
        "mask": EffectPart(type="texter2d", config={"text": "Hi"}),
        "foreground": EffectPart(type="radial", config={"source_virtual": "mirror"}),
        "background": EffectPart(type="rainbow"),
    }
    ledfx.virtuals.set_effect(MATRIX, "blender", cfg({}), parts=parts)
    controller = SilenceSceneController(ledfx)
    journal = json.loads(json.dumps(controller._capture(None)))
    ledfx.virtuals.clear_effect(MATRIX)
    ledfx.virtuals.remove(VirtualId("mirror"))  # deleted meanwhile
    journal["virtuals"][MATRIX]["effect_parts"]["background"]["type"] = "gone"

    assert controller._valid_snapshot(journal)
    assert await controller._restore_snapshot(journal)

    back = ledfx.virtuals.get_or_raise(MATRIX).active_effect.parts
    assert {name: part.type for name, part in back.items()} == {
        "mask": "texter2d",
        "foreground": "radial",
    }
    assert back["mask"].config.as_dict()["text"] == "Hi"
    assert back["foreground"].config.as_dict()["source_virtual"] == ""


async def _plays_party_then_dance(ledfx: MagicMock) -> None:
    """A playlist that plays "party" (rainbow on "matrix"), then "dance"
    (gradient), a minute each."""
    for scene_id, effect_type in (("party", "rainbow"), ("dance", "gradient")):
        ledfx.config.scenes[scene_id] = Scene.model_validate(
            {
                "name": scene_id,
                "virtuals": {"matrix": {"type": effect_type, "config": {}}},
            }
        )
    deliver_events(ledfx)
    ledfx.scenes = SceneManager(ledfx)
    ledfx.playlists = PlaylistManager(ledfx)
    items = [{"scene_id": "party"}, {"scene_id": "dance"}]
    playlist = await ledfx.playlists.create_or_replace(
        {"name": "Evening", "items": items, "default_duration_ms": 60_000}
    )
    assert await ledfx.playlists.start(playlist["id"])
    await _settle()


async def _finish_operation(controller: SilenceSceneController) -> None:
    if controller._operation is not None:
        await controller._operation


async def _settle() -> None:
    """What was started runs, and its events are delivered."""
    for _ in range(5):
        await asyncio.sleep(0)


@pytest.mark.asyncio
@pytest.mark.parametrize("paused_before", [False, True])
@pytest.mark.parametrize("skip", ["next", "prev"])
async def test_a_skip_in_silence_stays_when_the_sound_returns(
    core_with_real_virtuals: MagicMock, tmp_path: Path, paused_before: bool, skip: str
) -> None:
    """The silence scene gives way to the skip. The playlist goes on from there,
    unless the user had paused it before the silence."""
    ledfx = core_with_real_virtuals
    await _plays_party_then_dance(ledfx)
    if paused_before:
        await ledfx.playlists.pause()
        await _settle()
    controller = SilenceSceneController(ledfx)
    controller.start_monitoring()
    controller.report_volume(ledfx.config.audio.min_volume)
    await _settle()
    await _elapse_timeout(controller)
    assert controller.state == "silence_active"

    await getattr(ledfx.playlists, skip)()
    await _settle()
    assert controller.state == "normal"
    await _finish_operation(controller)
    assert not (tmp_path / "silence_scene_recovery.json").exists()
    controller.report_volume(ledfx.config.audio.min_volume + 0.01)
    await _settle()

    matrix = ledfx.virtuals.get_or_raise(MATRIX)
    assert matrix.active_effect.type == "gradient"
    playing = await ledfx.playlists.get_state()
    assert playing["scene_id"] == "dance"
    assert playing["paused"] is paused_before
    controller.stop_monitoring()
    await ledfx.playlists.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("dance_entry", [{}, {"dj bird": {"action": "ignore"}}])
async def test_a_light_the_new_item_leaves_alone_comes_back_after_a_skip(
    core_with_real_virtuals: MagicMock, dance_entry: dict[str, dict[str, str]]
) -> None:
    ledfx = core_with_real_virtuals
    await _plays_party_then_dance(ledfx)
    dance = ledfx.config.scenes["dance"].model_dump()
    dance["virtuals"] |= dance_entry
    ledfx.config.scenes["dance"] = Scene.model_validate(dance)
    quiet = ledfx.config.scenes["quiet"].model_dump()
    quiet["virtuals"]["dj bird"] = {"type": "single_color", "config": {}}
    ledfx.config.scenes["quiet"] = Scene.model_validate(quiet)
    matrix = ledfx.virtuals.get_or_raise(MATRIX)
    strip = ledfx.virtuals.get_or_raise(BIRD)
    ledfx.virtuals.set_effect(strip.id, "rainbow", cfg({}))
    await _settle()
    controller = SilenceSceneController(ledfx)
    controller.start_monitoring()
    controller.report_volume(ledfx.config.audio.min_volume)
    await _settle()
    await _elapse_timeout(controller)
    assert strip.active_effect.type == "single_color"

    await ledfx.playlists.next()
    await _settle()

    assert matrix.active_effect.type == "gradient"
    assert strip.active_effect.type == "rainbow"
    controller.stop_monitoring()
    await ledfx.playlists.stop()


@pytest.mark.asyncio
async def test_a_skip_to_a_scene_that_is_gone_brings_back_the_lights(
    core_with_real_virtuals: MagicMock,
) -> None:
    ledfx = core_with_real_virtuals
    await _plays_party_then_dance(ledfx)
    matrix = ledfx.virtuals.get_or_raise(MATRIX)
    controller = SilenceSceneController(ledfx)
    controller.start_monitoring()
    controller.report_volume(ledfx.config.audio.min_volume)
    await _settle()
    await _elapse_timeout(controller)
    assert matrix.active_effect.type == "single_color"
    del ledfx.config.scenes["dance"]

    await ledfx.playlists.next()
    await _settle()

    assert controller.state == "normal"
    assert matrix.active_effect.type == "rainbow"
    controller.stop_monitoring()
    await ledfx.playlists.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("before", "in_dance"), [("dj bird", "mirror"), ("mirror", "dj bird")]
)
async def test_the_new_item_keeps_the_pixels_it_shares_after_a_skip(
    core_with_real_virtuals: MagicMock, before: str, in_dance: str
) -> None:
    """ "dj bird" and "mirror" share pixels, so only one of them can be on. As
    without the silence, that is the one in the item skipped to."""
    ledfx = core_with_real_virtuals
    await _plays_party_then_dance(ledfx)
    for scene_id, virtual_id, effect_type in (
        ("quiet", before, "single_color"),
        ("dance", in_dance, "gradient"),
    ):
        ledfx.config.scenes[scene_id] = Scene.model_validate(
            {
                "name": scene_id,
                "virtuals": {virtual_id: {"type": effect_type, "config": {}}},
            }
        )
    ledfx.virtuals.set_effect(VirtualId(before), "rainbow", cfg({}))
    await _settle()
    controller = SilenceSceneController(ledfx)
    controller.start_monitoring()
    controller.report_volume(ledfx.config.audio.min_volume)
    await _settle()
    await _elapse_timeout(controller)

    await ledfx.playlists.next()
    await _settle()

    shown = ledfx.virtuals.get_or_raise(VirtualId(in_dance))
    assert (shown.active_effect.type, shown.active) == ("gradient", True)
    waiting = ledfx.virtuals.get_or_raise(VirtualId(before))
    assert (waiting.active_effect.type, waiting.active) == ("rainbow", False)
    controller.stop_monitoring()
    await ledfx.playlists.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("running", "waiting"), [("dj bird", "mirror"), ("mirror", "dj bird")]
)
async def test_of_two_that_share_pixels_the_same_one_runs_after_the_silence(
    core_with_real_virtuals: MagicMock, running: str, waiting: str
) -> None:
    ledfx = core_with_real_virtuals
    deliver_events(ledfx)
    ledfx.playlists = PlaylistManager(ledfx)
    ledfx.scenes = SceneManager(ledfx)
    ledfx.virtuals.set_effect(VirtualId(waiting), "gradient", cfg({}))
    ledfx.virtuals.set_effect(VirtualId(running), "rainbow", cfg({}))
    await _settle()
    controller = SilenceSceneController(ledfx)
    controller.start_monitoring()
    controller.report_volume(ledfx.config.audio.min_volume)
    await _settle()
    await _elapse_timeout(controller)
    controller.report_volume(ledfx.config.audio.min_volume + 0.01)
    await _settle()

    assert controller.state == "normal"
    ran = ledfx.virtuals.get_or_raise(VirtualId(running))
    assert (ran.active_effect.type, ran.active) == ("rainbow", True)
    waited = ledfx.virtuals.get_or_raise(VirtualId(waiting))
    assert (waited.active_effect.type, waited.active) == ("gradient", False)
    assert waited.off_because == OffBecause(waiting, running, "same_leds")
    controller.stop_monitoring()


@pytest.mark.asyncio
async def test_a_skip_before_the_silence_scene_does_not_hold_it_off(
    core_with_real_virtuals: MagicMock,
) -> None:
    ledfx = core_with_real_virtuals
    await _plays_party_then_dance(ledfx)
    controller = SilenceSceneController(ledfx)
    controller.start_monitoring()
    controller.report_volume(ledfx.config.audio.min_volume)
    await _settle()

    await ledfx.playlists.next()
    await _settle()
    assert controller.state == "silence_pending"

    controller.stop_monitoring()
    await ledfx.playlists.stop()


@pytest.mark.asyncio
async def test_a_playlists_own_step_is_not_the_users(
    core_with_real_virtuals: MagicMock,
) -> None:
    """The step it takes just as the silence scene starts doesn't stop that."""
    ledfx = core_with_real_virtuals
    await _plays_party_then_dance(ledfx)
    steps: list[tuple[str | None, bool]] = []

    def note_step(event: PlaylistAdvancedEvent) -> None:
        steps.append((event.scene_id, event._automated))

    ledfx.events.add_listener(note_step, Event.PLAYLIST_ADVANCED)
    playlist = await ledfx.playlists.create_or_replace(
        {
            "name": "Short",
            "items": [{"scene_id": "party"}],
            "default_duration_ms": 500,
        }
    )
    assert await ledfx.playlists.start(playlist["id"])
    await _settle()
    await ledfx.playlists.next()
    await _settle()
    await asyncio.sleep(0.6)
    await ledfx.playlists.stop()

    assert steps == [("party", True), ("party", False), ("party", True)]


class _BusyDisk:
    """Holds up the writes and the deletes of the recovery file until they are
    let through."""

    def __init__(self) -> None:
        self.write_began = threading.Event()
        self.write_goes_on = threading.Event()
        self.delete_goes_on = threading.Event()

    def write(self, path: str, text: str) -> None:
        self.write_began.set()
        assert self.write_goes_on.wait(10)
        write_atomically(path, text)

    def invalidate(self, path: str) -> None:
        assert self.delete_goes_on.wait(10)
        invalidate(path)

    def go_on(self) -> None:
        self.write_goes_on.set()
        self.delete_goes_on.set()


@pytest.fixture
def busy_disk(monkeypatch: pytest.MonkeyPatch) -> Iterator[_BusyDisk]:
    disk = _BusyDisk()
    monkeypatch.setattr("ledfx.silence_scene.write_atomically", disk.write)
    monkeypatch.setattr("ledfx.silence_scene._invalidate", disk.invalidate)
    yield disk
    disk.go_on()


async def _silence_is_due(ledfx: MagicMock) -> SilenceSceneController:
    """The sound has been gone for the timeout, and the disk is to write the
    recovery file."""
    controller = SilenceSceneController(ledfx)
    controller.start_monitoring()
    controller.report_volume(ledfx.config.audio.min_volume)
    await _settle()
    controller._cancel_timer()
    controller._timeout_elapsed()
    await _settle()
    return controller


@pytest.mark.asyncio
async def test_sound_during_the_write_calls_the_silence_scene_off(
    core_with_real_virtuals: MagicMock, tmp_path: Path, busy_disk: _BusyDisk
) -> None:
    """The scene doesn't even flash up, and an effect that the user had set on the
    playlist's light stays."""
    ledfx = core_with_real_virtuals
    await _plays_party_then_dance(ledfx)
    matrix = ledfx.virtuals.get_or_raise(MATRIX)
    ledfx.virtuals.set_effect(matrix.id, "gradient", cfg({}))
    await _settle()
    effect = matrix.active_effect
    controller = await _silence_is_due(ledfx)
    seen: list[Event] = []
    ledfx.events.add_listener(seen.append, Event.SILENCE_SCENE_ENTERED)
    controller.report_volume(ledfx.config.audio.min_volume + 0.01)
    await _settle()

    busy_disk.go_on()
    await _finish_operation(controller)
    await _settle()
    assert controller.state == "normal"
    assert seen == []
    assert matrix.active_effect is effect
    assert (await ledfx.playlists.get_state())["paused"] is False
    assert not (tmp_path / "silence_scene_recovery.json").exists()

    controller.report_volume(ledfx.config.audio.min_volume)
    await _settle()
    await _elapse_timeout(controller)
    assert matrix.active_effect.type == "single_color"
    controller.stop_monitoring()
    await ledfx.playlists.stop()


@pytest.mark.asyncio
async def test_a_new_silence_during_the_write_waits_for_its_own_timeout(
    core_with_real_virtuals: MagicMock, tmp_path: Path, busy_disk: _BusyDisk
) -> None:
    ledfx = core_with_real_virtuals
    await _plays_party_then_dance(ledfx)
    matrix = ledfx.virtuals.get_or_raise(MATRIX)
    controller = await _silence_is_due(ledfx)
    for volume in (0.01, 0.0):  # the sound returns, and goes again
        controller.report_volume(ledfx.config.audio.min_volume + volume)
        await _settle()

    busy_disk.go_on()
    await _finish_operation(controller)
    assert controller.state == "silence_pending"
    assert matrix.active_effect.type == "rainbow"
    assert not (tmp_path / "silence_scene_recovery.json").exists()

    await _elapse_timeout(controller)
    assert controller.state == "silence_active"
    controller.stop_monitoring()
    await ledfx.playlists.stop()


@pytest.mark.asyncio
async def test_a_full_disk_changes_nothing_at_a_silence(
    core_with_real_virtuals: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def disk_is_full(_path: str, _text: str) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr("ledfx.silence_scene.write_atomically", disk_is_full)
    ledfx = core_with_real_virtuals
    await _plays_party_then_dance(ledfx)
    matrix = ledfx.virtuals.get_or_raise(MATRIX)
    ledfx.virtuals.set_effect(matrix.id, "gradient", cfg({}))
    await _settle()
    effect = matrix.active_effect
    controller = await _silence_is_due(ledfx)
    await _finish_operation(controller)
    await _settle()

    assert controller.state == "normal"
    assert matrix.active_effect is effect
    assert (await ledfx.playlists.get_state())["paused"] is False
    controller.stop_monitoring()
    await ledfx.playlists.stop()


@pytest.mark.asyncio
async def test_a_skip_during_the_write_is_what_comes_back(
    core_with_real_virtuals: MagicMock, busy_disk: _BusyDisk
) -> None:
    ledfx = core_with_real_virtuals
    await _plays_party_then_dance(ledfx)
    matrix = ledfx.virtuals.get_or_raise(MATRIX)
    controller = await _silence_is_due(ledfx)
    await ledfx.playlists.next()
    await _settle()

    busy_disk.go_on()
    await _finish_operation(controller)
    assert matrix.active_effect.type == "single_color"
    controller.report_volume(ledfx.config.audio.min_volume + 0.01)
    await _settle()
    await _finish_operation(controller)
    assert matrix.active_effect.type == "gradient"
    assert (await ledfx.playlists.get_state())["scene_id"] == "dance"
    controller.stop_monitoring()
    await ledfx.playlists.stop()


@pytest.mark.asyncio
async def test_an_effect_set_during_the_write_leaves_the_playlist_playing(
    core_with_real_virtuals: MagicMock, tmp_path: Path, busy_disk: _BusyDisk
) -> None:
    ledfx = core_with_real_virtuals
    await _plays_party_then_dance(ledfx)
    matrix = ledfx.virtuals.get_or_raise(MATRIX)
    controller = await _silence_is_due(ledfx)
    ledfx.virtuals.set_effect(matrix.id, "gradient", cfg({}))
    await _settle()
    assert controller.state == "normal"

    busy_disk.go_on()
    await _finish_operation(controller)
    assert matrix.active_effect.type == "gradient"
    assert (await ledfx.playlists.get_state())["paused"] is False
    assert not (tmp_path / "silence_scene_recovery.json").exists()
    controller.stop_monitoring()
    await ledfx.playlists.stop()


@pytest.mark.asyncio
async def test_no_silence_scene_comes_once_ledfx_stops(
    core_with_real_virtuals: MagicMock, tmp_path: Path, busy_disk: _BusyDisk
) -> None:
    ledfx = core_with_real_virtuals
    await _plays_party_then_dance(ledfx)
    matrix = ledfx.virtuals.get_or_raise(MATRIX)
    controller = await _silence_is_due(ledfx)
    controller.stop_monitoring()

    busy_disk.go_on()
    await _finish_operation(controller)
    assert matrix.active_effect.type == "rainbow"
    assert not (tmp_path / "silence_scene_recovery.json").exists()
    await ledfx.playlists.stop()


@pytest.mark.asyncio
async def test_a_stop_that_cuts_the_write_short_leaves_no_recovery_file(
    core_with_real_virtuals: MagicMock, tmp_path: Path, busy_disk: _BusyDisk
) -> None:
    """The delete stays behind the write, though the disk would be free for it. A
    LedFx that restarts in place reads after both."""
    ledfx = core_with_real_virtuals
    await _plays_party_then_dance(ledfx)
    controller = await _silence_is_due(ledfx)
    assert await asyncio.to_thread(busy_disk.write_began.wait, 10)
    busy_disk.delete_goes_on.set()
    operation = controller._operation
    assert operation is not None
    controller.stop_monitoring()
    operation.cancel()
    with pytest.raises(asyncio.CancelledError):
        await operation

    restarted = SilenceSceneController(ledfx)
    recovery = asyncio.create_task(restarted.recover_startup())
    await asyncio.sleep(0.05)
    assert not recovery.done()
    busy_disk.write_goes_on.set()
    assert await recovery is StartupRecoveryOutcome.NO_RECOVERY
    assert not (tmp_path / "silence_scene_recovery.json").exists()
    await ledfx.playlists.stop()


@pytest.mark.asyncio
async def test_a_start_goes_on_when_the_disk_is_stuck(
    core_with_real_virtuals: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    busy_disk: _BusyDisk,
) -> None:
    monkeypatch.setattr("ledfx.silence_scene.READ_WITHIN_SECONDS", 0.05)
    ledfx = core_with_real_virtuals
    _JOURNAL_THREAD.submit(busy_disk.write_goes_on.wait, 10)
    controller = SilenceSceneController(ledfx)
    outcome = await controller.recover_startup()
    assert outcome is StartupRecoveryOutcome.RECOVERY_FAILED


@pytest.mark.asyncio
async def test_a_skip_during_the_write_survives_a_stop_in_the_silence(
    core_with_real_virtuals: MagicMock, tmp_path: Path, busy_disk: _BusyDisk
) -> None:
    ledfx = core_with_real_virtuals
    await _plays_party_then_dance(ledfx)
    controller = await _silence_is_due(ledfx)
    await ledfx.playlists.next()
    await _settle()
    busy_disk.go_on()
    await _finish_operation(controller)
    assert controller.state == "silence_active"

    await asyncio.wrap_future(_JOURNAL_THREAD.submit(int))  # the disk is done
    journal = json.loads((tmp_path / "silence_scene_recovery.json").read_text())
    assert journal["playlist"]["index"] == 1
    assert journal["virtuals"]["matrix"]["effect_type"] == "gradient"
    controller.stop_monitoring()
    await ledfx.playlists.stop()


@pytest.mark.asyncio
async def test_a_scene_chosen_during_the_write_is_the_one_that_comes(
    core_with_real_virtuals: MagicMock, busy_disk: _BusyDisk
) -> None:
    """Also when the disk is so slow that the new timeout passes meanwhile."""
    ledfx = core_with_real_virtuals
    await _plays_party_then_dance(ledfx)
    matrix = ledfx.virtuals.get_or_raise(MATRIX)
    controller = await _silence_is_due(ledfx)
    ledfx.config.silence_scene = SilenceSceneConfig(
        enabled=True, scene_id=SceneId("dance"), timeout_seconds=60
    )
    controller._on_config_update(BaseConfigUpdateEvent({"silence_scene": {}}))
    controller._cancel_timer()
    controller._timeout_elapsed()

    busy_disk.go_on()
    await _finish_operation(controller)
    assert controller.state == "silence_active"
    assert matrix.active_effect.type == "gradient"
    controller.stop_monitoring()
    await ledfx.playlists.stop()


@pytest.mark.asyncio
async def test_a_scene_chosen_in_the_silence_waits_for_its_timeout(
    core_with_real_virtuals: MagicMock,
) -> None:
    ledfx = core_with_real_virtuals
    await _plays_party_then_dance(ledfx)
    controller = await _silence_is_due(ledfx)
    await _finish_operation(controller)
    assert controller.state == "silence_active"
    ledfx.config.silence_scene = SilenceSceneConfig(
        enabled=True, scene_id=SceneId("dance"), timeout_seconds=60
    )
    controller._on_config_update(BaseConfigUpdateEvent({"silence_scene": {}}))
    await _finish_operation(controller)
    assert controller.state == "silence_pending"
    controller.stop_monitoring()
    await ledfx.playlists.stop()


@pytest.mark.asyncio
async def test_a_silence_called_off_during_the_delete_stays_off(
    core_with_real_virtuals: MagicMock, busy_disk: _BusyDisk
) -> None:
    """It goes silent again while the disk still deletes the file of the silence
    before, and the user sets an effect."""
    ledfx = core_with_real_virtuals
    await _plays_party_then_dance(ledfx)
    busy_disk.write_goes_on.set()
    controller = await _silence_is_due(ledfx)
    await _finish_operation(controller)
    for volume in (0.01, 0.0):  # the sound returns, and goes again
        controller.report_volume(ledfx.config.audio.min_volume + volume)
        await _settle()
    assert controller.state == "silence_pending"
    ledfx.virtuals.set_effect(MATRIX, "gradient", cfg({}))
    await _settle()

    busy_disk.go_on()
    await _finish_operation(controller)
    assert controller.state == "normal"
    controller.stop_monitoring()
    await ledfx.playlists.stop()


def test_a_recovery_file_that_cannot_be_deleted_does_not_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_delete(_path: str) -> None:
        raise PermissionError(errno.EACCES, "Permission denied")

    journal = tmp_path / "silence_scene_recovery.json"
    journal.write_text('{"version": 1, "phase": "active"}')
    monkeypatch.setattr("ledfx.silence_scene.os.unlink", no_delete)
    invalidate(str(journal))
    assert json.loads(journal.read_text())["phase"] == "cancelled"


@pytest.mark.asyncio
async def test_a_stop_does_not_take_back_a_delete_that_waits_for_the_disk(
    core_with_real_virtuals: MagicMock, tmp_path: Path
) -> None:
    """Else the next start would bring back a silence that is long over."""
    ledfx = core_with_real_virtuals
    await _plays_party_then_dance(ledfx)
    controller = await _silence_is_due(ledfx)
    await _finish_operation(controller)
    assert controller.state == "silence_active"
    disk_goes_on = threading.Event()
    _JOURNAL_THREAD.submit(disk_goes_on.wait, 10)

    controller.report_volume(ledfx.config.audio.min_volume + 0.01)
    await _settle()
    assert controller.state == "normal"
    operation = controller._operation
    assert operation is not None
    controller.stop_monitoring()
    operation.cancel()
    with pytest.raises(asyncio.CancelledError):
        await operation

    disk_goes_on.set()
    await asyncio.wrap_future(_JOURNAL_THREAD.submit(int))  # the disk is done
    assert not (tmp_path / "silence_scene_recovery.json").exists()
    await ledfx.playlists.stop()


@pytest.mark.asyncio
async def test_what_the_user_does_during_the_delete_stays(
    core_with_real_virtuals: MagicMock, tmp_path: Path, busy_disk: _BusyDisk
) -> None:
    """The lights and the playlist are back before the disk has deleted the file.
    A skip and a pause then are like any other time."""
    ledfx = core_with_real_virtuals
    await _plays_party_then_dance(ledfx)
    matrix = ledfx.virtuals.get_or_raise(MATRIX)
    busy_disk.write_goes_on.set()
    controller = await _silence_is_due(ledfx)
    await _finish_operation(controller)
    assert matrix.active_effect.type == "single_color"

    controller.report_volume(ledfx.config.audio.min_volume + 0.01)
    await _settle()
    assert controller.state == "normal"
    assert matrix.active_effect.type == "rainbow"
    assert (await ledfx.playlists.get_state())["paused"] is False
    await ledfx.playlists.next()
    await ledfx.playlists.pause()
    await _settle()

    busy_disk.go_on()
    await _finish_operation(controller)
    await _settle()
    assert (await ledfx.playlists.get_state())["paused"] is True
    assert not (tmp_path / "silence_scene_recovery.json").exists()
    controller.stop_monitoring()
    await ledfx.playlists.stop()


@pytest.mark.asyncio
async def test_a_playlist_the_user_pauses_in_silence_stays_paused(
    core_with_real_virtuals: MagicMock,
) -> None:
    """LedFx paused it already, for the silence scene. The user's pause counts
    all the same: the playlist doesn't play on when the sound is back."""
    ledfx = core_with_real_virtuals
    deliver_events(ledfx)
    ledfx.playlists = PlaylistManager(ledfx)
    ledfx.scenes = SceneManager(ledfx)
    evening = await ledfx.playlists.create_or_replace(
        {"name": "Evening", "items": [{"scene_id": "party"}]}
    )
    assert await ledfx.playlists.start(evening["id"])
    await asyncio.sleep(0)  # it plays its scene
    await asyncio.sleep(0)  # the events of all this are delivered
    controller = SilenceSceneController(ledfx)
    controller.start_monitoring()
    controller.report_volume(ledfx.config.audio.min_volume)
    await asyncio.sleep(0)
    await _elapse_timeout(controller)
    assert controller.state == "silence_active"

    assert await ledfx.playlists.set_paused(True)
    await asyncio.sleep(0)  # the controller hears of it
    controller.report_volume(ledfx.config.audio.min_volume + 0.01)
    await asyncio.sleep(0)
    if controller._operation is not None:
        await controller._operation

    player = ledfx.playlists.player()
    assert player is not None and player.paused
    await ledfx.playlists.stop()
    controller.stop_monitoring()


def test_audio_monitor_listens_while_monitoring(
    controller_core: tuple[SimpleNamespace, Path],
):
    """Its subscription keeps the stream open after the effects let go."""
    core, _journal_path = controller_core
    controller = SilenceSceneController(cast(LedFxCore, core))
    audio = core.audio_service
    controller.start_monitoring()
    controller.start_monitoring()  # a second start subscribes once

    assert audio.subscribers == [controller._keep_audio_source_active]

    controller.stop_monitoring()

    assert audio.subscribers == []


def _times_told(core: SimpleNamespace) -> int:
    """How often the pages were told that the system changed, since the last
    call."""
    told = [e for e in core.events.fired if isinstance(e, ResourceChangedEvent)]
    core.events.fired.clear()
    assert {(event.resource, event.id) for event in told} <= {("system", None)}
    return len(told)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("scene_enabled", "while_silent"), [(True, "silence_pending"), (False, "normal")]
)
async def test_silence_is_shown_and_told_once_it_holds(
    controller_core: tuple[SimpleNamespace, Path],
    monkeypatch: pytest.MonkeyPatch,
    scene_enabled: bool,
    while_silent: SilenceSceneState,
) -> None:
    """Sound at once, but silence not between two beats of a drum."""
    monkeypatch.setattr("ledfx.silence_scene.HOLDS_AFTER_SECONDS", 0.1)
    core, _journal_path = controller_core
    core.config.silence_scene.enabled = scene_enabled
    controller = SilenceSceneController(cast(LedFxCore, core))
    controller.start_monitoring()
    quiet = core.config.audio.min_volume
    loud = quiet + 0.01

    controller.report_volume(quiet)
    await asyncio.sleep(0)
    assert controller.shown == ShownSilence("normal", None, None, False, False)
    assert _times_told(core) == 0
    await asyncio.sleep(0.2)
    assert controller.shown == ShownSilence(while_silent, True, "audio", False, False)
    assert _times_told(core) == 1

    for volume in (loud, quiet) * 5:
        controller.report_volume(volume)
        await asyncio.sleep(0)
        assert controller.shown == ShownSilence("normal", False, "audio", False, False)
    assert _times_told(core) == 1

    await asyncio.sleep(0.2)
    assert controller.shown == ShownSilence(while_silent, True, "audio", False, False)
    assert _times_told(core) == 1

    controller.report_source_silence("sendspin_source_unavailable")
    await asyncio.sleep(0.2)
    assert controller.shown.reason == "sendspin_source_unavailable"
    assert _times_told(core) == 1
    controller.stop_monitoring()


@pytest.mark.asyncio
async def test_the_silence_scene_is_told_as_it_starts_and_ends(
    controller_core: tuple[SimpleNamespace, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The scene waits for its journal to be on the disk. When that takes longer
    # than silence must hold, the silence before the scene is rightly told too.
    monkeypatch.setattr("ledfx.silence_scene.HOLDS_AFTER_SECONDS", 60)
    core, _journal_path = controller_core
    controller = SilenceSceneController(cast(LedFxCore, core))
    controller.start_monitoring()
    controller.report_volume(core.config.audio.min_volume)
    await asyncio.sleep(0)
    assert _times_told(core) == 0

    await _elapse_timeout(controller)
    assert controller.state == "silence_active"
    assert _times_told(core) == 2  # activating, silence_active

    controller.report_volume(core.config.audio.min_volume + 0.01)
    await asyncio.sleep(0)
    assert controller._operation is not None
    await controller._operation
    assert controller.state == "normal"
    assert _times_told(core) == 2  # restoring, normal
    controller.stop_monitoring()


@pytest.mark.parametrize(
    "problem",
    [
        "sendspin_device_not_found",
        "sendspin_device_unavailable",
        "sendspin_server_too_old",
        "snapcast_device_not_found",
        "snapcast_device_unavailable",
    ],
)
async def test_a_network_audio_server_ledfx_cannot_use_counts_as_silence(
    controller_core: tuple[SimpleNamespace, Path], problem: str
) -> None:
    """It sends no volume to tell the silence by."""
    core, _journal_path = controller_core
    core.events = Events(core)
    controller = SilenceSceneController(cast(LedFxCore, core))
    controller.start_monitoring()

    core.events.fire_event(AudioSourceErrorEvent(problem, "gone", "server"))
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    assert controller.status()["timeout_pending"] is True
    controller.stop_monitoring()


@pytest.mark.asyncio
async def test_threshold_silence_persists_before_scene_then_restores(
    controller_core: tuple[SimpleNamespace, Path],
):
    core, journal_path = controller_core
    controller = SilenceSceneController(cast(LedFxCore, core))
    controller.start_monitoring()

    controller.report_volume(core.config.audio.min_volume)
    await asyncio.sleep(0)
    assert controller.status()["timeout_pending"] is True

    await _elapse_timeout(controller)
    assert core.scenes.activation_saw_durable_snapshot is True
    assert controller.state == "silence_active"
    entered = [
        event
        for event in core.events.fired
        if isinstance(event, SilenceSceneEnteredEvent)
    ]
    assert len(entered) == 1
    assert entered[0].to_dict() == {"event_type": Event.SILENCE_SCENE_ENTERED}
    persisted = json.loads(journal_path.read_text(encoding="utf-8"))
    assert persisted["version"] == 1
    assert persisted["phase"] == "active"

    controller.report_volume(core.config.audio.min_volume + 0.01)
    await asyncio.sleep(0)
    if controller._operation is not None:
        await controller._operation
    assert controller.state == "normal"
    assert not journal_path.exists()
    exited = [
        event
        for event in core.events.fired
        if isinstance(event, SilenceSceneExitedEvent)
    ]
    assert len(exited) == 1
    assert exited[0].to_dict() == {"event_type": Event.SILENCE_SCENE_EXITED}


@pytest.mark.asyncio
async def test_no_selected_scene_deactivates_then_restores_virtuals(
    controller_core: tuple[SimpleNamespace, Path],
):
    core, journal_path = controller_core
    core.config.silence_scene.scene_id = None
    original_config = {"speed": 4}
    virtual = SimpleNamespace(
        id="v1",
        active=True,
        active_effect=SimpleNamespace(
            type="bars",
            stored_config=SimpleNamespace(as_dict=lambda: original_config),
        ),
    )
    core.virtuals = _VirtualManager([virtual])
    clear_frames: list[str] = []

    def clear_frame() -> None:
        assert virtual.active is True
        clear_frames.append(virtual.id)
        virtual.active = False

    virtual.clear_frame = clear_frame

    def validate_config(_effect_type: str, settings: dict[str, object]) -> PluginConfig:
        return cfg(settings)

    core.effects = SimpleNamespace(validate_config=validate_config)
    controller = SilenceSceneController(cast(LedFxCore, core))
    controller.start_monitoring()
    controller.report_source_silence("test_silence")
    await asyncio.sleep(0)

    await _elapse_timeout(controller)
    assert virtual.active is False
    assert virtual.active_effect is None
    assert journal_path.exists()
    assert core.scenes.activation_saw_durable_snapshot is False
    assert controller.state == "silence_active"
    assert clear_frames == ["v1"]
    assert any(
        isinstance(event, SilenceSceneEnteredEvent) for event in core.events.fired
    )

    controller.report_source_unknown("test_playing")
    controller.report_volume(1.0)
    await asyncio.sleep(0)
    if controller._operation is not None:
        await controller._operation

    assert virtual.active is True
    assert virtual.active_effect is not None
    assert virtual.active_effect.type == "bars"
    assert virtual.active_effect.config.as_dict() == original_config
    assert controller.state == "normal"
    assert not journal_path.exists()
    assert any(
        isinstance(event, SilenceSceneExitedEvent) for event in core.events.fired
    )


@pytest.mark.asyncio
async def test_failed_snapshot_write_never_activates_scene(
    controller_core: tuple[SimpleNamespace, Path],
    monkeypatch: pytest.MonkeyPatch,
):
    core, journal_path = controller_core
    controller = SilenceSceneController(cast(LedFxCore, core))

    async def fail_write(snapshot: SilenceRecoverySnapshot) -> bool:
        return False

    monkeypatch.setattr(controller, "_write_journal", fail_write)
    controller.start_monitoring()

    controller.report_source_silence("test_silence")
    await asyncio.sleep(0)
    await _elapse_timeout(controller)

    assert controller.state == "normal"
    assert not core.scenes.activation_saw_durable_snapshot
    assert not journal_path.exists()


@pytest.mark.asyncio
async def test_startup_recovery_clears_snapshot_after_restore(
    controller_core: tuple[SimpleNamespace, Path],
):
    core, journal_path = controller_core
    journal_path.write_text(
        json.dumps(
            {
                "version": 1,
                "phase": "active",
                "silence_scene_id": "quiet",
                "virtuals": {},
                "playlist": {"active": False},
            }
        ),
        encoding="utf-8",
    )
    controller = SilenceSceneController(cast(LedFxCore, core))

    assert await controller.recover_startup() is StartupRecoveryOutcome.RECOVERED
    assert controller.state == "normal"
    assert not journal_path.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("off_because", "is_read"),
    [
        (None, False),
        ({"by_virtual_id": "mirror", "reason": "same_leds"}, True),
        ({"by_virtual_id": "mirror", "reason": "same_leds", "since": 1}, True),
        ({"by_virtual_id": "mirror", "reason": "no idea"}, False),
        ({"by_virtual_id": "mirror"}, False),
        ("mirror", False),
    ],
)
async def test_a_journal_counts_whatever_it_says_of_why_a_light_was_off(
    controller_core: tuple[SimpleNamespace, Path], off_because: object, is_read: bool
) -> None:
    """The reason is only shown: without it, the lights still come back."""
    core, _ = controller_core
    controller = SilenceSceneController(cast(LedFxCore, core))
    virtual = {
        "active": False,
        "effect_type": None,
        "effect_config": None,
        "off_because": off_because,
    }
    snapshot = {
        "version": 1,
        "phase": "active",
        "virtuals": {"bird": virtual},
        "playlist": {"active": False},
    }
    assert controller._valid_snapshot(snapshot)
    expected = OffBecause("bird", "mirror", "same_leds") if is_read else None
    assert read_off_because("bird", off_because) == expected


def _a_journal() -> dict[str, object]:
    """A journal as this version writes it, with a playlist that plays."""
    return {
        "version": 1,
        "phase": "active",
        "silence_scene_id": "quiet",
        "virtuals": {
            "bird": {
                "active": True,
                "effect_type": "rainbow",
                "effect_config": {"speed": 2},
                "runs_unstored": False,
                "off_because": None,
            },
        },
        "playlist": {
            "active": True,
            "paused": False,
            "playlist_id": "party",
            "index": 1,
            "order": [1, 0],
            "runtime_items": [
                {"scene_id": "dance", "duration_ms": 1000},
                {"scene_id": "chill", "duration_ms": 1000},
            ],
            "mode_override": None,
            "timing_override": None,
            "effective_duration_ms": 1000,
            "remaining_ms": 400,
            "remaining_for_order_pos": 1,
            "playlist": {},
        },
    }


_GONE = object()
"""In _journal_with: the key is taken out."""


def _journal_with(*changes: tuple[str, object]) -> dict[str, object]:
    """_a_journal, with a value put at each dotted path ("playlist.index")."""
    journal = _a_journal()
    for path, value in changes:
        *parents, key = path.split(".")
        part: dict[str, object] = journal
        for name in parents:
            part = cast(dict[str, object], part[name])
        if value is _GONE:
            del part[key]
        else:
            part[key] = value
    return journal


_NOT_PLAYING = ("playlist", {"active": False})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "journal",
    [
        pytest.param(_a_journal(), id="as this version writes it"),
        pytest.param(_journal_with(_NOT_PLAYING), id="no playlist plays"),
        pytest.param(
            _journal_with(
                ("virtuals.bird.runs_unstored", _GONE),
                ("virtuals.bird.off_because", _GONE),
            ),
            id="older: no runs_unstored or off_because",
        ),
        pytest.param(
            _journal_with(_NOT_PLAYING, ("virtuals", {})), id="no virtuals saved"
        ),
        pytest.param({"version": 1, "phase": "cancelled"}, id="cancelled, alone"),
        pytest.param(
            {"version": 1, "phase": "cancelled", "virtuals": 5, "playlist": None},
            id="cancelled: the rest is not looked at",
        ),
        pytest.param(
            _journal_with(
                ("virtuals.bird.effect_type", None),
                ("virtuals.bird.effect_config", None),
                ("virtuals.bird.active", False),
            ),
            id="a virtual without an effect",
        ),
        pytest.param(
            _journal_with(
                ("virtuals.bird.effect_type", _GONE),
                ("virtuals.bird.effect_config", _GONE),
            ),
            id="effect_type and effect_config left out",
        ),
        pytest.param(
            _journal_with(("playlist.remaining_ms", None)), id="remaining_ms None"
        ),
        pytest.param(
            _journal_with(("playlist.remaining_ms", _GONE)),
            id="remaining_ms left out",
        ),
        pytest.param(
            _journal_with(("playlist.order", []), ("playlist.index", 7)),
            id="no order: index is not held to it",
        ),
        # Not checked: a value that this version can't read still counts.
        pytest.param(
            _journal_with(
                ("phase", 3),
                ("silence_scene_id", ["quiet"]),
                ("since", "yesterday"),
                ("virtuals.bird.off_because", "mirror"),
                ("virtuals.bird.mood", "sunny"),
                ("playlist.paused", "maybe"),
                ("playlist.mode_override", "backwards"),
                ("playlist.timing_override", 3),
                ("playlist.effective_duration_ms", "long"),
                ("playlist.remaining_for_order_pos", "x"),
                ("playlist.playlist", "party"),
                ("playlist.shuffled_by", "nobody"),
            ),
            id="fields that are not checked",
        ),
        pytest.param(
            _journal_with(
                (
                    "playlist",
                    {"active": False, "playlist_id": 5, "index": -1, "order": "x"},
                )
            ),
            id="no playlist plays: its other fields are not checked",
        ),
    ],
)
async def test_a_journal_that_counts(
    controller_core: tuple[SimpleNamespace, Path], journal: object
) -> None:
    core, _ = controller_core
    controller = SilenceSceneController(cast(LedFxCore, core))
    assert controller._valid_snapshot(journal)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "journal",
    [
        pytest.param([], id="not an object"),
        pytest.param(_journal_with(("version", 2)), id="another version"),
        pytest.param(_journal_with(("version", "1")), id="version as text"),
        pytest.param(_journal_with(("version", _GONE)), id="no version"),
        pytest.param({"version": 2, "phase": "cancelled"}, id="cancelled, version 2"),
        pytest.param(_journal_with(("virtuals", _GONE)), id="no virtuals"),
        pytest.param(_journal_with(("playlist", _GONE)), id="no playlist"),
        pytest.param(_journal_with(("virtuals", [])), id="virtuals: a list"),
        pytest.param(_journal_with(("playlist", [])), id="playlist: a list"),
        # A virtual
        pytest.param(
            _journal_with(("virtuals.bird", True)), id="virtual: not an object"
        ),
        pytest.param(
            _journal_with(("virtuals.bird.active", _GONE)), id="virtual: no active"
        ),
        pytest.param(
            _journal_with(("virtuals.bird.active", 1)), id="virtual: active as 1"
        ),
        pytest.param(
            _journal_with(("virtuals.bird.effect_type", 3)),
            id="virtual: effect_type a number",
        ),
        pytest.param(
            _journal_with(("virtuals.bird.effect_config", [])),
            id="virtual: effect_config a list",
        ),
        pytest.param(
            _journal_with(("virtuals.bird.runs_unstored", "no")),
            id="virtual: runs_unstored as text",
        ),
        pytest.param(
            _journal_with(("virtuals.bird.runs_unstored", None)),
            id="virtual: runs_unstored None",
        ),
        # The playlist, playing or not
        pytest.param(
            _journal_with(("playlist.active", _GONE)), id="playlist: no active"
        ),
        pytest.param(
            _journal_with(("playlist.active", "yes")), id="playlist: active as text"
        ),
        pytest.param(_journal_with(("playlist.active", 0)), id="playlist: active as 0"),
        # A playlist that plays
        pytest.param(
            _journal_with(("playlist.playlist_id", _GONE)), id="playing: no playlist_id"
        ),
        pytest.param(
            _journal_with(("playlist.playlist_id", 5)), id="playing: playlist_id 5"
        ),
        pytest.param(
            _journal_with(("playlist.runtime_items", _GONE)), id="playing: no items"
        ),
        pytest.param(
            _journal_with(("playlist.runtime_items", []), ("playlist.order", [])),
            id="playing: empty items",
        ),
        pytest.param(
            _journal_with(("playlist.runtime_items", ["dance", "chill"])),
            id="playing: an item not an object",
        ),
        pytest.param(
            _journal_with(("playlist.runtime_items", {"a": {}})),
            id="playing: items an object",
        ),
        pytest.param(_journal_with(("playlist.index", _GONE)), id="playing: no index"),
        pytest.param(_journal_with(("playlist.index", -1)), id="playing: index -1"),
        pytest.param(_journal_with(("playlist.index", True)), id="playing: index True"),
        pytest.param(_journal_with(("playlist.index", 1.0)), id="playing: index 1.0"),
        pytest.param(_journal_with(("playlist.index", "1")), id="playing: index text"),
        pytest.param(
            _journal_with(("playlist.index", 2)), id="playing: index past the order"
        ),
        pytest.param(_journal_with(("playlist.order", _GONE)), id="playing: no order"),
        pytest.param(_journal_with(("playlist.order", "10")), id="playing: order text"),
        pytest.param(
            _journal_with(("playlist.order", [1, 2])),
            id="playing: order names a missing item",
        ),
        pytest.param(
            _journal_with(("playlist.order", [1, -1])), id="playing: order has -1"
        ),
        pytest.param(
            _journal_with(("playlist.order", [True, 0])), id="playing: order has True"
        ),
        pytest.param(
            _journal_with(("playlist.order", [1.0, 0])), id="playing: order has 1.0"
        ),
        pytest.param(
            _journal_with(("playlist.remaining_ms", -1)), id="playing: remaining_ms -1"
        ),
        pytest.param(
            _journal_with(("playlist.remaining_ms", True)),
            id="playing: remaining_ms True",
        ),
        pytest.param(
            _journal_with(("playlist.remaining_ms", 0.5)),
            id="playing: remaining_ms 0.5",
        ),
        pytest.param(
            _journal_with(("playlist.remaining_ms", "400")),
            id="playing: remaining_ms text",
        ),
    ],
)
async def test_a_journal_that_does_not_count(
    controller_core: tuple[SimpleNamespace, Path], journal: object
) -> None:
    core, _ = controller_core
    controller = SilenceSceneController(cast(LedFxCore, core))
    assert not controller._valid_snapshot(journal)


@pytest.mark.asyncio
async def test_startup_recovery_waits_when_a_stop_began_during_the_read(
    controller_core: tuple[SimpleNamespace, Path],
    monkeypatch: pytest.MonkeyPatch,
):
    core, journal_path = controller_core
    journal: SilenceRecoverySnapshot = {
        "version": 1,
        "phase": "active",
        "silence_scene_id": "quiet",
        "virtuals": {},
        "playlist": {"active": False},
    }
    journal_path.write_text(json.dumps(journal), encoding="utf-8")
    controller = SilenceSceneController(cast(LedFxCore, core))
    read_journal = controller._read_journal

    def read_then_stop() -> object:
        snapshot = read_journal()
        core.stopping = True  # SIGTERM while the journal was being read
        return snapshot

    monkeypatch.setattr(controller, "_read_journal", read_then_stop)

    assert await controller.recover_startup() is StartupRecoveryOutcome.RECOVERY_PENDING
    assert controller.state != "startup_recovery"
    assert json.loads(journal_path.read_text(encoding="utf-8")) == journal


@pytest.mark.asyncio
async def test_startup_recovery_ignores_deleted_virtuals(
    controller_core: tuple[SimpleNamespace, Path],
):
    core, journal_path = controller_core
    journal_path.write_text(
        json.dumps(
            {
                "version": 1,
                "phase": "active",
                "silence_scene_id": "quiet",
                "virtuals": {
                    "deleted": {
                        "active": True,
                        "effect_type": "bars",
                        "effect_config": {},
                    }
                },
                "playlist": {"active": False},
            }
        ),
        encoding="utf-8",
    )
    controller = SilenceSceneController(cast(LedFxCore, core))

    assert await controller.recover_startup() is StartupRecoveryOutcome.RECOVERED
    assert controller.state == "normal"
    assert not journal_path.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", [True, False], ids=["the light's own", "a cover"])
async def test_a_gradient_after_the_silence_is_stored_as_before_it(
    core_with_real_virtuals: MagicMock, stored: bool
) -> None:
    ledfx = core_with_real_virtuals
    deliver_events(ledfx)
    ledfx.playlists = _Playlists()
    ledfx.scenes = SceneManager(ledfx)
    entry = ledfx.virtuals.set_effect(MATRIX, "gradient", cfg({})).entry
    before = entry.effect.config["gradient"]
    if not stored:
        ledfx.virtuals.set_effect(MATRIX, "gradient", cfg({}), store=False)
    await asyncio.sleep(0)  # the events of all this are delivered
    controller = SilenceSceneController(ledfx)
    controller.start_monitoring()
    controller.report_volume(ledfx.config.audio.min_volume)
    await asyncio.sleep(0)
    await _elapse_timeout(controller)
    assert controller.state == "silence_active"
    controller.report_volume(ledfx.config.audio.min_volume + 0.01)
    await asyncio.sleep(0)
    if controller._operation is not None:
        await controller._operation
    assert controller.state == "normal"

    picked = "linear-gradient(90deg, rgb(0, 255, 0) 0%, rgb(255, 255, 0) 100%)"
    ledfx.virtuals.apply_global_config(GlobalEffectUpdate(gradient=picked))

    assert entry.effect.config["gradient"] == (picked if stored else before)
    controller.stop_monitoring()


def _running(ledfx: MagicMock) -> set[str]:
    return {virtual.id for virtual in ledfx.virtuals.values() if virtual.active}


async def _silence_and_sound(ledfx: MagicMock) -> None:
    """The silence scene starts, and then the sound is back."""
    deliver_events(ledfx)
    ledfx.playlists = _Playlists()
    ledfx.scenes = SceneManager(ledfx)
    controller = SilenceSceneController(ledfx)
    controller.start_monitoring()
    controller.report_volume(ledfx.config.audio.min_volume)
    await asyncio.sleep(0)
    await _elapse_timeout(controller)
    assert controller.state == "silence_active"
    controller.report_volume(ledfx.config.audio.min_volume + 0.01)
    await asyncio.sleep(0)
    if controller._operation is not None:
        await controller._operation
    assert controller.state == "normal"
    controller.stop_monitoring()


@pytest.mark.asyncio
async def test_a_paused_virtual_takes_no_pixels_when_the_sound_is_back(
    core_with_real_virtuals: MagicMock,
) -> None:
    """Bug fix: "mirror", paused on the first pixels of "dj bird", got its effect
    back by running, which paused dj bird."""
    ledfx = core_with_real_virtuals
    ledfx.virtuals.set_effect(MIRROR, "rainbow", cfg({}))
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    assert _running(ledfx) == {"dj bird"}

    await _silence_and_sound(ledfx)

    assert _running(ledfx) == {"dj bird"}
    mirror = ledfx.virtuals.get_or_raise(MIRROR)
    assert mirror.active_effect.type == "rainbow"


@pytest.mark.asyncio
async def test_a_temporary_effect_is_over_when_the_sound_is_back(
    core_with_real_virtuals: MagicMock,
) -> None:
    """Bug fix: it came back as an effect that stays, and the virtual it had
    paused stayed off."""
    ledfx = core_with_real_virtuals
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    ledfx.virtuals.set_effect(MIRROR, "rainbow", cfg({}), fallback=60.0)
    assert _running(ledfx) == {"mirror"}

    await _silence_and_sound(ledfx)

    assert _running(ledfx) == {"dj bird"}
    assert ledfx.virtuals.get_or_raise(MIRROR).active_effect is None


@pytest.mark.asyncio
async def test_a_changed_gradient_does_not_end_the_silence_scene_that_shows_it(
    core_with_real_virtuals: MagicMock,
) -> None:
    ledfx = core_with_real_virtuals
    deliver_events(ledfx)
    ledfx.playlists = _Playlists()
    ledfx.scenes = SceneManager(ledfx)
    old = "linear-gradient(90deg, #000011 0%, #000022 100%)"
    new = "linear-gradient(90deg, #110000 0%, #220000 100%)"
    ledfx.config.user_gradients = saved_gradients({"Calm": old})
    linked = {"type": "gradient", "config": {"gradient": gradient_id(0)}}
    ledfx.config.scenes["quiet"] = Scene.model_validate(
        {"name": "Quiet", "virtuals": {"matrix": linked}}
    )
    matrix = ledfx.virtuals.set_effect(MATRIX, "rainbow", cfg({}))
    await asyncio.sleep(0)  # the events of all this are delivered
    controller = SilenceSceneController(ledfx)
    controller.start_monitoring()
    controller.report_volume(ledfx.config.audio.min_volume)
    await asyncio.sleep(0)
    await _elapse_timeout(controller)

    ledfx.palette.gradients.update(gradient_id(0), value=new)
    await asyncio.sleep(0)  # and those of the change
    assert controller.state == "silence_active"
    assert matrix.active_effect.config.gradient == new

    controller.report_volume(ledfx.config.audio.min_volume + 0.01)
    await asyncio.sleep(0)
    if controller._operation is not None:
        await controller._operation
    assert controller.state == "normal"
    assert matrix.active_effect.type == "rainbow"
    controller.stop_monitoring()


@pytest.mark.asyncio
async def test_a_light_whose_stored_effect_uses_a_gradient_is_counted_during_the_silence(
    core_with_real_virtuals: MagicMock,
) -> None:
    """The silence scene shows another effect, but the light's own comes back
    with the sound: its gradient stays in use."""
    ledfx = core_with_real_virtuals
    deliver_events(ledfx)
    ledfx.playlists = _Playlists()
    ledfx.scenes = SceneManager(ledfx)
    ledfx.config.user_gradients = saved_gradients(
        {"Calm": "linear-gradient(90deg, #000011 0%, #000022 100%)"}
    )
    ledfx.config.scenes["quiet"] = Scene.model_validate(
        {"name": "Quiet", "virtuals": {"matrix": {"type": "rainbow", "config": {}}}}
    )
    linked = cfg({"gradient": gradient_id(0)})
    matrix = ledfx.virtuals.set_effect(MATRIX, "gradient", linked)
    await asyncio.sleep(0)
    controller = SilenceSceneController(ledfx)
    controller.start_monitoring()
    controller.report_volume(ledfx.config.audio.min_volume)
    await asyncio.sleep(0)
    await _elapse_timeout(controller)
    assert controller.state == "silence_active"
    assert matrix.active_effect.type == "rainbow"

    used_by = ledfx.palette.gradients.usage(gradient_id(0))
    assert used_by.virtuals == {matrix.id: matrix.name}
    controller.stop_monitoring()


@pytest.mark.asyncio
async def test_a_virtual_left_without_segments_does_not_block_the_silence_scene(
    core_with_real_virtuals: MagicMock, tmp_path: Path
) -> None:
    ledfx = core_with_real_virtuals
    deliver_events(ledfx)
    ledfx.playlists = _Playlists()
    ledfx.scenes = SceneManager(ledfx)
    ledfx.virtuals.set_effect(MATRIX, "rainbow", cfg({}))
    await asyncio.sleep(0)  # the events of all this are delivered
    controller = SilenceSceneController(ledfx)
    controller.start_monitoring()
    controller.report_volume(ledfx.config.audio.min_volume)
    await asyncio.sleep(0)
    await _elapse_timeout(controller)
    assert controller.state == "silence_active"

    ledfx.virtuals.set_segments(MATRIX, [])
    controller.report_volume(ledfx.config.audio.min_volume + 0.01)
    await asyncio.sleep(0)
    assert controller._operation is not None
    await controller._operation

    assert controller.state == "normal"
    assert controller.status()["recovery_pending"] is False
    assert not (tmp_path / "silence_scene_recovery.json").exists()
    controller.stop_monitoring()


@pytest.mark.asyncio
async def test_a_refused_effect_is_tried_again_while_the_virtual_has_segments(
    core_with_real_virtuals: MagicMock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledfx = core_with_real_virtuals
    ledfx.stopping = False
    snapshot: SilenceRecoverySnapshot = {
        "version": 1,
        "phase": "active",
        "silence_scene_id": "quiet",
        "virtuals": {
            "matrix": {"active": True, "effect_type": "rainbow", "effect_config": {}}
        },
        "playlist": {"active": False},
    }
    journal_path = tmp_path / "silence_scene_recovery.json"
    journal_path.write_text(json.dumps(snapshot), encoding="utf-8")
    matrix = ledfx.virtuals.get_or_raise(MATRIX)
    monkeypatch.setattr(matrix, "set_effect", MagicMock(side_effect=RuntimeError))

    outcome = await SilenceSceneController(ledfx).recover_startup()

    assert outcome is StartupRecoveryOutcome.RECOVERY_PENDING
    assert journal_path.exists()


@pytest.mark.asyncio
async def test_recovery_from_an_older_journal_stores_later_changes(
    core_with_real_virtuals: MagicMock, tmp_path: Path
) -> None:
    ledfx = core_with_real_virtuals
    ledfx.stopping = False
    matrix = ledfx.virtuals.set_effect(MATRIX, "gradient", cfg({}))
    snapshot: SilenceRecoverySnapshot = {
        "version": 1,
        "phase": "active",
        "silence_scene_id": "quiet",
        "virtuals": {
            "matrix": {"active": True, "effect_type": "gradient", "effect_config": {}}
        },
        "playlist": {"active": False},
    }
    (tmp_path / "silence_scene_recovery.json").write_text(
        json.dumps(snapshot), encoding="utf-8"
    )

    outcome = await SilenceSceneController(ledfx).recover_startup()

    assert outcome is StartupRecoveryOutcome.RECOVERED
    ledfx.virtuals.apply_global_config(GlobalEffectUpdate(brightness=0.25))
    assert matrix.entry.effect.config["brightness"] == 0.25


@pytest.mark.asyncio
async def test_recovery_resets_settings_naming_a_deleted_virtual(
    core_with_real_virtuals: MagicMock, tmp_path: Path
) -> None:
    """The effect from before the silence comes back without the virtual
    deleted meanwhile, and keeps its other settings."""
    ledfx = core_with_real_virtuals
    ledfx.stopping = False
    snapshot: SilenceRecoverySnapshot = {
        "version": 1,
        "phase": "active",
        "silence_scene_id": "quiet",
        "virtuals": {
            "matrix": {
                "active": True,
                "effect_type": "blender",
                "effect_config": {},
                "effect_parts": {
                    "mask": {
                        "type": "another_light",
                        "config": {"virtual_id": "mirror"},
                    },
                    "foreground": {
                        "type": "another_light",
                        "config": {"virtual_id": "dj bird"},
                    },
                },
            }
        },
        "playlist": {"active": False},
    }
    (tmp_path / "silence_scene_recovery.json").write_text(
        json.dumps(snapshot), encoding="utf-8"
    )
    ledfx.virtuals.remove(MIRROR)
    controller = SilenceSceneController(ledfx)

    assert await controller.recover_startup() is StartupRecoveryOutcome.RECOVERED

    matrix = ledfx.virtuals.get_or_raise(MATRIX)
    assert matrix.active_effect.type == "blender"
    parts = matrix.active_effect.to_store().parts
    assert lights_shown(parts) == {"mask": "", "foreground": "dj bird"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("effect_type", "effect_config"),
    [("singleColor", {}), ("rainbow", {"brightness": "high"})],
)
async def test_a_refused_effect_leaves_no_journal_behind(
    core_with_real_virtuals: MagicMock,
    tmp_path: Path,
    effect_type: str,
    effect_config: dict[str, object],
) -> None:
    """A journal from before an update that renamed the effect, or changed its
    settings. Kept, it would put the old lights back at every sound, and the
    silence scene would never come on."""
    ledfx = core_with_real_virtuals
    ledfx.stopping = False
    ledfx.playlists = PlaylistManager(ledfx)
    ledfx.scenes = SceneManager(ledfx)
    matrix = ledfx.virtuals.get_or_raise(MATRIX)
    ledfx.virtuals.set_effect(matrix.id, "energy", cfg({}))
    snapshot: SilenceRecoverySnapshot = {
        "version": 1,
        "phase": "active",
        "silence_scene_id": "quiet",
        "virtuals": {
            "matrix": {
                "active": True,
                "effect_type": effect_type,
                "effect_config": effect_config,
            }
        },
        "playlist": {"active": False},
    }
    journal_path = tmp_path / "silence_scene_recovery.json"
    journal_path.write_text(json.dumps(snapshot), encoding="utf-8")
    controller = SilenceSceneController(ledfx)
    controller.start_monitoring()

    assert await controller.recover_startup() is StartupRecoveryOutcome.RECOVERED
    assert not journal_path.exists()
    assert (matrix.active, matrix.active_effect.type) == (True, "energy")

    controller._handle_activity(False, "audio")
    await _elapse_timeout(controller)
    assert controller.state == "silence_active"


@pytest.mark.asyncio
async def test_startup_recovery_ignores_a_deleted_playlist(
    controller_core: tuple[SimpleNamespace, Path],
) -> None:
    core, journal_path = controller_core
    snapshot: SilenceRecoverySnapshot = {
        "version": 1,
        "phase": "active",
        "silence_scene_id": "quiet",
        "virtuals": {},
        "playlist": {
            "active": True,
            "playlist_id": "deleted",
            "runtime_items": [{"scene_id": "quiet"}],
            "index": 0,
            "order": [0],
        },
    }
    journal_path.write_text(json.dumps(snapshot), encoding="utf-8")
    controller = SilenceSceneController(cast(LedFxCore, core))

    assert await controller.recover_startup() is StartupRecoveryOutcome.RECOVERED
    assert core.playlists.restore_calls == 0
    assert controller.status()["recovery_pending"] is False
    assert not journal_path.exists()


@pytest.mark.asyncio
async def test_incomplete_playlist_recovery_retries_on_activity_only(
    controller_core: tuple[SimpleNamespace, Path],
):
    core, journal_path = controller_core
    core.playlists.restore_results = [False, False, True]
    journal_path.write_text(
        json.dumps(
            {
                "version": 1,
                "phase": "active",
                "silence_scene_id": "quiet",
                "virtuals": {},
                "playlist": {
                    "active": True,
                    "playlist_id": "p1",
                    "runtime_items": [{"scene_id": "quiet"}],
                    "index": 0,
                    "order": [0],
                },
            }
        ),
        encoding="utf-8",
    )
    controller = SilenceSceneController(cast(LedFxCore, core))
    controller.start_monitoring()

    assert await controller.recover_startup() is StartupRecoveryOutcome.RECOVERY_PENDING
    assert core.playlists.restore_calls == 1
    assert controller.status()["recovery_pending"] is True

    controller._handle_activity(False, "audio")
    assert controller._operation is not None
    await controller._operation
    assert core.playlists.restore_calls == 2
    assert controller.status()["recovery_pending"] is True
    assert controller.status()["timeout_pending"] is False
    assert controller._timer is None

    controller._handle_activity(True, "audio")
    assert controller._operation is not None
    await controller._operation
    assert core.playlists.restore_calls == 3
    assert controller.status()["recovery_pending"] is False
    assert not journal_path.exists()


@pytest.mark.asyncio
async def test_a_refused_playlist_leaves_no_journal_behind(
    core_with_real_scenes: MagicMock, tmp_path: Path
) -> None:
    """A journal of a version with other rules. Kept, it would put the old
    lights back at every sound, and the silence scene would never come on."""
    ledfx = core_with_real_scenes
    playlist = await ledfx.playlists.create_or_replace({"name": "p1", "items": []})
    journal_path = tmp_path / "silence_scene_recovery.json"
    snapshot: SilenceRecoverySnapshot = {
        "version": 1,
        "phase": "active",
        "virtuals": {},
        "playlist": {
            "active": True,
            "playlist_id": playlist["id"],
            "runtime_items": [{"scene_id": "quiet", "duration_ms": 1}],
            "index": 0,
            "order": [0],
        },
    }
    journal_path.write_text(json.dumps(snapshot), encoding="utf-8")
    controller = SilenceSceneController(ledfx)
    controller.start_monitoring()

    assert await controller.recover_startup() is StartupRecoveryOutcome.RECOVERED
    assert not journal_path.exists()
    assert (await ledfx.playlists.get_state())["active_playlist"] is None

    controller._handle_activity(False, "audio")
    await _elapse_timeout(controller)
    assert controller.state == "silence_active"


@pytest.mark.asyncio
async def test_missing_startup_journal_is_distinct_from_recovery_failure(
    controller_core: tuple[SimpleNamespace, Path],
):
    core, journal_path = controller_core
    controller = SilenceSceneController(cast(LedFxCore, core))

    assert await controller.recover_startup() is StartupRecoveryOutcome.NO_RECOVERY
    assert not journal_path.exists()


@pytest.mark.asyncio
async def test_cancelled_journal_allows_normal_startup(
    controller_core: tuple[SimpleNamespace, Path],
):
    core, journal_path = controller_core
    journal_path.write_text(
        json.dumps({"version": 1, "phase": "cancelled"}), encoding="utf-8"
    )
    controller = SilenceSceneController(cast(LedFxCore, core))

    assert await controller.recover_startup() is StartupRecoveryOutcome.NO_RECOVERY
    assert not journal_path.exists()


@pytest.mark.parametrize(
    "journal_contents",
    [
        "{not-json",
        json.dumps({"version": 999, "phase": "active"}),
    ],
)
@pytest.mark.asyncio
async def test_corrupt_or_unsupported_journal_is_preserved_and_blocks_override(
    controller_core: tuple[SimpleNamespace, Path], journal_contents: str
):
    core, journal_path = controller_core
    journal_path.write_text(journal_contents, encoding="utf-8")
    controller = SilenceSceneController(cast(LedFxCore, core))
    controller.start_monitoring()

    assert await controller.recover_startup() is StartupRecoveryOutcome.RECOVERY_FAILED
    controller._handle_activity(False, "audio")

    assert journal_path.read_text(encoding="utf-8") == journal_contents
    assert controller.state == "recovery_failed"
    assert controller.status()["recovery_pending"] is True
    assert controller._timer is None

    restarted = SilenceSceneController(cast(LedFxCore, core))
    assert await restarted.recover_startup() is StartupRecoveryOutcome.RECOVERY_FAILED
    assert journal_path.read_text(encoding="utf-8") == journal_contents


@pytest.mark.asyncio
async def test_unreadable_startup_journal_is_preserved(
    controller_core: tuple[SimpleNamespace, Path],
    monkeypatch: pytest.MonkeyPatch,
):
    core, journal_path = controller_core
    journal_path.write_text("diagnostic contents", encoding="utf-8")
    controller = SilenceSceneController(cast(LedFxCore, core))

    def fail_read() -> object:
        raise PermissionError("read denied")

    monkeypatch.setattr(controller, "_read_journal", fail_read)
    assert await controller.recover_startup() is StartupRecoveryOutcome.RECOVERY_FAILED
    assert journal_path.read_text(encoding="utf-8") == "diagnostic contents"
    assert controller.state == "recovery_failed"


@pytest.mark.asyncio
async def test_unknown_source_does_not_restore_active_silence_override(
    controller_core: tuple[SimpleNamespace, Path],
):
    core, journal_path = controller_core
    controller = SilenceSceneController(cast(LedFxCore, core))
    controller.start_monitoring()
    controller.report_source_silence("sendspin_paused")
    await asyncio.sleep(0)
    await _elapse_timeout(controller)
    assert controller.state == "silence_active"

    controller.report_source_unknown("sendspin_stream_started")
    await asyncio.sleep(0)

    assert controller.state == "silence_active"
    assert journal_path.exists()


@pytest.mark.asyncio
async def test_unknown_resets_volume_deduplication_after_forced_silence(
    controller_core: tuple[SimpleNamespace, Path],
):
    core, _journal_path = controller_core
    controller = SilenceSceneController(cast(LedFxCore, core))
    controller.start_monitoring()
    controller.report_source_silence("sendspin_paused")
    await asyncio.sleep(0)
    controller.report_source_unknown("sendspin_resumed")
    await asyncio.sleep(0)

    controller.report_volume(core.config.audio.min_volume + 0.01)
    await asyncio.sleep(0)

    assert controller.status()["audio_silent"] is False
    assert controller.status()["timeout_pending"] is False


@pytest.mark.asyncio
async def test_audio_device_change_clears_forced_silence_for_next_source(
    controller_core: tuple[SimpleNamespace, Path],
):
    core, _journal_path = controller_core
    controller = SilenceSceneController(cast(LedFxCore, core))
    controller.start_monitoring()
    controller.report_source_silence("sendspin_connected")
    await asyncio.sleep(0)
    assert controller._source_forced_silence is True

    controller._on_audio_device_change(None)
    await asyncio.sleep(0)
    controller.report_volume(core.config.audio.min_volume + 0.01)
    await asyncio.sleep(0)

    assert controller._source_forced_silence is False
    assert controller.status()["audio_silent"] is False


@pytest.mark.asyncio
async def test_resumed_silent_volume_does_not_restore_until_audio_exceeds_threshold(
    controller_core: tuple[SimpleNamespace, Path],
):
    core, journal_path = controller_core
    controller = SilenceSceneController(cast(LedFxCore, core))
    controller.start_monitoring()
    controller.report_source_silence("sendspin_paused")
    await asyncio.sleep(0)
    await _elapse_timeout(controller)
    assert controller.state == "silence_active"

    controller.report_source_unknown("sendspin_playback_resumed")
    await asyncio.sleep(0)
    controller.report_volume(core.config.audio.min_volume)
    await asyncio.sleep(0)
    assert controller.state == "silence_active"
    assert journal_path.exists()

    controller.report_volume(core.config.audio.min_volume + 0.01)
    await asyncio.sleep(0)
    if controller._operation is not None:
        await controller._operation

    assert controller.state == "normal"
    assert not journal_path.exists()


@pytest.mark.asyncio
async def test_playlist_checkpoint_precedes_pause_and_scene_activation(
    controller_core: tuple[SimpleNamespace, Path],
):
    core, _journal_path = controller_core
    operations: list[str] = []

    def checkpoint() -> dict[str, object]:
        operations.append("checkpoint")
        return {"active": True, "playlist_id": "p1"}

    async def pause() -> bool:
        operations.append("pause")
        return True

    core.playlists.recovery_checkpoint = checkpoint
    core.playlists.pause = pause

    def activate_scene(
        _scene_id: str,
        *,
        save_config_after: bool = True,
        persist: bool = True,
        strict: bool = False,
    ) -> bool:
        operations.append("scene")
        return True

    core.scenes.activate = activate_scene
    controller = SilenceSceneController(cast(LedFxCore, core))
    controller.start_monitoring()
    controller.report_source_silence("test_silence")
    await asyncio.sleep(0)

    await _elapse_timeout(controller)

    # The first is for the file, which a busy disk can take a while to write.
    assert operations == ["checkpoint", "checkpoint", "pause", "scene"]


@pytest.mark.asyncio
@pytest.mark.parametrize("scene_id", ["quiet", None])
async def test_manual_action_cancels_activation_and_invalidates_journal(
    controller_core: tuple[SimpleNamespace, Path], scene_id: SceneId | None
):
    core, journal_path = controller_core
    core.config.silence_scene.scene_id = scene_id
    pause_started = asyncio.Event()
    never_release = asyncio.Event()

    async def pause() -> bool:
        pause_started.set()
        await never_release.wait()
        return True

    core.playlists.recovery_checkpoint = lambda: {
        "active": True,
        "playlist_id": "p1",
    }
    core.playlists.pause = pause
    controller = SilenceSceneController(cast(LedFxCore, core))
    controller.start_monitoring()
    controller.report_source_silence("test_silence")
    await asyncio.sleep(0)
    controller._cancel_timer()
    controller._timeout_elapsed()
    activation = controller._operation
    assert activation is not None
    await pause_started.wait()

    controller._on_user_operation(
        EffectSetEvent("manual", "effect", "v1", "bars", True, False)
    )
    cancellation = controller._operation
    assert cancellation is not None and cancellation is not activation
    await cancellation

    assert not journal_path.exists()
    assert controller.state == "normal"
    assert controller._operation is None


@pytest.mark.asyncio
@pytest.mark.parametrize("scene_id", ["quiet", None])
async def test_manual_effect_during_playlist_restoration_is_not_overwritten(
    controller_core: tuple[SimpleNamespace, Path], scene_id: SceneId | None
):
    core, journal_path = controller_core
    restoring_playlist = asyncio.Event()
    never_release = asyncio.Event()
    manual_effect = SimpleNamespace(type="manual")
    virtual = SimpleNamespace(
        id="v1",
        active=True,
        active_effect=SimpleNamespace(type="before", config=None),
    )
    core.virtuals = _VirtualManager([virtual])

    def validate_config(_effect_type: str, settings: dict[str, object]) -> PluginConfig:
        return cfg(settings)

    core.effects = SimpleNamespace(validate_config=validate_config)

    async def block_playlist_restore(_checkpoint: dict[str, object]) -> bool:
        restoring_playlist.set()
        await never_release.wait()
        return True

    core.playlists.restore_checkpoint = block_playlist_restore
    controller = SilenceSceneController(cast(LedFxCore, core))
    snapshot: SilenceRecoverySnapshot = {
        "version": 1,
        "phase": "active",
        "silence_scene_id": scene_id,
        "virtuals": {
            "v1": {
                "active": True,
                "effect_type": "bars",
                "effect_config": {},
            }
        },
        "playlist": {
            "active": True,
            "playlist_id": "p1",
            "runtime_items": [{"scene_id": "quiet"}],
            "index": 0,
            "order": [0],
        },
    }
    assert await controller._write_journal(snapshot)
    controller._journal = snapshot
    controller._state = "silence_active"
    controller.start_monitoring()

    controller._handle_activity(True, "audio")
    restoration = controller._operation
    assert restoration is not None
    await restoring_playlist.wait()
    virtual.active_effect = manual_effect

    controller._on_user_operation(
        EffectSetEvent("manual", "effect", "v1", "bars", True, False)
    )
    cancellation = controller._operation
    assert cancellation is not None and cancellation is not restoration
    await cancellation

    assert virtual.active_effect is manual_effect
    assert controller._journal is None
    assert not journal_path.exists()


@pytest.mark.asyncio
async def test_controller_generated_scene_activation_is_ignored_as_manual_action(
    controller_core: tuple[SimpleNamespace, Path],
):
    core, _journal_path = controller_core
    controller = SilenceSceneController(cast(LedFxCore, core))
    controller._state = "silence_active"
    event = SceneActivatedEvent("quiet")
    event._automated = True
    controller._on_user_operation(event)
    assert controller.state == "silence_active"
    assert controller._operation is None


@pytest.mark.asyncio
async def test_unavailable_scene_does_not_create_a_recovery_journal(
    controller_core: tuple[SimpleNamespace, Path],
):
    core, journal_path = controller_core
    core.config.silence_scene.scene_id = "deleted"
    controller = SilenceSceneController(cast(LedFxCore, core))
    controller.start_monitoring()

    controller.report_source_silence("test_silence")
    await asyncio.sleep(0)
    await _elapse_timeout(controller)

    assert controller.state == "normal"
    assert not journal_path.exists()


@pytest.mark.parametrize(
    "report",
    [
        methodcaller("report_volume", 1.0),
        methodcaller("report_source_silence", "paused"),
        methodcaller("report_source_unknown", "started"),
    ],
    ids=["volume", "silence", "unknown"],
)
def test_a_report_while_the_loop_closes_is_dropped(
    tmp_path: Path, report: Callable[[SilenceSceneController], None]
) -> None:
    """The audio callback asks whether the loop runs, and then it closes."""
    core = fake_ledfx()
    core.config_dir = str(tmp_path)
    core.loop.is_running.return_value = True
    core.loop.call_soon_threadsafe.side_effect = RuntimeError("Event loop is closed")

    report(SilenceSceneController(core))

    core.loop.call_soon_threadsafe.assert_called_once()
