"""The VirtualManager: CRUD, safe mode and mutators that never await."""

import inspect
from collections.abc import Callable, Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import DeviceId, VirtualId
from ledfx.configuration.models import (
    ApplyConfigResult,
    GlobalEffectUpdate,
    Highlight,
    OneshotParams,
    Segment,
    SetEffectAllResult,
    VirtualConfig,
    VirtualEntry,
    replace_model,
)
from ledfx.drawing import Drawn
from ledfx.effects import DummyEffect, Effect
from ledfx.effects.audio import AudioInputSource
from ledfx.effects.rainbow import RainbowEffect
from ledfx.errors import Conflict, Invalid, NotFound, SafeMode
from ledfx.events import GlobalPauseEvent, VirtualConfigUpdateEvent
from ledfx.ids import IdKind, is_id
from ledfx.virtuals import (
    MAX_ONESHOTS_PER_VIRTUAL,
    EffectRejected,
    Virtual,
    VirtualChanges,
    VirtualManager,
    repaired_config,
    restarts_effect,
)
from tests.test_utilities.logged import logged
from tests.test_utilities.sentences import key_of, refused_with
from tests.test_utilities.virtuals_core import (
    add_virtual,
    cfg,
    enter_safe_mode,
    entry_ids,
    flashes,
    reload_virtual,
    running_core,
    saves_and_removals,
    temporary_effects_of,
)

MATRIX = VirtualId("matrix")
EMPTY = VirtualId("empty")
GHOST = VirtualId("ghost")

BIRD = VirtualId("dj bird")


# Every manager method that changes state. None may be a coroutine: the
# change and its save must happen with no await in between.
MUTATORS: tuple[str, ...] = (
    "add",
    "duplicate",
    "set_segments",
    "set_config",
    "set_active",
    "patch",
    "remove",
    "remove_device",
    "set_paused",
    "set_effect",
    "patch_effect",
    "randomize_effect",
    "reset_effect",
    "clear_effect",
    "delete_effect_history",
    "fire_fallback",
    "clear_all_effects",
    "apply_global_config",
    "set_effect_all",
    "oneshot",
    "clear_oneshots",
    "force_color",
    "set_calibration",
    "set_highlight",
    "copy_effect",
)


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def test_an_audio_effect_opens_no_audio_device(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The fake core's audio source is a stub. A real one opens a PortAudio
    stream shared by every test and closed 5 s after its last effect ends,
    and reopening it saves the config: a later test's result would hang on
    how long ago an audio effect last ran."""
    opened: list[AudioInputSource] = []

    def activate(source: AudioInputSource) -> None:
        opened.append(source)

    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", False)
    monkeypatch.setattr(AudioInputSource, "activate", activate)

    ledfx.virtuals.set_effect(BIRD, "scroll", None)

    assert ledfx.virtuals.get_or_raise(BIRD).active_effect.type == "scroll"
    assert opened == []


@pytest.mark.parametrize("name", MUTATORS)
def test_mutators_are_plain_functions(name: str) -> None:
    assert not inspect.iscoroutinefunction(getattr(VirtualManager, name))


def test_get_or_raise(ledfx: MagicMock) -> None:
    assert ledfx.virtuals.get_or_raise(BIRD).id == "dj bird"
    with refused_with(NotFound, "light_not_found"):
        ledfx.virtuals.get_or_raise(VirtualId("nope"))


def test_add_stores_saves_and_fires(ledfx: MagicMock) -> None:
    virtual = ledfx.virtuals.add(VirtualConfig(name="Küche"))
    assert is_id(IdKind.VIRTUAL, virtual.id)
    assert entry_ids(ledfx)[-1] == virtual.id
    assert ledfx.config.virtuals[-1].config is virtual.config
    ledfx.config_store.request_save.assert_called()
    event = ledfx.events.fire_event.call_args.args[0]
    assert isinstance(event, VirtualConfigUpdateEvent)
    assert event.virtual_id == virtual.id


def test_add_with_segments_stores_them(ledfx: MagicMock) -> None:
    segments = [Segment("strip", 0, 9, True), Segment("matrix", 8, 15, False)]
    virtual = ledfx.virtuals.add(VirtualConfig(name="Shelf"), segments)
    assert virtual.pixel_count == 18
    assert virtual.segments == [["strip", 0, 9, True], ["matrix", 8, 15, False]]
    assert ledfx.config.virtuals[-1].id == virtual.id
    assert ledfx.config.virtuals[-1].segments == virtual.segments
    assert virtual.active is False
    # An effect fits the new pixels at once.
    ledfx.virtuals.set_effect(virtual.id, "rainbow", None)
    assert virtual.active_effect.pixel_count == 18


def test_a_virtual_whose_segments_fail_is_not_added(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Something the check does not foresee: no half-made virtual stays."""

    def fail(_virtual: Virtual) -> None:
        raise RuntimeError("no remap")

    monkeypatch.setattr(Virtual, "_compile_device_remap", fail)
    ledfx.events.fire_event.reset_mock()
    before = entry_ids(ledfx)
    with pytest.raises(RuntimeError, match="no remap"):
        ledfx.virtuals.add(VirtualConfig(name="Shelf"), [Segment("strip", 0, 9, False)])
    assert entry_ids(ledfx) == before
    assert ledfx.virtuals.get(VirtualId("shelf")) is None
    ledfx.config_store.request_save.assert_not_called()
    ledfx.events.fire_event.assert_not_called()


def test_two_virtuals_never_share_an_id(ledfx: MagicMock) -> None:
    with pytest.raises(ValueError):
        ledfx.virtuals.create(id=BIRD, config={"name": "Second"}, ledfx=ledfx)
    stored = VirtualEntry.model_validate({"id": BIRD, "config": {"name": "Second"}})
    ledfx.virtuals.create_from_config([stored])
    assert ledfx.virtuals.get_or_raise(BIRD).name == "dj bird"


def test_patch_config_segments_and_active(ledfx: MagicMock) -> None:
    virtual = ledfx.virtuals.patch(
        BIRD,
        VirtualChanges(
            config=VirtualConfig(name="Bird", max_brightness=0.5),
            segments=[Segment("strip", 0, 24, False)],
            active=False,
        ),
    )
    assert virtual.config.max_brightness == 0.5
    assert virtual.name == "Bird"
    entry = virtual.entry
    assert entry is not None
    assert entry.config is virtual.config
    assert entry.segments == [["strip", 0, 24, False]]
    assert entry.active is False
    ledfx.config_store.request_save.assert_called_once()


@pytest.mark.parametrize(
    ("segment", "field"),
    [
        (Segment("nope", 0, 9, False), "device_id"),
        (Segment("strip", 0, 50, False), "end"),
        (Segment("strip", 50, 60, False), "start"),
        (Segment("strip", -1, 9, False), "start"),
        (Segment("strip", 9, 0, False), "start"),
    ],
)
def test_set_segments_refuses_bad_segments_and_changes_nothing(
    ledfx: MagicMock, segment: Segment, field: str
) -> None:
    with pytest.raises(Invalid) as caught:
        ledfx.virtuals.set_segments(BIRD, [Segment("strip", 0, 9, False), segment])
    assert caught.value.loc == ("body", "segments", 1, field)
    virtual = ledfx.virtuals.get_or_raise(BIRD)
    assert virtual.segments == [["strip", 0, 49, False]]
    ledfx.config_store.request_save.assert_not_called()


def test_set_segments_accepts_a_gap_segment_beyond_any_range(ledfx: MagicMock) -> None:
    virtual = ledfx.virtuals.set_segments(BIRD, [Segment("gap", 0, 500, False)])
    assert virtual.segments == [["gap", 0, 500, False]]


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"frequency_min": 900, "frequency_max": 100}, "frequency_min"),
        ({"frequency_min": 500, "frequency_max": 500}, "frequency_min"),
        ({"rows": 1, "rotate": 2}, "rotate"),
    ],
)
def test_set_config_refuses_what_it_would_repair(
    ledfx: MagicMock, changes: dict[str, int], field: str
) -> None:
    before = ledfx.virtuals.get_or_raise(BIRD).config
    with pytest.raises(Invalid) as caught:
        ledfx.virtuals.set_config(BIRD, replace_model(before, **changes))
    assert caught.value.loc == ("body", "config", field)
    assert ledfx.virtuals.get_or_raise(BIRD).config == before
    ledfx.config_store.request_save.assert_not_called()


