"""The SceneManager changes effects only through the VirtualManager."""

import asyncio
import inspect
import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import ledfx.scenes as scenes_module
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import Playlist, Scene, SceneVirtual, replace_model
from ledfx.effects import DummyEffect
from ledfx.errors import Conflict, NotFound, SafeMode
from ledfx.events import (
    PlaylistAdvancedEvent,
    SceneActivatedEvent,
)
from ledfx.ids import IdKind, is_id
from ledfx.playlists import PlaylistManager
from ledfx.scenes import SceneManager
from tests.test_utilities.virtuals_core import (
    add_virtual,
    cfg,
    enter_safe_mode,
    running_core,
)

RED = {"color": "#ff0000"}
BIRD = VirtualId("dj bird")
MIRROR = VirtualId("mirror")


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


@pytest.fixture
def scenes(ledfx: MagicMock) -> SceneManager:
    ledfx.scenes = SceneManager(ledfx)
    ledfx.config.scenes["refused"] = Scene.model_validate(
        {
            "name": "Refused",
            "virtuals": {
                "empty": {"type": "single_color", "config": RED},
                "dj bird": {"type": "single_color", "config": RED},
                "matrix": {"type": "rainbow", "config": {}},
            },
        }
    )
    ledfx.config.scenes["plain"] = Scene.model_validate(
        {
            "name": "Plain",
            "virtuals": {"dj bird": {"type": "single_color", "config": RED}},
        }
    )
    ledfx.config.scenes["stopper"] = Scene.model_validate(
        {"name": "Stopper", "virtuals": {"dj bird": {"action": "stop"}}}
    )
    return ledfx.scenes


def running(ledfx: MagicMock, virtual_id: str) -> str | None:
    effect = ledfx.virtuals.get_or_raise(VirtualId(virtual_id)).active_effect
    return effect.type if effect else None


def activated_events(ledfx: MagicMock) -> list[SceneActivatedEvent]:
    return [
        call.args[0]
        for call in ledfx.events.fire_event.call_args_list
        if isinstance(call.args[0], SceneActivatedEvent)
    ]