def _store_unchecked(virtual: Virtual, **changes: object) -> None:
    """Put a config in the virtual and its entry as an old file or v1 left it."""
    virtual._config = replace_model(virtual.config, **changes)
    assert virtual.entry is not None
    virtual.entry.config = virtual._config


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"frequency_min": 900, "frequency_max": 100}, "frequency_min"),
        ({"frequency_min": 500, "frequency_max": 500}, "frequency_min"),
        ({"rows": 1, "rotate": 2}, "rotate"),
    ],
)
def test_add_refuses_what_it_would_repair(
    ledfx: MagicMock, changes: dict[str, int], field: str
) -> None:
    before = entry_ids(ledfx)
    with pytest.raises(Invalid) as caught:
        ledfx.virtuals.add(replace_model(VirtualConfig(name="Bad"), **changes))
    assert caught.value.loc == ("body", "config", field)
    assert entry_ids(ledfx) == before
    assert ledfx.virtuals.get(VirtualId("bad")) is None
    ledfx.config_store.request_save.assert_not_called()


def test_a_config_check_looks_only_at_what_changes(ledfx: MagicMock) -> None:
    """v1 can store rows 1 with rotate 2; a change to something else keeps it."""
    virtual = ledfx.virtuals.add(VirtualConfig(name="R"))
    _store_unchecked(virtual, rows=1, rotate=2)
    stored = virtual.config
    changed = ledfx.virtuals.set_config(
        virtual.id, replace_model(stored, max_brightness=0.5)
    )
    assert (changed.config.rows, changed.config.rotate) == (1, 2)
    with pytest.raises(Invalid) as caught:
        ledfx.virtuals.set_config(virtual.id, replace_model(changed.config, rotate=3))
    assert caught.value.loc == ("body", "config", "rotate")
    two_rows = ledfx.virtuals.add(VirtualConfig(name="S", rows=2, rotate=2))
    with pytest.raises(Invalid):
        ledfx.virtuals.set_config(two_rows.id, replace_model(two_rows.config, rows=1))


def test_repaired_config_fixes_the_range_and_the_rotate() -> None:
    config = replace_model(
        VirtualConfig(name="Old"),
        frequency_min=900,
        frequency_max=100,
        rows=1,
        rotate=2,
    )
    fixed = repaired_config(config)
    assert (fixed.frequency_min, fixed.frequency_max, fixed.rotate) == (100, 900, 0)
    assert repaired_config(fixed) == fixed


def test_a_stored_config_is_still_repaired_on_load(ledfx: MagicMock) -> None:
    config = VirtualConfig(name="Old", frequency_min=900, frequency_max=100)
    virtual = ledfx.virtuals.create(
        id="old", config=config, ledfx=ledfx, is_device=False
    )
    assert (virtual.config.frequency_min, virtual.config.frequency_max) == (100, 900)


def test_set_active_without_segments_is_a_conflict(ledfx: MagicMock) -> None:
    with refused_with(Conflict, "light_without_segments"):
        ledfx.virtuals.set_active(EMPTY, True)
    ledfx.config_store.request_save.assert_not_called()


def test_remove_drops_the_entry_then_announces_the_removal(
    ledfx: MagicMock,
) -> None:
    """One save, before any listener hears of the removal."""
    record = saves_and_removals(ledfx)
    ledfx.virtuals.remove(BIRD)
    assert ledfx.virtuals.get(BIRD) is None
    assert "dj bird" not in entry_ids(ledfx)
    assert record == ["save", "removed dj bird"]


def test_remove_device_virtual_removes_its_device(ledfx: MagicMock) -> None:
    ledfx.virtuals.remove(MATRIX)
    assert ledfx.devices.get("matrix") is None
    assert "matrix" not in entry_ids(ledfx)


def test_set_paused_is_runtime_only(ledfx: MagicMock) -> None:
    enter_safe_mode(ledfx)  # allowed: nothing is saved
    assert ledfx.virtuals.set_paused(True) is True
    assert ledfx.virtuals.paused is True
    assert all(v._paused for v in ledfx.virtuals.values())
    event = ledfx.events.fire_event.call_args.args[0]
    assert isinstance(event, GlobalPauseEvent)
    ledfx.config_store.request_save.assert_not_called()


# In safe mode a change raises SafeMode and changes nothing.
CRUD_CHANGES: dict[str, Callable[[VirtualManager], object]] = {
    "add": lambda v: v.add(VirtualConfig(name="New")),
    "set-config": lambda v: v.set_config(BIRD, VirtualConfig(name="Renamed")),
    "set-segments": lambda v: v.set_segments(BIRD, [Segment("strip", 0, 9, False)]),
    "set-active": lambda v: v.set_active(BIRD, False),
    "patch": lambda v: v.patch(BIRD, VirtualChanges(active=False)),
    "remove": lambda v: v.remove(BIRD),
    "remove-device": lambda v: v.remove_device(DeviceId("strip")),
}


@pytest.mark.parametrize("call", list(CRUD_CHANGES.values()), ids=list(CRUD_CHANGES))
def test_safe_mode_refuses_and_changes_nothing(
    ledfx: MagicMock, call: Callable[[VirtualManager], object]
) -> None:
    enter_safe_mode(ledfx)
    before = ledfx.config.model_dump()
    virtual = ledfx.virtuals.get_or_raise(BIRD)
    ids = list(ledfx.virtuals._virtuals)
    with pytest.raises(SafeMode):
        call(ledfx.virtuals)
    assert ledfx.config.model_dump() == before
    assert list(ledfx.virtuals._virtuals) == ids
    assert virtual.name == "dj bird"
    assert virtual.segments == [["strip", 0, 49, False]]
    ledfx.config_store.request_save.assert_not_called()


def _running(ledfx: MagicMock, virtual_id: str = "dj bird") -> str:
    virtual = ledfx.virtuals.get_or_raise(VirtualId(virtual_id))
    effect = virtual.active_effect
    return "" if effect is None or isinstance(effect, DummyEffect) else effect.type


def _effect(ledfx: MagicMock, virtual_id: str = "dj bird") -> Effect:
    return ledfx.virtuals.get_or_raise(VirtualId(virtual_id)).active_effect


def _setting(ledfx: MagicMock, name: str) -> object:
    """A setting of dj bird's running effect."""
    return _effect(ledfx).config.as_dict()[name]


def test_set_effect_runs_stores_and_saves(ledfx: MagicMock) -> None:
    virtual = ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({"speed": 2.0}))
    assert virtual.id == "dj bird"
    assert _running(ledfx) == "rainbow"
    assert _setting(ledfx, "speed") == 2.0
    entry = ledfx.virtuals.get_or_raise(BIRD).entry
    assert entry is not None
    assert entry.effect is not None and entry.effect.type == "rainbow"
    assert entry.last_effect == "rainbow"
    ledfx.config_store.request_save.assert_called()


def test_an_effect_started_on_a_paused_virtual_is_stored_active(
    ledfx: MagicMock,
) -> None:
    ledfx.virtuals.set_active(BIRD, False)
    virtual = ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    assert virtual.active is True
    entry = virtual.entry
    assert entry is not None and entry.active is True

    # a restart from the stored config leaves it active and running
    restored = reload_virtual(ledfx, BIRD)
    assert restored is not virtual
    assert restored.active is True
    assert restored.active_effect is not None
    assert restored.active_effect.type == "rainbow"


def _paused_with(ledfx: MagicMock, type_id: str) -> Virtual:
    ledfx.virtuals.set_effect(BIRD, type_id, cfg({}))
    ledfx.virtuals.set_active(BIRD, False)
    virtual = ledfx.virtuals.get_or_raise(BIRD)
    assert virtual.active is False and virtual.entry is not None
    assert virtual.entry.active is False
    return virtual