def test_a_refusing_virtual_leaks_nothing_and_the_scene_completes(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    before = len(ledfx.effects.values())

    assert scenes.activate("refused") is True

    assert running(ledfx, "dj bird") == "single_color"
    assert running(ledfx, "matrix") == "rainbow"
    assert running(ledfx, "empty") is None
    # Two effects run; the refused one was not left registered.
    assert len(ledfx.effects.values()) == before + 2
    assert [e.scene_id for e in activated_events(ledfx)] == ["refused"]
    ledfx.config_store.request_save.assert_called()


def test_strict_says_whether_every_virtual_was_set(
    ledfx: MagicMock, scenes: SceneManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The silence scene restores the lights when its scene can't be applied."""
    assert scenes.activate("plain", strict=True) is True
    assert scenes.activate("refused", strict=True) is False

    crash = MagicMock(side_effect=RuntimeError("no such luck"))
    monkeypatch.setattr(ledfx.virtuals, "set_effect", crash)
    assert scenes.activate("plain", strict=True) is False
    assert scenes.activate("plain") is True


def test_non_persisting_activation_does_not_change_saved_virtual_effects(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    virtual = ledfx.virtuals.get_or_raise(BIRD)
    entry = virtual.entry
    assert entry is not None
    saved_effect = entry.effect
    ledfx.config_store.request_save.reset_mock()

    assert scenes.activate("plain", save_config_after=False, persist=False)

    assert entry.effect == saved_effect
    ledfx.config_store.request_save.assert_not_called()


async def test_safe_mode_refuses_the_whole_call_and_changes_nothing(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    scenes.activate("plain")
    enter_safe_mode(ledfx)
    ledfx.events.fire_event.reset_mock()
    entry = ledfx.virtuals.get_or_raise(BIRD).entry
    assert entry is not None
    stored = entry.effect

    for call in (
        lambda: scenes.activate("refused"),
        lambda: scenes.deactivate("plain"),
        lambda: scenes.create(Scene(name="New")),
        lambda: scenes.replace("plain", Scene(name="New")),
        lambda: scenes.rename("plain", "New"),
    ):
        with pytest.raises(SafeMode):
            call()
    with pytest.raises(SafeMode):
        await scenes.destroy("plain")

    assert running(ledfx, "dj bird") == "single_color"
    assert running(ledfx, "matrix") is None
    assert entry.effect == stored
    assert ledfx.config.scenes["plain"].name == "Plain"
    assert "new" not in ledfx.config.scenes
    assert activated_events(ledfx) == []


def test_create_stores_a_scene_under_a_new_id(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    scene_id = scenes.create(Scene(name="Plain!"))
    assert is_id(IdKind.SCENE, scene_id)
    assert ledfx.config.scenes[scene_id].name == "Plain!"
    assert ledfx.config.scenes["plain"].name == "Plain"
    ledfx.config_store.request_save.assert_called_once()


def test_a_removed_virtual_leaves_every_scene(ledfx: MagicMock) -> None:
    ledfx.scenes = SceneManager(ledfx)
    stop = {"action": "stop"}
    ledfx.config.scenes["both"] = Scene.model_validate(
        {"name": "Both", "virtuals": {"dj bird": stop, "matrix": stop}}
    )
    ledfx.config.scenes["bird"] = Scene.model_validate(
        {"name": "Bird", "virtuals": {"dj bird": stop}}
    )
    ledfx.config.scenes["other"] = Scene.model_validate(
        {"name": "Other", "virtuals": {"matrix": stop}}
    )

    ledfx.virtuals.remove(BIRD)

    assert list(ledfx.config.scenes["both"].virtuals) == ["matrix"]
    assert list(ledfx.config.scenes["bird"].virtuals) == []
    assert list(ledfx.config.scenes["other"].virtuals) == ["matrix"]
    ledfx.config_store.request_save.assert_called_once()


def test_ids_lists_every_scene_in_stored_order(scenes: SceneManager) -> None:
    assert scenes.ids() == ["refused", "plain", "stopper"]


def test_replace_and_rename_change_only_that_scene(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    scenes.replace("plain", Scene(name="Other", scene_tags="x"))
    scenes.rename("stopper", "Halt")
    assert ledfx.config.scenes["plain"] == Scene(name="Other", scene_tags="x")
    assert ledfx.config.scenes["stopper"].name == "Halt"
    assert ledfx.config.scenes["stopper"].virtuals == {
        "dj bird": SceneVirtual(action="stop")
    }
    assert ledfx.config_store.request_save.call_count == 2


def test_rename_keeps_the_fields_only_the_old_ui_uses(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    """scene_midiactivate holds the key of a MIDI controller that starts the
    scene: LedFx itself is to read it one day."""
    stored = ledfx.config.scenes["plain"]
    stored.scene_midiactivate = "LPX MIDI Note: C4 buttonNumber: 60"
    stored.scene_puturl = "http://example.invalid/hook"
    stored.scene_payload = "{}"
    before = stored.model_copy(deep=True)

    scenes.rename("plain", "Renamed")

    before.name = "Renamed"
    assert ledfx.config.scenes["plain"] == before


def test_replace_and_rename_refuse_an_unknown_scene(scenes: SceneManager) -> None:
    with pytest.raises(NotFound):
        scenes.replace("nothere", Scene(name="X"))
    with pytest.raises(NotFound):
        scenes.rename("nothere", "X")


def test_a_snapshot_holds_what_each_virtual_runs(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    scenes.activate("plain")
    # A copy or span transition puts a placeholder in as the active effect:
    # it has no type or config to keep.
    matrix = ledfx.virtuals.get_or_raise(VirtualId("matrix"))
    matrix._active_effect = DummyEffect(matrix.pixel_count)

    snapshot = scenes.snapshot_virtuals()

    assert list(snapshot) == ["dj bird", "mirror", "empty", "matrix"]
    bird = snapshot["dj bird"]
    assert bird.type == "single_color"
    assert bird.config is not None
    assert bird.config["color"] == "#ff0000"
    assert snapshot["mirror"] == SceneVirtual()
    assert snapshot["matrix"] == SceneVirtual()
    matrix._active_effect = None


def test_a_stop_scene_is_not_active_while_the_virtual_shows_its_effect(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    scenes.activate("plain")

    assert scenes.is_active("stopper") is False


def test_a_stop_scene_is_active_when_the_virtual_is_switched_off(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    scenes.activate("plain")
    ledfx.virtuals.set_active(BIRD, False)

    # Switching off keeps the effect, for the next switching on.
    assert running(ledfx, BIRD) == "single_color"
    assert scenes.is_active("stopper") is True

    ledfx.virtuals.set_active(BIRD, True)
    assert scenes.is_active("stopper") is False


def test_a_stop_scene_is_active_as_soon_as_it_starts(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    scenes.activate("plain")
    scenes.activate("stopper")

    # The effect is still fading out: a placeholder stands in for it.
    bird = ledfx.virtuals.get_or_raise(BIRD)
    assert isinstance(bird.active_effect, DummyEffect)
    assert scenes.is_active("stopper") is True


def test_pausing_everything_does_not_make_a_stop_scene_active(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    scenes.activate("plain")
    ledfx.virtuals.set_paused(True)

    assert scenes.is_active("stopper") is False
    assert scenes.is_active("plain") is True


def test_a_scene_is_not_active_once_its_virtual_is_switched_off(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    """The virtual keeps the scene's effect then, but does not show it."""
    scenes.activate("plain")
    ledfx.virtuals.set_active(BIRD, False)

    assert running(ledfx, BIRD) == "single_color"
    assert scenes.is_active("plain") is False

    ledfx.virtuals.set_active(BIRD, True)
    assert scenes.is_active("plain") is True


@pytest.fixture
def scene_for_two(ledfx: MagicMock, scenes: SceneManager) -> str:
    """A started scene for two virtuals that share pixels: they can't both be
    on, so the second one switched the first one off."""
    rainbow = SceneVirtual(type="rainbow", config={})
    ledfx.config.scenes["both"] = Scene(
        name="Both", virtuals={BIRD: rainbow, MIRROR: rainbow}
    )
    scenes.activate("both")
    assert ledfx.virtuals.get_or_raise(BIRD).active is False
    assert ledfx.virtuals.get_or_raise(MIRROR).active is True
    return "both"


def test_a_scene_for_two_virtuals_that_share_pixels_is_active(
    scenes: SceneManager, scene_for_two: str
) -> None:
    assert scenes.is_active(scene_for_two) is True


def test_a_scene_for_two_virtuals_is_not_active_with_both_switched_off(
    ledfx: MagicMock, scenes: SceneManager, scene_for_two: str
) -> None:
    ledfx.virtuals.set_active(MIRROR, False)

    assert scenes.is_active(scene_for_two) is False


def test_a_scene_is_not_active_with_the_virtual_it_leaves_off_on_instead(
    ledfx: MagicMock, scenes: SceneManager, scene_for_two: str
) -> None:
    """The scene starts bird and then mirror, which takes bird's pixels."""
    ledfx.virtuals.set_active(BIRD, True)

    assert ledfx.virtuals.get_or_raise(MIRROR).active is False
    assert scenes.is_active(scene_for_two) is False


def test_a_scene_is_active_when_its_last_virtual_takes_over_from_two_others(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    """head pauses for all, and all for tail. Then nothing runs on head's
    pixels, but that is what the scene does."""
    for virtual_id, first, last in (("head", 0, 9), ("all", 0, 49), ("tail", 40, 49)):
        add_virtual(ledfx, virtual_id, virtual_id, [["strip", first, last, False]])
    rainbow = SceneVirtual(type="rainbow", config={})
    three = [VirtualId(virtual_id) for virtual_id in ("head", "all", "tail")]
    ledfx.config.scenes["three"] = Scene(
        name="Three", virtuals=dict.fromkeys(three, rainbow)
    )
    scenes.activate("three")

    on = [ledfx.virtuals.get_or_raise(virtual_id).active for virtual_id in three]
    assert on == [False, False, True]
    assert scenes.is_active("three") is True

    ledfx.virtuals.set_active(three[2], False)
    assert scenes.is_active("three") is False


def test_a_scene_is_not_active_with_a_virtual_on_that_it_leaves_off(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    """middle pauses for all, and all for tail. middle can run beside tail, so
    switching it on again leaves tail on, but the scene does not start so."""
    for virtual_id, first, last in (
        ("middle", 10, 19),
        ("all", 0, 49),
        ("tail", 40, 49),
    ):
        add_virtual(ledfx, virtual_id, virtual_id, [["strip", first, last, False]])
    rainbow = SceneVirtual(type="rainbow", config={})
    middle, all_pixels, tail = (
        VirtualId(virtual_id) for virtual_id in ("middle", "all", "tail")
    )
    ledfx.config.scenes["three"] = Scene(
        name="Three",
        virtuals={middle: rainbow, all_pixels: rainbow, tail: rainbow},
    )
    scenes.activate("three")
    assert scenes.is_active("three") is True

    ledfx.virtuals.set_active(middle, True)
    assert ledfx.virtuals.get_or_raise(tail).active is True
    assert scenes.is_active("three") is False


def test_a_scene_leaves_a_devices_own_virtual_off_for_another_on_it(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    """A device shows its own virtual or others, never both, also where they
    share no pixels."""
    own, other = VirtualId("own"), VirtualId("other")
    add_virtual(ledfx, own, "Own", [["strip", 0, 9, False]], is_device="strip")
    add_virtual(ledfx, other, "Other", [["strip", 40, 49, False]])
    rainbow = SceneVirtual(type="rainbow", config={})
    ledfx.config.scenes["beside"] = Scene(
        name="Beside", virtuals={own: rainbow, other: rainbow}
    )
    scenes.activate("beside")

    assert ledfx.virtuals.get_or_raise(own).active is False
    assert scenes.is_active("beside") is True


def test_a_scene_leaves_a_virtual_off_that_shares_one_pixel_with_the_next(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    left, right = VirtualId("left"), VirtualId("right")
    add_virtual(ledfx, left, "Left", [["strip", 0, 20, False]])
    add_virtual(ledfx, right, "Right", [["strip", 20, 40, False]])
    rainbow = SceneVirtual(type="rainbow", config={})
    ledfx.config.scenes["left first"] = Scene(
        name="Left first", virtuals={left: rainbow, right: rainbow}
    )
    ledfx.config.scenes["right first"] = Scene(
        name="Right first", virtuals={right: rainbow, left: rainbow}
    )

    scenes.activate("left first")
    assert ledfx.virtuals.get_or_raise(left).active is False
    assert scenes.is_active("left first") is True
    assert scenes.is_active("right first") is False

    scenes.activate("right first")
    assert ledfx.virtuals.get_or_raise(right).active is False
    assert scenes.is_active("right first") is True
    assert scenes.is_active("left first") is False


def test_active_ids_looks_at_the_pixels_once_for_all_scenes(
    ledfx: MagicMock,
    scenes: SceneManager,
    scene_for_two: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Comparing every light with every other for each scene held up the loop."""
    ledfx.config.scenes["same"] = ledfx.config.scenes[scene_for_two]
    paused_by = MagicMock(wraps=ledfx.virtuals.paused_by)
    monkeypatch.setattr(ledfx.virtuals, "paused_by", paused_by)

    assert scenes.active_ids() == {scene_for_two, "same", "stopper"}
    paused_by.assert_called_once_with()


def test_active_ids_does_not_look_at_the_pixels_for_scenes_with_other_effects(
    ledfx: MagicMock, scenes: SceneManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    paused_by = MagicMock()
    monkeypatch.setattr(ledfx.virtuals, "paused_by", paused_by)

    assert scenes.active_ids() == {"stopper"}
    paused_by.assert_not_called()


def test_a_black_scene_is_not_active_once_its_virtual_is_switched_off(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    ledfx.config.scenes["black"] = Scene(
        name="Black", virtuals={BIRD: SceneVirtual(action="forceblack")}
    )
    scenes.activate("black")
    assert scenes.is_active("black") is True

    ledfx.virtuals.set_active(BIRD, False)
    assert scenes.is_active("black") is False


@pytest.mark.parametrize("mirror_entry", [None, SceneVirtual(action="ignore")])
def test_a_scene_is_not_active_while_a_virtual_it_does_not_start_has_its_pixels(
    ledfx: MagicMock, scenes: SceneManager, mirror_entry: SceneVirtual | None
) -> None:
    if mirror_entry is not None:
        ledfx.config.scenes["plain"].virtuals[MIRROR] = mirror_entry
    scenes.activate("plain")
    assert scenes.is_active("plain") is True

    ledfx.virtuals.set_effect(MIRROR, "rainbow", cfg({}))

    assert ledfx.virtuals.get_or_raise(BIRD).active is False
    assert scenes.is_active("plain") is False


def test_stop_and_deactivate_clear_the_stored_effect(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    entry = ledfx.virtuals.get_or_raise(BIRD).entry
    assert entry is not None

    scenes.activate("plain")
    assert entry.effect is not None
    scenes.activate("stopper")
    assert entry.effect is None

    scenes.activate("plain")
    assert entry.effect is not None
    scenes.deactivate("plain")
    assert entry.effect is None
    # The history keeps the type for the next start.
    assert "single_color" in entry.effects


@pytest.mark.parametrize(
    "ignored", [{"action": "ignore"}, {}, {"action": "not-an-action"}]
)
def test_deactivate_leaves_a_light_alone_that_the_scene_does_not_set(
    ledfx: MagicMock, scenes: SceneManager, ignored: dict[str, str]
) -> None:
    ledfx.config.scenes["leaves"] = Scene.model_validate(
        {"name": "Leaves", "virtuals": {BIRD: ignored}}
    )
    scenes.activate("plain")
    running = ledfx.virtuals.get_or_raise(BIRD).active_effect

    scenes.deactivate("leaves")

    assert ledfx.virtuals.get_or_raise(BIRD).active_effect is running


def test_scenes_only_use_the_manager(
    ledfx: MagicMock, scenes: SceneManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_effect = MagicMock(wraps=ledfx.virtuals.set_effect)
    clear_effect = MagicMock(wraps=ledfx.virtuals.clear_effect)
    monkeypatch.setattr(ledfx.virtuals, "set_effect", set_effect)
    monkeypatch.setattr(ledfx.virtuals, "clear_effect", clear_effect)

    scenes.activate("plain")
    scenes.activate("stopper")
    scenes.activate("plain")
    scenes.deactivate("plain")

    assert [c.args[:2] for c in set_effect.call_args_list] == [
        (BIRD, "single_color"),
        (BIRD, "single_color"),
    ]
    assert [c.args for c in clear_effect.call_args_list] == [(BIRD,)] * 2
    assert all(
        c.kwargs == {"parts": {}, "fallback": None, "store": True}
        for c in set_effect.call_args_list
    )


def test_scenes_source_has_no_direct_effect_calls() -> None:
    source = inspect.getsource(scenes_module)
    assert "effects.create(" not in source
    assert "update_effect_config" not in source
    # Only the manager's own methods may start or stop an effect.
    assert source.count(".set_effect(") == source.count("virtuals.set_effect(")
    assert source.count(".clear_effect(") == source.count("virtuals.clear_effect(")


def playlist_core(
    ledfx: MagicMock, scenes: SceneManager, tmp_path: Path
) -> SimpleNamespace:
    ledfx.config.playlists = dict[str, Playlist]()
    return SimpleNamespace(
        config=ledfx.config,
        config_dir=str(tmp_path),
        config_store=ledfx.config_store,
        events=ledfx.events,
        scenes=scenes,
        virtuals=ledfx.virtuals,
    )


async def run_one_item(
    core: SimpleNamespace, after_start: Callable[[], None] = lambda: None
) -> list[PlaylistAdvancedEvent]:
    manager = PlaylistManager(core)
    playlist = await manager.create_or_replace(
        {
            "name": "P1",
            "items": [{"scene_id": "refused", "duration_ms": 600}],
        }
    )
    assert await manager.start(playlist["id"])
    # start() only schedules the runner, so this runs before the first step.
    after_start()
    # The first step is applied before its event fires.
    async with asyncio.timeout(5):
        while not advanced_events(core):
            await asyncio.sleep(0.01)
    await manager.stop()
    return advanced_events(core)


def advanced_events(core: SimpleNamespace) -> list[PlaylistAdvancedEvent]:
    return [
        call.args[0]
        for call in core.events.fire_event.call_args_list
        if isinstance(call.args[0], PlaylistAdvancedEvent)
    ]


async def test_playlists_advance_when_a_scene_partly_fails(
    ledfx: MagicMock, scenes: SceneManager, tmp_path: Path
) -> None:
    advanced = await run_one_item(playlist_core(ledfx, scenes, tmp_path))

    assert len(advanced) == 1
    assert running(ledfx, "dj bird") == "single_color"
    assert running(ledfx, "matrix") == "rainbow"


async def test_playlists_skip_quietly_in_safe_mode(
    ledfx: MagicMock,
    scenes: SceneManager,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Safe mode can begin while a playlist runs (a failed save's backup);
    # starting one in safe mode is refused (see the next test).
    core = playlist_core(ledfx, scenes, tmp_path)
    with caplog.at_level(logging.DEBUG, logger="ledfx.playlists"):
        advanced = await run_one_item(core, lambda: enter_safe_mode(ledfx))

    assert len(advanced) == 1
    assert running(ledfx, "dj bird") is None
    quiet = [r for r in caplog.records if r.name == "ledfx.playlists"]
    assert quiet
    assert all(r.levelno == logging.DEBUG for r in quiet)
    assert "safe mode" in quiet[0].getMessage()


def test_the_log_names_the_scene_and_the_virtual(
    ledfx: MagicMock, scenes: SceneManager, caplog: pytest.LogCaptureFixture
) -> None:
    bird = ledfx.virtuals.get_or_raise(BIRD)
    ledfx.virtuals.set_config(BIRD, replace_model(bird.config, name="Dance floor"))
    ledfx.config.scenes["odd"] = Scene.model_validate(
        {"name": "Odd one", "virtuals": {"dj bird": {"type": "single_color"}}}
    )
    with caplog.at_level(logging.WARNING, logger="ledfx.scenes"):
        scenes.activate("odd")
    [refused] = caplog.messages
    assert refused == (
        "Scene Odd one (odd): virtual Dance floor (dj bird) refused its entry: "
        "The scene has neither settings nor a preset for this light."
    )
    caplog.clear()
    ledfx.config.scenes["odd"].virtuals["dj bird"] = SceneVirtual(type="gone")
    with caplog.at_level(logging.WARNING, logger="ledfx.scenes"):
        scenes.activate("odd")
    [refused] = caplog.messages
    assert refused.startswith(
        "Scene Odd one (odd): virtual Dance floor (dj bird) refused its entry: "
    )
    assert "gone" in refused


def test_a_scene_that_is_gone_is_no_fault_of_ledfx(
    scenes: SceneManager, caplog: pytest.LogCaptureFixture
) -> None:
    """A client can ask for any scene: an error would send a crash report."""
    with caplog.at_level(logging.WARNING, logger="ledfx.scenes"):
        assert not scenes.activate("ghost")
        assert not scenes.deactivate("ghost")
    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [
        (logging.WARNING, "No scene found with id: ghost")
    ] * 2


def test_the_log_shows_only_the_id_of_what_is_gone(
    ledfx: MagicMock, scenes: SceneManager, tmp_path: Path
) -> None:
    playlists = PlaylistManager(playlist_core(ledfx, scenes, tmp_path))
    assert ledfx.virtuals.log_name("ghost") == "ghost"
    assert scenes.log_name("ghost") == "ghost"
    assert playlists.log_name("ghost") == "ghost"


async def test_playlist_start_is_refused_in_safe_mode(
    ledfx: MagicMock, scenes: SceneManager, tmp_path: Path
) -> None:
    core = playlist_core(ledfx, scenes, tmp_path)
    manager = PlaylistManager(core)
    playlist = await manager.create_or_replace(
        {"name": "P1", "items": [{"scene_id": "plain"}]}
    )
    enter_safe_mode(ledfx)
    with pytest.raises(SafeMode):
        await manager.start(playlist["id"])
    assert (await manager.get_state())["active_playlist"] is None
    assert not advanced_events(core)


def test_activate_in_is_refused_up_front_in_safe_mode(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    enter_safe_mode(ledfx)
    with pytest.raises(SafeMode):
        scenes.activate_in("plain", 5)
    ledfx.loop.call_later.assert_not_called()


def test_the_final_save_follows_the_event_and_is_optional(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    order: list[str] = []

    def save() -> None:
        order.append("save")

    def fire(event: object) -> None:
        order.append("event" if isinstance(event, SceneActivatedEvent) else "other")

    ledfx.config_store.request_save.side_effect = save
    ledfx.events.fire_event.side_effect = fire

    scenes.activate("plain")
    assert order[-2:] == ["event", "save"]

    order.clear()
    scenes.activate("stopper", save_config_after=False)
    # The manager's own saves come before the event; none follow it.
    assert order[-1] == "event"


@pytest.mark.parametrize(
    "entry",
    [
        {"type": "nosuchtype", "config": {}},
        {"type": "nosuchtype", "preset": "x"},
    ],
)
def test_an_unknown_effect_type_is_skipped(
    ledfx: MagicMock,
    scenes: SceneManager,
    caplog: pytest.LogCaptureFixture,
    entry: dict[str, object],
) -> None:
    ledfx.config.scenes["odd"] = Scene.model_validate(
        {
            "name": "Odd",
            "virtuals": {
                "mirror": entry,
                "dj bird": {"type": "single_color", "config": RED},
            },
        }
    )
    with caplog.at_level(logging.WARNING, logger="ledfx.scenes"):
        assert scenes.activate("odd") is True

    assert running(ledfx, "mirror") is None
    assert running(ledfx, "dj bird") == "single_color"
    # One warning, no traceback.
    assert [(r.levelno, r.exc_info) for r in caplog.records] == [
        (logging.WARNING, None)
    ]
    assert "Unknown effect type: nosuchtype" in caplog.text
    assert [e.scene_id for e in activated_events(ledfx)] == ["odd"]


def test_a_config_the_model_refuses_is_skipped(
    ledfx: MagicMock, scenes: SceneManager, caplog: pytest.LogCaptureFixture
) -> None:
    before = len(ledfx.effects.values())
    ledfx.config.scenes["odd"] = Scene.model_validate(
        {
            "name": "Odd",
            "virtuals": {
                "matrix": {"type": "rainbow", "config": {"speed": "x"}},
                "dj bird": {"type": "single_color", "config": RED},
            },
        }
    )
    with caplog.at_level(logging.WARNING, logger="ledfx.scenes"):
        assert scenes.activate("odd") is True

    assert running(ledfx, "matrix") is None
    assert running(ledfx, "dj bird") == "single_color"
    assert "speed" in caplog.text
    assert len(ledfx.effects.values()) == before + 1


def test_deactivate_warns_for_a_refusal_like_activate(
    ledfx: MagicMock,
    scenes: SceneManager,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(
        ledfx.virtuals, "clear_effect", MagicMock(side_effect=Conflict("busy"))
    )
    with caplog.at_level(logging.WARNING, logger="ledfx.scenes"):
        assert scenes.deactivate("plain") is True

    assert [r.levelno for r in caplog.records] == [logging.WARNING]
    assert "busy" in caplog.text


async def test_a_playlist_step_that_fails_is_logged_with_its_traceback(
    ledfx: MagicMock,
    scenes: SceneManager,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(scenes, "activate", MagicMock(side_effect=RuntimeError("boom")))
    with caplog.at_level(logging.ERROR, logger="ledfx.playlists"):
        advanced = await run_one_item(playlist_core(ledfx, scenes, tmp_path))

    # The playlist keeps running.
    assert len(advanced) == 1
    assert [r.exc_info is not None for r in caplog.records] == [True]


def test_applying_a_missing_preset_warns_and_starts_the_defaults(
    ledfx: MagicMock, scenes: SceneManager, caplog: pytest.LogCaptureFixture
) -> None:
    ledfx.config.scenes["gone"] = Scene.model_validate(
        {
            "name": "Gone",
            "virtuals": {"dj bird": {"type": "rainbow", "preset": "gone"}},
        }
    )

    with caplog.at_level(logging.WARNING, logger="ledfx.scenes"):
        scenes.activate("gone")

    assert running(ledfx, "dj bird") == "rainbow"
    assert [record.getMessage() for record in caplog.records] == [
        "Preset 'gone' not found for effect 'rainbow', falling back to reset preset"
    ]