def test_a_color_patch_keeps_a_paused_virtual_paused(ledfx: MagicMock) -> None:
    virtual = _paused_with(ledfx, "single_color")
    ledfx.virtuals.patch_effect(BIRD, cfg({"color": "#00ff00"}))
    assert virtual.active is False
    assert virtual.entry is not None and virtual.entry.active is False
    assert virtual.active_effect is not None
    assert virtual.active_effect.config.color == "#00ff00"


def test_a_speed_patch_keeps_a_paused_virtual_paused(ledfx: MagicMock) -> None:
    virtual = _paused_with(ledfx, "rainbow")
    ledfx.virtuals.patch_effect(BIRD, cfg({"speed": 3.0}))
    assert virtual.active is False
    assert virtual.entry is not None and virtual.entry.active is False


def test_a_color_patch_keeps_an_active_virtual_active(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    ledfx.virtuals.patch_effect(BIRD, cfg({"color": "#00ff00"}))
    virtual = ledfx.virtuals.get_or_raise(BIRD)
    assert virtual.active is True
    assert virtual.entry is not None and virtual.entry.active is True


def test_a_fallback_effect_leaves_the_stored_active_flag(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_active(BIRD, False)
    virtual = ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}), fallback=5.0)
    assert virtual.entry is not None and virtual.entry.active is False
    # the same effect without a fallback is stored active
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    assert virtual.entry.active is True


def test_set_effect_without_config_restores_the_stored_one(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({"speed": 2.0}))
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    ledfx.virtuals.set_effect(BIRD, "rainbow", None)
    assert _setting(ledfx, "speed") == 2.0


def test_set_effect_refusals(ledfx: MagicMock) -> None:
    before = set(ledfx.effects)
    with pytest.raises(Invalid) as caught:
        ledfx.virtuals.set_effect(BIRD, "nope", cfg({}))
    assert key_of(caught.value.told) == "effect_type_unknown"
    assert caught.value.loc == ("body", "type")
    with pytest.raises(Invalid) as bad:
        ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({"speed": "fast"}))
    assert bad.value.loc == ("body", "config", "speed")
    with pytest.raises(EffectRejected) as rejected:
        ledfx.virtuals.set_effect(EMPTY, "rainbow", cfg({}))
    assert key_of(rejected.value.told) == "light_without_segments"
    assert rejected.value.effect.type == "rainbow"
    assert rejected.value.status == 409
    assert set(ledfx.effects) == before
    ledfx.config_store.request_save.assert_not_called()


def test_set_effect_with_fallback_on_a_streamed_virtual_conflicts(
    ledfx: MagicMock,
) -> None:
    ledfx.virtuals.set_segments(
        BIRD, [Segment("strip", 0, 49, False), Segment("matrix", 0, 63, False)]
    )
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    assert ledfx.virtuals.get_or_raise(MATRIX).streaming
    with refused_with(Conflict, "light_streamed_to"):
        ledfx.virtuals.set_effect(MATRIX, "single_color", cfg({}), fallback=5.0)


def test_set_effect_checks_the_stream_before_it_creates_anything(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledfx.virtuals.set_segments(
        BIRD, [Segment("strip", 0, 49, False), Segment("matrix", 0, 63, False)]
    )
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    create = MagicMock(wraps=ledfx.effects.create)
    monkeypatch.setattr(ledfx.effects, "create", create)
    with refused_with(Conflict, "light_streamed_to"):
        ledfx.virtuals.set_effect(MATRIX, "single_color", None, fallback=5.0)
    create.assert_not_called()


def test_a_stale_stored_config_is_a_conflict_naming_the_field(
    ledfx: MagicMock,
) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({"speed": 2.0}))
    entry = ledfx.virtuals.get_or_raise(BIRD).entry
    assert entry is not None
    entry.effects["rainbow"].config["speed"] = "x"
    before = set(ledfx.effects)
    with pytest.raises(Conflict) as caught:
        ledfx.virtuals.set_effect(BIRD, "rainbow", None)
    assert key_of(caught.value.told) == "stored_setting_not_valid"
    assert caught.value.loc == ("config", "speed")
    assert set(ledfx.effects) == before


def test_restarts_effect_is_a_color_change_on_a_blending_effect(
    ledfx: MagicMock,
) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    effect = _effect(ledfx)
    assert restarts_effect(effect, cfg({"color": "#00ff00"}))
    assert not restarts_effect(effect, cfg({"speed": 3.0}))
    effect._config = effect.config.model_copy(update={"color_blend": False})
    assert not restarts_effect(effect, cfg({"color": "#00ff00"}))


@pytest.mark.parametrize(
    ("effect_type", "setting", "value"),
    [("bar", "color_step", 0.3), ("scan", "color_intensity", False)],
)
def test_a_number_or_a_switch_about_colors_restarts_nothing(
    ledfx: MagicMock, effect_type: str, setting: str, value: object
) -> None:
    """Somebody who drags such a slider would start the effect many times a second."""
    ledfx.virtuals.set_effect(BIRD, effect_type, cfg({}))
    started = _effect(ledfx)
    ledfx.virtuals.patch_effect(BIRD, cfg({setting: value}))
    assert _effect(ledfx) is started
    assert _setting(ledfx, setting) == value


def test_patch_effect_updates_the_running_effect(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    started = _effect(ledfx)
    ledfx.virtuals.patch_effect(BIRD, cfg({"speed": 3.0}))
    assert _effect(ledfx) is started
    assert started.config.as_dict()["speed"] == 3.0
    entry = ledfx.virtuals.get_or_raise(BIRD).entry
    assert entry is not None and entry.effects["rainbow"].config["speed"] == 3.0


def test_a_color_change_restarts_the_effect(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    started = _effect(ledfx)
    ledfx.virtuals.patch_effect(BIRD, cfg({"color": "#00ff00"}))
    assert _effect(ledfx) is not started
    assert _setting(ledfx, "color") == "#00ff00"


def test_patch_effect_refusals(ledfx: MagicMock) -> None:
    with refused_with(Conflict, "light_without_effect"):
        ledfx.virtuals.patch_effect(BIRD, cfg({"speed": 3.0}))
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    with pytest.raises(Invalid) as bad:
        ledfx.virtuals.patch_effect(BIRD, cfg({"speed": "fast"}))
    assert bad.value.loc == ("body", "config", "speed")


def test_running_effect(ledfx: MagicMock) -> None:
    with refused_with(Conflict, "light_without_effect"):
        ledfx.virtuals.running_effect(BIRD)
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({"speed": 3.0}))
    type_id, config = ledfx.virtuals.running_effect(BIRD)
    assert (type_id, config.as_dict()["speed"]) == ("rainbow", 3.0)


def test_patch_effect_refuses_a_patch_checked_against_another_type(
    ledfx: MagicMock,
) -> None:
    """A fallback can swap the effect between the caller's check and the
    patch; the patch must then not reach the new effect."""
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({"speed": 2.0}))
    with refused_with(Conflict, "light_runs_other_effect"):
        ledfx.virtuals.patch_effect(BIRD, cfg({"speed": 3.0}), type_id="single_color")
    assert _setting(ledfx, "speed") == 2.0
    ledfx.virtuals.patch_effect(BIRD, cfg({"speed": 3.0}), type_id="rainbow")
    assert _setting(ledfx, "speed") == 3.0


def test_randomize_keeps_brightness(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({"brightness": 0.3}))
    ledfx.virtuals.randomize_effect(BIRD)
    assert _setting(ledfx, "brightness") == 0.3


def test_reset_restores_defaults(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({"speed": 3.0}))
    ledfx.virtuals.reset_effect(BIRD)
    assert _setting(ledfx, "speed") != 3.0
    with refused_with(Conflict, "light_without_effect"):
        ledfx.virtuals.reset_effect(VirtualId("mirror"))


def test_clear_effect_keeps_history(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    ledfx.virtuals.clear_effect(BIRD)
    entry = ledfx.virtuals.get_or_raise(BIRD).entry
    assert entry is not None
    assert entry.effect is None
    assert [t for t, _ in ledfx.virtuals.effect_history(BIRD)] == ["rainbow"]


def test_delete_effect_history_stops_a_running_type(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    ledfx.virtuals.delete_effect_history(BIRD, "rainbow")
    assert _running(ledfx) == ""
    assert [t for t, _ in ledfx.virtuals.effect_history(BIRD)] == ["single_color"]


def test_delete_effect_history_of_an_unknown_type_is_not_found(
    ledfx: MagicMock,
) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    ledfx.config_store.request_save.reset_mock()
    with pytest.raises(NotFound) as info:
        ledfx.virtuals.delete_effect_history(BIRD, "never-set")
    assert info.value.ids == ("never-set",)
    assert _running(ledfx) == "rainbow"
    ledfx.config_store.request_save.assert_not_called()


def test_delete_effect_history_lets_a_failed_clear_propagate(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    virtual = ledfx.virtuals.get_or_raise(BIRD)

    def broken(*, transition: bool, then: Callable[[Virtual], object]) -> None:
        raise RuntimeError("device went away")

    monkeypatch.setattr(virtual, "clear_effect", broken)
    with pytest.raises(RuntimeError, match="went away"):
        ledfx.virtuals.delete_effect_history(BIRD, "rainbow")
    assert [t for t, _ in ledfx.virtuals.effect_history(BIRD)] == ["rainbow"]


def test_effect_history_keeps_unregistered_types(ledfx: MagicMock) -> None:
    add_virtual(
        ledfx,
        "old",
        "Old",
        [],
        effects={"gone": {"type": "gone", "config": {"x": 1}}},
    )
    [(type_id, stored)] = ledfx.virtuals.effect_history(VirtualId("old"))
    assert (type_id, stored.config) == ("gone", {"x": 1})


def test_fire_fallback_is_runtime_only(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    virtual = ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}), fallback=30.0)
    enter_safe_mode(ledfx)
    ledfx.virtuals.fire_fallback(BIRD)
    assert virtual.active_effect.type == "single_color"
    assert temporary_effects_of(ledfx).running_on(virtual) is None


EFFECT_CHANGES: dict[str, Callable[[VirtualManager], object]] = {
    "set": lambda v: v.set_effect(BIRD, "rainbow", cfg({})),
    "patch": lambda v: v.patch_effect(BIRD, cfg({"speed": 3.0})),
    "randomize": lambda v: v.randomize_effect(BIRD),
    "reset": lambda v: v.reset_effect(BIRD),
    "clear": lambda v: v.clear_effect(BIRD),
    "delete-history": lambda v: v.delete_effect_history(BIRD, "single_color"),
}


@pytest.mark.parametrize(
    "call", list(EFFECT_CHANGES.values()), ids=list(EFFECT_CHANGES)
)
def test_effect_changes_are_refused_in_safe_mode(
    ledfx: MagicMock, call: Callable[[VirtualManager], object]
) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    ledfx.config_store.request_save.reset_mock()
    enter_safe_mode(ledfx)
    before = ledfx.config.model_dump()
    with pytest.raises(SafeMode):
        call(ledfx.virtuals)
    assert ledfx.config.model_dump() == before
    assert _running(ledfx) == "single_color"
    ledfx.config_store.request_save.assert_not_called()


def test_refused_effects_are_not_left_in_the_registry(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_segments(
        BIRD, [Segment("strip", 0, 49, False), Segment("matrix", 0, 63, False)]
    )
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    before = set(ledfx.effects)
    with pytest.raises(Conflict):  # streamed to
        ledfx.virtuals.set_effect(MATRIX, "rainbow", cfg({}), fallback=5.0)
    with pytest.raises(EffectRejected):  # no segments
        ledfx.virtuals.set_effect(EMPTY, "rainbow", cfg({}))
    assert set(ledfx.effects) == before


@pytest.mark.parametrize("transition_time", [0, 0.4])
def test_an_effect_that_can_not_start_leaves_the_one_before(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, transition_time: float
) -> None:
    virtual = ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    config = replace_model(
        virtual.config, transition_mode="Add", transition_time=transition_time
    )
    ledfx.virtuals.set_config(BIRD, config)
    effect = virtual.active_effect
    registered = set(ledfx.effects)
    start = RainbowEffect.activate

    steps: list[Drawn] = []

    def refuse(effect: RainbowEffect, virtual: Virtual) -> None:
        start(effect, virtual)
        steps.extend(effect.own_draws)
        raise ValueError("boom")

    monkeypatch.setattr(RainbowEffect, "activate", refuse)
    with pytest.raises(EffectRejected, match="boom") as rejected:
        ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    assert virtual.active_effect is effect
    assert effect.is_active
    assert virtual.active
    assert virtual.shown_effects() == [effect]
    assert set(ledfx.effects) == registered
    assert isinstance(rejected.value.effect, RainbowEffect)
    (its_steps,) = steps
    assert not ledfx.drawing.is_drawn(its_steps), "half of it runs on"


@pytest.mark.parametrize("transition_time", [0, 0.4])
def test_an_effect_that_does_not_stop_makes_way_all_the_same(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, transition_time: float
) -> None:
    virtual = ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    config = replace_model(
        virtual.config, transition_mode="Add", transition_time=transition_time
    )
    ledfx.virtuals.set_config(BIRD, config)
    stop = RainbowEffect.deactivate
    stopped: list[Drawn] = []

    def fails(effect: RainbowEffect) -> None:
        # What it does comes first: left out, the effect is drawn until the
        # test run ends, on a thread that sleeps during other tests.
        stopped.extend(effect.own_draws)
        stop(effect)
        raise IndexError("boom")

    monkeypatch.setattr(RainbowEffect, "deactivate", fails)
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    ledfx.virtuals.set_effect(BIRD, "scroll", cfg({}))
    assert _running(ledfx) == "scroll"
    assert virtual.active
    assert virtual.entry is not None and virtual.entry.effect is not None
    assert virtual.entry.effect.type == "scroll"
    (its_steps,) = stopped
    assert not ledfx.drawing.is_drawn(its_steps)


# ---- bulk actions and tools ------------------------------------------------


MIRROR = VirtualId("mirror")


def test_clear_all_effects_can_be_limited(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    ledfx.virtuals.set_effect(MATRIX, "rainbow", cfg({}))
    ledfx.virtuals.clear_all_effects([MATRIX])
    assert _running(ledfx) == "rainbow"
    assert _running(ledfx, "matrix") == ""


def test_apply_global_config_updates_running_effects(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({"flip": False}))
    result = ledfx.virtuals.apply_global_config(
        GlobalEffectUpdate(brightness=0.5, flip=True)
    )
    assert result == ApplyConfigResult(updated=1, skipped=0, failed=0)
    effect = ledfx.virtuals.get_or_raise(BIRD).active_effect
    assert effect.config.brightness == 0.5
    assert effect.config.flip is True
    ledfx.config_store.request_save.assert_called()


def test_apply_global_config_gradient_and_filter(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "gradient", cfg({}))
    ledfx.virtuals.set_effect(MATRIX, "gradient", cfg({}))
    assert ledfx.virtuals.apply_global_config(
        GlobalEffectUpdate(gradient="Dancefloor"), [MATRIX]
    ) == ApplyConfigResult(updated=1, skipped=0, failed=0)
    bird = ledfx.virtuals.get_or_raise(BIRD).active_effect
    matrix = ledfx.virtuals.get_or_raise(MATRIX).active_effect
    assert matrix.config.gradient != bird.config.gradient
    with pytest.raises(Invalid) as caught:
        ledfx.virtuals.apply_global_config(GlobalEffectUpdate(gradient="nope("))
    assert caught.value.loc == ("body", "gradient")
    assert key_of(caught.value.told) == "gradient_not_valid"


def test_a_gradient_for_all_replaces_one_that_a_person_picked(
    ledfx: MagicMock,
) -> None:
    """Only the automatic gradient of a cover leaves such an effect alone."""
    picked = cfg({"gradient": "Viridis", "gradient_source": "manual"})
    ledfx.virtuals.set_effect(BIRD, "gradient", picked)
    update = GlobalEffectUpdate(gradient="Dancefloor")

    automatic = ledfx.virtuals.apply_global_config(update, automatic=True)
    assert automatic == ApplyConfigResult(updated=0, skipped=1, failed=0)
    by_a_person = ledfx.virtuals.apply_global_config(update)
    assert by_a_person == ApplyConfigResult(updated=1, skipped=0, failed=0)


def test_apply_global_config_counts_refusals_apart_from_skips(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledfx.virtuals.set_effect(BIRD, "gradient", cfg({}))
    ledfx.virtuals.set_effect(MATRIX, "rainbow", cfg({}))
    bird = ledfx.virtuals.get_or_raise(BIRD).active_effect
    assert bird is not None

    def refuse(config: object, timeout: float = -1) -> None:
        raise ValueError("refused")

    monkeypatch.setattr(bird, "update_config", refuse)
    # matrix has no gradient setting: skipped; bird refuses: failed.
    assert ledfx.virtuals.apply_global_config(
        GlobalEffectUpdate(gradient="Dancefloor")
    ) == ApplyConfigResult(updated=0, skipped=1, failed=1)


def test_apply_global_config_lets_a_real_error_through(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    effect = ledfx.virtuals.get_or_raise(BIRD).active_effect
    assert effect is not None

    def bug(config: object, timeout: float = -1) -> None:
        raise TypeError("bug")

    monkeypatch.setattr(effect, "update_config", bug)
    with pytest.raises(TypeError):
        ledfx.virtuals.apply_global_config(GlobalEffectUpdate(brightness=0.5))


def test_a_bulk_change_stopped_by_a_bug_saves_what_it_applied(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A bug in one effect's code stops a bulk change part-way. The effects
    # already changed keep their new config, stored and saved, so the file
    # on disk matches what runs; the effect that raised keeps its old one.
    for virtual_id in (BIRD, MIRROR):
        ledfx.virtuals.set_effect(virtual_id, "rainbow", cfg({"brightness": 1.0}))
    assert [virtual.id for virtual in ledfx.virtuals.values()][:2] == [BIRD, MIRROR]
    broken = ledfx.virtuals.get_or_raise(MIRROR).active_effect
    assert broken is not None

    def bug(config: object, timeout: float = -1) -> None:
        raise TypeError("bug")

    monkeypatch.setattr(broken, "update_config", bug)
    ledfx.config_store.request_save.reset_mock()

    with pytest.raises(TypeError, match="bug"):
        ledfx.virtuals.apply_global_config(GlobalEffectUpdate(brightness=0.5))

    changed = ledfx.virtuals.get_or_raise(BIRD)
    assert changed.active_effect is not None and changed.entry is not None
    assert changed.entry.effect is not None
    assert changed.active_effect.config.brightness == 0.5
    assert changed.entry.effect.config["brightness"] == 0.5
    assert broken.config.brightness == 1.0
    ledfx.config_store.request_save.assert_called()


def test_set_effect_all_counts_each_outcome(ledfx: MagicMock) -> None:
    result = ledfx.virtuals.set_effect_all("rainbow", cfg({}), ["dj bird", "empty"])
    assert result == SetEffectAllResult(applied=1, blocked=0, failed=1)
    with refused_with(Invalid, "effect_type_unknown"):
        ledfx.virtuals.set_effect_all("nope", cfg({}))
    assert _running(ledfx) == "rainbow"


def test_set_effect_all_refuses_an_unknown_id_before_starting_anything(
    ledfx: MagicMock,
) -> None:
    before = set(ledfx.effects)
    with refused_with(NotFound, "light_not_found"):
        ledfx.virtuals.set_effect_all("rainbow", None, [BIRD, GHOST])
    assert _running(ledfx) == ""
    assert set(ledfx.effects) == before
    ledfx.config_store.request_save.assert_not_called()


def test_set_effect_all_without_a_config_starts_the_defaults(
    ledfx: MagicMock,
) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({"speed": 3.0}))
    result = ledfx.virtuals.set_effect_all("rainbow", None, [BIRD])
    assert result.applied == 1
    assert _setting(ledfx, "speed") != 3.0


def test_set_effect_all_blocks_streamed_virtuals_with_a_fallback(
    ledfx: MagicMock,
) -> None:
    ledfx.virtuals.set_segments(
        BIRD, [Segment("strip", 0, 49, False), Segment("matrix", 0, 63, False)]
    )
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    result = ledfx.virtuals.set_effect_all(
        "single_color", cfg({}), ["matrix"], fallback=5.0
    )
    assert result.blocked == 1


def test_oneshot_one_and_all(ledfx: MagicMock) -> None:
    params = OneshotParams(color="#0000ff", hold_ms=500, brightness=0.5)
    with refused_with(Conflict, "light_not_active"):
        ledfx.virtuals.oneshot(BIRD, params)
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    ledfx.virtuals.oneshot(BIRD, params)
    ledfx.virtuals.oneshot(None, params)  # inactive virtuals are passed over
    assert len(flashes(ledfx, "dj bird")) == 2
    assert ledfx.virtuals.clear_oneshots(BIRD) is True
    assert flashes(ledfx, "dj bird") == []
    assert ledfx.virtuals.clear_oneshots(MIRROR) is False


def test_a_virtual_runs_at_most_max_oneshots(ledfx: MagicMock) -> None:
    params = OneshotParams(hold_ms=60000)
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    for _ in range(MAX_ONESHOTS_PER_VIRTUAL):
        ledfx.virtuals.oneshot(BIRD, params)
    with refused_with(Conflict, "too_many_flashes"):
        ledfx.virtuals.oneshot(BIRD, params)
    ledfx.virtuals.oneshot(None, params)  # a full virtual is passed over
    assert len(flashes(ledfx, "dj bird")) == MAX_ONESHOTS_PER_VIRTUAL
    # Ended flashes no longer count, even before a frame removes them.
    ledfx.virtuals.clear_oneshots(BIRD)
    ledfx.virtuals.oneshot(BIRD, params)
    assert len(flashes(ledfx, "dj bird")) == 1


def test_ended_flashes_free_their_place_without_a_frame(ledfx: MagicMock) -> None:
    # No render thread here, as when rendering is paused: no frame advances
    # the flashes, so add_oneshot must see that these have ended.
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    for _ in range(MAX_ONESHOTS_PER_VIRTUAL):
        ledfx.virtuals.oneshot(BIRD, OneshotParams())  # a zero-length envelope
    ledfx.virtuals.oneshot(BIRD, OneshotParams(hold_ms=60000))
    assert len(ledfx.virtuals.get(BIRD).oneshots) == 1


def test_cleared_flashes_do_not_pile_up_without_a_frame(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    params = OneshotParams(hold_ms=60000)
    for _ in range(3):
        for _ in range(MAX_ONESHOTS_PER_VIRTUAL):
            ledfx.virtuals.oneshot(BIRD, params)
        ledfx.virtuals.clear_oneshots(BIRD)
    ledfx.virtuals.oneshot(BIRD, params)
    assert len(ledfx.virtuals.get(BIRD).oneshots) == 1


@pytest.mark.parametrize("brightness", [-0.1, 3, float("nan")])
def test_oneshot_brightness_is_a_fraction(brightness: float) -> None:
    with pytest.raises(Invalid) as info:
        OneshotParams(brightness=brightness)
    assert info.value.loc == ("body", "brightness")


def test_force_color(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    ledfx.virtuals.force_color(BIRD, "red")
    assert ledfx.virtuals.get_or_raise(BIRD).assembled_frame[0].tolist() == [
        255.0,
        0.0,
        0.0,
    ]
    ledfx.virtuals.force_color(None, "blue")  # device virtuals only
    assert ledfx.virtuals.get_or_raise(MATRIX).assembled_frame[0].tolist() == [
        0.0,
        0.0,
        255.0,
    ]
    assert ledfx.virtuals.get_or_raise(BIRD).assembled_frame[0].tolist() == [
        255.0,
        0.0,
        0.0,
    ]
    with pytest.raises(Invalid) as caught:
        ledfx.virtuals.force_color(BIRD, "notacolor")
    assert caught.value.loc == ("body", "color")


def test_highlight_needs_calibration(ledfx: MagicMock) -> None:
    highlight = Highlight("strip", 0, 9)
    with refused_with(Conflict, "light_not_calibrating"):
        ledfx.virtuals.set_highlight(BIRD, highlight)
    ledfx.virtuals.set_calibration(BIRD, True)
    ledfx.virtuals.set_highlight(BIRD, highlight)
    virtual = ledfx.virtuals.get_or_raise(BIRD)
    assert (virtual._hl_device, virtual._hl_start, virtual._hl_end) == ("strip", 0, 9)
    with pytest.raises(Invalid) as unknown:
        ledfx.virtuals.set_highlight(BIRD, Highlight("ghost", 0, 1))
    assert key_of(unknown.value.told) == "device_id_unknown"
    assert unknown.value.loc == ("body", "device_id")
    # The same key and loc segment_problem gives a segment.
    with pytest.raises(Invalid) as past:
        ledfx.virtuals.set_highlight(BIRD, Highlight("strip", 0, 99))
    assert past.value.message is not None
    assert past.value.message.key == "pixel_range_end_outside_device"
    assert past.value.message.values == {"last": 49}
    assert past.value.loc == ("body", "end")
    with pytest.raises(Invalid) as start_past:
        ledfx.virtuals.set_highlight(BIRD, Highlight("strip", 60, 70))
    assert key_of(start_past.value.told) == "pixel_range_start_outside_device"
    assert start_past.value.loc == ("body", "start")
    assert virtual.calibrating
    ledfx.virtuals.set_calibration(BIRD, False)
    assert not virtual.calibrating
    ledfx.virtuals.set_calibration(BIRD, True)
    for start, end in [(5, 2), (-5, -2), (-1, -1), (-1, 3)]:
        with pytest.raises(Invalid) as bad:
            ledfx.virtuals.set_highlight(BIRD, Highlight("strip", start, end))
        assert bad.value.loc == ("body", "start")
    assert (virtual._hl_start, virtual._hl_end) == (0, 9)  # nothing changed
    ledfx.virtuals.set_highlight(BIRD, None)
    assert virtual._hl_state is False


def test_a_highlight_checks_its_input_before_the_state(ledfx: MagicMock) -> None:
    """Existence and input come before the calibration conflict."""
    virtual = ledfx.virtuals.get_or_raise(BIRD)
    before = (virtual._hl_state, virtual._hl_start, virtual._hl_end)
    with pytest.raises(Invalid) as unknown:
        ledfx.virtuals.set_highlight(BIRD, Highlight("ghost", 0, 1))
    assert unknown.value.loc == ("body", "device_id")
    with pytest.raises(Invalid) as past:
        ledfx.virtuals.set_highlight(BIRD, Highlight("strip", 0, 99))
    assert past.value.loc == ("body", "end")
    with refused_with(Conflict, "light_not_calibrating"):
        ledfx.virtuals.set_highlight(BIRD, Highlight("strip", 0, 9))
    assert (virtual._hl_state, virtual._hl_start, virtual._hl_end) == before


def test_a_highlight_is_switched_on_after_its_range_is_set(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The render thread reads the range once _hl_state is on, so it goes last."""
    virtual = ledfx.virtuals.get_or_raise(BIRD)
    ledfx.virtuals.set_calibration(BIRD, True)
    order: list[str] = []

    def spy(self: object, name: str, value: object) -> None:
        if name.startswith("_hl_"):
            order.append(name)
        object.__setattr__(self, name, value)

    monkeypatch.setattr(type(virtual), "__setattr__", spy)
    ledfx.virtuals.set_highlight(BIRD, Highlight("strip", 0, 9))
    assert order[-1] == "_hl_state"


def test_copy_effect(ledfx: MagicMock) -> None:
    with refused_with(Conflict, "light_without_effect"):
        ledfx.virtuals.copy_effect(BIRD, [MIRROR])
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({"speed": 3.0}))
    with pytest.raises(NotFound) as unknown:  # checked before anything starts
        ledfx.virtuals.copy_effect(BIRD, [MIRROR, GHOST])
    assert unknown.value.ids == ("ghost",)
    with pytest.raises(NotFound) as twice:  # each unknown id is named once
        ledfx.virtuals.copy_effect(BIRD, [GHOST] * 2)
    assert twice.value.ids == ("ghost",)
    assert ledfx.virtuals.get_or_raise(MIRROR).active_effect is None
    assert ledfx.virtuals.copy_effect(BIRD, [MIRROR]) == {}
    copied = ledfx.virtuals.get_or_raise(MIRROR).active_effect
    assert copied.type == "rainbow" and copied.config.speed == 3.0


def test_the_text_of_a_foreign_error_goes_to_the_log_alone(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(
        ledfx.effects.get_class("rainbow"),
        "activate",
        MagicMock(side_effect=RuntimeError("no such library")),
    )
    with pytest.raises(EffectRejected) as refused:
        ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    assert key_of(refused.value.told) == "light_cannot_run"
    assert "no such library" in caplog.text
    assert "no such library" in str(refused.value)  # what v1 answers


def test_copy_effect_reaches_each_target(ledfx: MagicMock) -> None:
    """The result is a new effect object with the source's settings."""
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({"speed": 3.0}))
    ledfx.virtuals.set_effect(MIRROR, "single_color", cfg({}))
    stale = _effect(ledfx, "mirror")
    not_set = ledfx.virtuals.copy_effect(BIRD, [MIRROR, EMPTY, EMPTY])
    assert {id: key_of(told) for id, told in not_set.items()} == {
        "empty": "light_without_segments"
    }
    copied = _effect(ledfx, "mirror")
    assert copied is not stale
    assert (copied.type, copied.config.as_dict()["speed"]) == ("rainbow", 3.0)
    assert copied is not _effect(ledfx)


def test_copy_effect_answers_an_unknown_target_before_an_idle_source(
    ledfx: MagicMock,
) -> None:
    """Existence before state."""
    before = set(ledfx.effects)
    with pytest.raises(NotFound) as caught:
        ledfx.virtuals.copy_effect(BIRD, [GHOST])
    assert caught.value.ids == ("ghost",)
    with refused_with(Conflict, "light_without_effect"):
        ledfx.virtuals.copy_effect(BIRD, [MIRROR])
    assert set(ledfx.effects) == before
    assert ledfx.virtuals.get_or_raise(BIRD).active_effect is None
    assert ledfx.virtuals.get_or_raise(MIRROR).active_effect is None


def test_set_effect_all_answers_an_unknown_id_before_an_unknown_type(
    ledfx: MagicMock,
) -> None:
    """Existence before input."""
    before = set(ledfx.effects)
    with pytest.raises(NotFound):
        ledfx.virtuals.set_effect_all("nope", None, [GHOST])
    with pytest.raises(Invalid):
        ledfx.virtuals.set_effect_all("nope", None, [BIRD])
    assert set(ledfx.effects) == before
    assert ledfx.virtuals.get_or_raise(BIRD).active_effect is None


def test_force_color_answers_an_unknown_virtual_before_a_bad_color(
    ledfx: MagicMock,
) -> None:
    """Existence before input."""
    before = set(ledfx.effects)
    with pytest.raises(NotFound):
        ledfx.virtuals.force_color(GHOST, "notacolor")
    assert set(ledfx.effects) == before
    assert ledfx.virtuals.get_or_raise(BIRD).active_effect is None


def test_set_effect_checks_the_config_before_the_stream(ledfx: MagicMock) -> None:
    """Input before state."""
    ledfx.virtuals.set_segments(
        BIRD, [Segment("strip", 0, 49, False), Segment("matrix", 0, 63, False)]
    )
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    assert ledfx.virtuals.get_or_raise(MATRIX).streaming
    before = set(ledfx.effects)
    with pytest.raises(Invalid) as caught:
        ledfx.virtuals.set_effect(
            MATRIX, "rainbow", cfg({"speed": "fast"}), fallback=5.0
        )
    assert caught.value.loc == ("body", "config", "speed")
    assert set(ledfx.effects) == before


@pytest.mark.parametrize(
    ("update", "field"),
    [
        (lambda: GlobalEffectUpdate(brightness=5), "brightness"),
        (lambda: GlobalEffectUpdate(brightness=-0.1), "brightness"),
        (lambda: GlobalEffectUpdate(background_brightness=2), "background_brightness"),
        (
            lambda: GlobalEffectUpdate(background_brightness=float("nan")),
            "background_brightness",
        ),
        (lambda: GlobalEffectUpdate(background_color="notacolor"), "background_color"),
    ],
    ids=["high", "negative", "background-high", "nan", "color"],
)
def test_a_bad_global_value_is_invalid_not_a_failed_count(
    update: Callable[[], GlobalEffectUpdate], field: str
) -> None:
    with pytest.raises(Invalid) as caught:
        update()
    assert caught.value.loc == ("body", field)


def test_a_global_update_accepts_what_it_is_given() -> None:
    update = GlobalEffectUpdate(
        brightness=0, background_brightness=1, background_color="#00ff00", flip=True
    )
    assert (
        update.brightness,
        update.background_brightness,
        update.background_color,
        update.flip,
    ) == (0, 1, "#00ff00", True)


def test_a_refused_patch_config_fires_no_event_and_touches_no_segments(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every input is checked before the first change."""
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    virtual = ledfx.virtuals.get_or_raise(BIRD)
    segments = list(virtual.segments)
    running = virtual.active_effect
    ledfx.events.fire_event.reset_mock()
    ledfx.config_store.request_save.reset_mock()
    update_segments = MagicMock(wraps=virtual.update_segments)
    monkeypatch.setattr(virtual, "update_segments", update_segments)
    changes = VirtualChanges(
        segments=[Segment("strip", 0, 9, False)],
        config=replace_model(virtual.config, frequency_min=500, frequency_max=100),
    )
    with pytest.raises(Invalid) as caught:
        ledfx.virtuals.patch(BIRD, changes)
    assert caught.value.loc == ("body", "config", "frequency_min")
    update_segments.assert_not_called()
    ledfx.events.fire_event.assert_not_called()
    ledfx.config_store.request_save.assert_not_called()
    assert virtual.segments == segments
    assert virtual.active_effect is running


BULK_CHANGES: dict[str, Callable[[VirtualManager], object]] = {
    "apply-global": lambda v: v.apply_global_config(GlobalEffectUpdate(brightness=0.5)),
    "set-effect-all": lambda v: v.set_effect_all("rainbow", cfg({})),
    "copy": lambda v: v.copy_effect(BIRD, [MIRROR]),
}


@pytest.mark.parametrize("call", list(BULK_CHANGES.values()), ids=list(BULK_CHANGES))
def test_bulk_changes_are_refused_in_safe_mode(
    ledfx: MagicMock, call: Callable[[VirtualManager], object]
) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    ledfx.config_store.request_save.reset_mock()
    enter_safe_mode(ledfx)
    before = ledfx.config.model_dump()
    with pytest.raises(SafeMode):
        call(ledfx.virtuals)
    assert ledfx.config.model_dump() == before
    assert _running(ledfx, "mirror") == ""
    ledfx.config_store.request_save.assert_not_called()


def test_runtime_tools_work_in_safe_mode(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    ledfx.config_store.request_save.reset_mock()
    enter_safe_mode(ledfx)
    ledfx.virtuals.clear_all_effects()
    ledfx.virtuals.oneshot(None, OneshotParams())
    ledfx.virtuals.clear_oneshots(None)
    ledfx.virtuals.force_color(None, "red")
    ledfx.virtuals.set_calibration(BIRD, True)
    ledfx.virtuals.set_highlight(BIRD, None)
    ledfx.config_store.request_save.assert_not_called()


def test_bulk_refusals_leave_nothing_in_the_registry(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    before = set(ledfx.effects)
    ledfx.virtuals.set_effect_all("rainbow", cfg({}), ["empty"])  # no segments
    ledfx.config_store.request_save.reset_mock()
    assert list(ledfx.virtuals.copy_effect(BIRD, [EMPTY])) == ["empty"]
    assert set(ledfx.effects) == before
    ledfx.config_store.request_save.assert_not_called()  # nothing changed


def test_set_effect_all_mixed_outcomes_leave_only_the_running_effects(
    ledfx: MagicMock,
) -> None:
    before = set(ledfx.effects)
    ids = [BIRD, MIRROR, EMPTY]
    result = ledfx.virtuals.set_effect_all("rainbow", cfg({}), ids)
    assert result == SetEffectAllResult(applied=2, blocked=0, failed=1)
    assert len(set(ledfx.effects) - before) == 2


def test_copy_effect_warns_per_refusing_target(
    ledfx: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    with caplog.at_level("WARNING", logger="ledfx.virtuals"):
        refused = ledfx.virtuals.copy_effect(BIRD, [MIRROR, EMPTY])
    assert set(refused) == {EMPTY}
    # The light itself warns first that it can't run.
    [_, refusal] = logged(caplog, "ledfx.virtuals")
    assert "empty" in refusal.getMessage()


def test_set_effect_all_names_every_unknown_id(ledfx: MagicMock) -> None:
    ids = [BIRD, GHOST, MIRROR, VirtualId("spook")]
    with pytest.raises(NotFound) as caught:
        ledfx.virtuals.set_effect_all("rainbow", None, ids)
    assert caught.value.message is not None
    assert caught.value.message.key == "lights_not_found"
    assert caught.value.message.values == {"ids": "'ghost', 'spook'"}
    assert "'ghost', 'spook'" in str(caught.value)  # what v1 answers
    assert caught.value.ids == ("ghost", "spook")
    assert _running(ledfx) == ""


def test_only_domain_refusals_of_an_activation_are_conflicts(
    ledfx: MagicMock,
) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    ledfx.virtuals.clear_effect(BIRD)
    ledfx.virtuals.get_or_raise(BIRD).active = False
    ledfx.effects.create = MagicMock(side_effect=ValueError("plugin bug"))
    with pytest.raises(ValueError, match="plugin bug"):
        ledfx.virtuals.set_active(BIRD, True)


def test_refused_activations_leave_the_registry_alone(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    ledfx.virtuals.clear_effect(BIRD)
    ledfx.virtuals.patch(BIRD, VirtualChanges(segments=[], active=False))
    before = set(ledfx.effects)
    for _ in range(5):
        with pytest.raises(Conflict):  # no segments to run the restored effect on
            ledfx.virtuals.set_active(BIRD, True)
    assert set(ledfx.effects) == before


def test_a_failed_activation_restores_the_stored_entry_when_its_runtime_undo_fails(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Storing the restored effect changes the entry and then raises a bug,
    and stopping that effect again fails too: the stored entry still comes
    back, and nothing is saved."""
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({"speed": 2.0}))
    ledfx.virtuals.clear_effect(BIRD)
    ledfx.virtuals.set_active(BIRD, False)
    virtual = ledfx.virtuals.get_or_raise(BIRD)
    entry = virtual.entry
    assert entry is not None
    stored_before = entry.model_dump()

    def store_then_fail(effect: Effect) -> None:
        entry.last_effect = "single_color"
        entry.effects.pop("rainbow")
        monkeypatch.setattr(virtual, "clear_active_effect", cannot_stop)  # the undo
        raise TypeError("bug while storing")

    def cannot_stop() -> None:
        raise RuntimeError("the effect cannot be stopped")

    monkeypatch.setattr(virtual, "update_effect_config", store_then_fail)
    ledfx.config_store.request_save.reset_mock()
    with pytest.raises(TypeError, match="bug while storing"):
        ledfx.virtuals.set_active(BIRD, True)
    entry_after = virtual.entry
    assert entry_after is not None
    assert entry_after.model_dump() == stored_before
    ledfx.config_store.request_save.assert_not_called()


def test_v2_highlight_off_is_idempotent(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_highlight(BIRD, None)  # not calibrating: still fine


def test_a_refused_patch_restores_a_config_v2_would_refuse(ledfx: MagicMock) -> None:
    """v1 can store rows 1 with rotate 2; the undo puts it back, unchecked."""
    virtual = ledfx.virtuals.add(VirtualConfig(name="R"))
    _store_unchecked(virtual, rows=1, rotate=2)
    before = virtual.config
    assert before.rotate == 2
    changes = VirtualChanges(config=replace_model(before, rotate=0), active=True)
    with pytest.raises(Conflict):  # no segments to activate on
        ledfx.virtuals.patch(virtual.id, changes)
    assert virtual.config == before
    assert virtual.entry is not None
    assert virtual.entry.config.rotate == 2


def test_a_refused_patch_restores_segments_that_no_longer_fit(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A device that shrank leaves stored segments v2 would refuse. The undo
    does not run the strict checks, so it restores (clamped, as a reload
    would) instead of failing and leaving the new segments in place."""
    virtual = ledfx.virtuals.get_or_raise(BIRD)
    ledfx.devices.get("strip").pixel_count = 30

    def refuse(config: object) -> None:
        raise Conflict("the config step refused")

    monkeypatch.setattr(virtual, "replace_config", refuse)
    changes = VirtualChanges(
        segments=[Segment("strip", 0, 9, False)],
        config=replace_model(virtual.config, max_brightness=0.5),
    )
    with pytest.raises(Conflict, match="config step refused"):
        ledfx.virtuals.patch(BIRD, changes)
    assert virtual.segments == [["strip", 0, 29, False]]
    assert virtual.entry is not None
    assert virtual.entry.segments == [["strip", 0, 29, False]]


def _transitions(ledfx: MagicMock) -> dict[str, tuple[str, float, str, float]]:
    """Each virtual's transition: its config's, its entry's."""
    found: dict[str, tuple[str, float, str, float]] = {}
    for virtual in ledfx.virtuals.values():
        entry = virtual.entry
        assert entry is not None
        found[virtual.id] = (
            virtual.config.transition_mode,
            virtual.config.transition_time,
            entry.config.transition_mode,
            entry.config.transition_time,
        )
    return found


def _on_its_own_transition(ledfx: MagicMock) -> Virtual:
    """A virtual whose transition differs from the others' (add does not
    share it), on part of strip so it runs transitions too."""
    virtual = ledfx.virtuals.add(
        VirtualConfig(name="R", transition_mode="Dissolve", transition_time=1.5)
    )
    ledfx.virtuals.set_segments(virtual.id, [Segment("strip", 20, 29, False)])
    return virtual


def test_a_refused_patch_restores_the_transitions_it_shared(
    ledfx: MagicMock,
) -> None:
    """global_transitions copies a new transition to every other virtual; a
    PATCH refused after that gives each its own transition back (#2044)."""
    assert ledfx.config.global_transitions
    virtual = _on_its_own_transition(ledfx)
    ledfx.virtuals.set_segments(MIRROR, [])  # active: true is refused on it
    before = _transitions(ledfx)
    ledfx.config_store.request_save.reset_mock()
    assert before[virtual.id][:2] == ("Dissolve", 1.5)
    assert before[BIRD][:2] == ("Add", 0.4)
    changes = VirtualChanges(
        config=replace_model(
            ledfx.virtuals.get_or_raise(MIRROR).config,
            transition_mode="Push",
            transition_time=2.0,
        ),
        active=True,
    )
    with pytest.raises(Conflict):  # no segments to activate on
        ledfx.virtuals.patch(MIRROR, changes)
    assert _transitions(ledfx) == before
    ledfx.config_store.request_save.assert_not_called()


def test_a_config_step_that_raises_after_sharing_restores_the_transitions(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """replace_config shares the transition, then _reactivate_effect fails."""

    def boom(self: Virtual) -> None:
        raise RuntimeError("boom")

    virtual = _on_its_own_transition(ledfx)
    before = _transitions(ledfx)
    ledfx.config_store.request_save.reset_mock()
    monkeypatch.setattr(Virtual, "_reactivate_effect", boom)
    changes = VirtualChanges(
        config=replace_model(
            virtual.config, mapping="copy", transition_mode="Push", transition_time=2.0
        )
    )
    with pytest.raises(RuntimeError, match="boom"):
        ledfx.virtuals.patch(virtual.id, changes)
    assert _transitions(ledfx) == before
    ledfx.config_store.request_save.assert_not_called()


def test_restoring_transitions_keeps_a_change_made_to_another_virtual_meanwhile(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the transition fields the share overwrote are put back: another
    change to a virtual that took the shared transition stays."""
    virtual = _on_its_own_transition(ledfx)
    before = _transitions(ledfx)

    def change_the_other_then_fail(self: Virtual) -> None:
        other = ledfx.virtuals.get_or_raise(BIRD)
        ledfx.virtuals.set_config(
            BIRD, replace_model(other.config, max_brightness=0.25)
        )
        raise RuntimeError("boom")

    monkeypatch.setattr(Virtual, "_reactivate_effect", change_the_other_then_fail)
    changes = VirtualChanges(
        config=replace_model(
            virtual.config, mapping="copy", transition_mode="Push", transition_time=2.0
        )
    )
    with pytest.raises(RuntimeError, match="boom"):
        ledfx.virtuals.patch(virtual.id, changes)
    other = ledfx.virtuals.get_or_raise(BIRD)
    assert other.config.max_brightness == 0.25
    assert other.entry is not None
    assert other.entry.config.max_brightness == 0.25
    assert _transitions(ledfx) == before


def test_stored_segments_out_of_range_load_clamped(ledfx: MagicMock) -> None:
    virtual = ledfx.virtuals.get_or_raise(BIRD)
    virtual.update_segments([["strip", 0, 99, False], ["strip", 30, 10, False]])
    assert virtual.segments == [["strip", 0, 49, False], ["strip", 10, 10, False]]


def test_a_virtual_does_not_call_its_manager_through_the_core() -> None:
    """The VirtualManager turns devices off and shares transitions; a
    Virtual does not reach back to it through self._ledfx.virtuals (#2198)."""
    source = inspect.getsource(Virtual)
    assert "_ledfx.virtuals" not in source


def test_a_cleared_effect_turns_its_device_off_once_the_fade_ends(
    ledfx: MagicMock,
) -> None:
    strip = ledfx.devices.get("strip")
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    assert strip.is_active()
    ledfx.loop.call_later.reset_mock()
    ledfx.virtuals.clear_effect(BIRD)
    assert strip.is_active()  # still fading out
    # Nothing is drawn here, so no last frame ends the fade before that.
    seconds, *end_the_fade = ledfx.loop.call_later.call_args.args
    assert seconds > ledfx.virtuals.get_or_raise(BIRD).config.transition_time
    end_the_fade[0](*end_the_fade[1:])
    assert not ledfx.virtuals.get_or_raise(BIRD).active
    assert not strip.is_active()


def test_pausing_a_virtual_turns_off_the_devices_it_alone_used(
    ledfx: MagicMock,
) -> None:
    strip = ledfx.devices.get("strip")
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    ledfx.virtuals.set_active(BIRD, False)
    assert not strip.is_active()
    ledfx.virtuals.set_active(BIRD, True)
    assert strip.is_active()


def test_a_failed_bulk_clear_still_turns_off_the_devices_it_cleared(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """dj bird (strip) clears, then the matrix virtual's clear raises: the
    error reaches the caller, and strip, which nothing runs on now, still
    turns off."""
    strip = ledfx.devices.get("strip")
    matrix_virtual = ledfx.virtuals.get_or_raise(MATRIX)
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    ledfx.virtuals.set_effect(matrix_virtual.id, "rainbow", cfg({}))

    def cannot_send() -> None:
        raise OSError("the matrix did not take the frame")

    monkeypatch.setattr(matrix_virtual, "clear_frame", cannot_send)
    with pytest.raises(OSError, match="did not take"):
        ledfx.virtuals.clear_all_effects()
    assert not ledfx.virtuals.get_or_raise(BIRD).active
    assert not strip.is_active()
