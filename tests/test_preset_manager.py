"""The PresetManager owns the user presets; the v1 preset writes go
through it."""

import copy
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.api import RestEndpoint
from ledfx.api.preset_delete import PresetDeleteEndpoint
from ledfx.api.presets import PresetsEndpoint
from ledfx.api.virtual_presets import VirtualPresetsEndpoint
from ledfx.color import LEDFX_COLORS
from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import Preset
from ledfx.configuration.presets import configs_match
from ledfx.errors import Conflict, NotFound, SafeMode
from ledfx.ids import IdKind, is_id
from ledfx.preset_manager import PresetManager
from ledfx.presets import ledfx_presets
from ledfx.utils import generate_default_config
from tests.test_utilities.virtuals_core import enter_safe_mode, running_core
from tests.v1_golden.harness import Step, build_app, replay

SLOW = Preset(name="Slow", config={"speed": 0.5})
BIRD = VirtualIdStr("dj bird")


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


@pytest.fixture
def presets(ledfx: MagicMock) -> PresetManager:
    """The core's PresetManager, with one user preset for rainbow."""
    ledfx.config.user_presets["rainbow"] = {"slow": SLOW.model_copy()}
    return ledfx.presets


def user_presets(ledfx: MagicMock) -> dict[str, dict[str, Preset]]:
    return ledfx.config.user_presets


def test_presets_of_lists_reset_then_the_built_in_then_the_users(
    presets: PresetManager,
) -> None:
    listed = presets.presets_of("rainbow")

    assert [(preset.id, preset.builtin) for preset in listed] == [
        ("reset", True),
        ("cascade", True),
        ("crawl", True),
        ("faded", True),
        ("gentle", True),
        ("slow-roll", True),
        ("slow", False),
    ]
    assert listed[-1].name == "Slow"


def test_presets_of_fills_in_the_settings_a_preset_leaves_out(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    defaults = generate_default_config(ledfx.effects, "rainbow")

    listed = {preset.id: preset for preset in presets.presets_of("rainbow")}

    assert listed["reset"].config == defaults
    assert listed["slow"].config == {**defaults, "speed": 0.5}


def test_the_defaults_of_an_effect_stay_when_a_caller_changes_its_copy(
    ledfx: MagicMock,
) -> None:
    """They are worked out once for every caller."""
    defaults = generate_default_config(ledfx.effects, "rainbow")
    changed = generate_default_config(ledfx.effects, "rainbow")
    changed["speed"] = 5.0

    assert generate_default_config(ledfx.effects, "rainbow") == defaults


def test_presets_of_changes_no_stored_or_built_in_preset(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    stored_before = copy.deepcopy(ledfx_presets)
    # A setting that the effect has got since the preset was written.
    del ledfx_presets["rainbow"]["cascade"]["config"]["blur"]
    try:
        presets.presets_of("rainbow")
        assert "blur" not in ledfx_presets["rainbow"]["cascade"]["config"]
        assert user_presets(ledfx)["rainbow"]["slow"] == SLOW
    finally:
        ledfx_presets["rainbow"] = stored_before["rainbow"]


def test_matching_finds_the_first_preset_with_these_settings(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    ledfx.config.user_presets["single_color"] = {
        "mine": Preset(name="Mine", config={"color": "#123456"})
    }
    presets.apply(BIRD, "single_color", "red")
    _, red = ledfx.virtuals.running_effect(BIRD)

    built_in = presets.matching("single_color", red.as_dict())
    users = presets.matching("single_color", {"color": "#123456"})

    assert built_in is not None
    assert (built_in.id, built_in.builtin) == ("red", True)
    assert users is not None
    assert (users.id, users.builtin) == ("mine", False)
    assert presets.matching("single_color", {"color": "#654321"}) is None


def test_a_preset_of_a_single_colour_shows_the_colour_it_is_named_after() -> None:
    """Orange was yellow, so nobody could tell which of the two a light had."""
    shown = {
        preset_id: preset["config"]["color"]
        for preset_id, preset in ledfx_presets["single_color"].items()
        if preset_id in LEDFX_COLORS
    }
    assert "orange" in shown
    assert shown == {preset_id: LEDFX_COLORS[preset_id] for preset_id in shown}


def test_every_built_in_preset_starts_with_the_settings_it_lists(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    """One that starts with others never shows as active: not on the virtual,
    nor for a scene's entry."""
    different = []
    for effect_type in ledfx.effects.types():
        for preset in presets.presets_of(effect_type):
            if not preset.builtin:
                continue
            presets.apply(BIRD, effect_type, preset.id)
            _, running_config = ledfx.virtuals.running_effect(BIRD)
            if not configs_match(preset.config, running_config):
                different.append((effect_type, preset.id))

    assert different == []


def test_matching_takes_a_setting_left_out_for_its_default(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    presets.apply(BIRD, "rainbow", "slow")
    _, running_config = ledfx.virtuals.running_effect(BIRD)

    # The preset stores its speed alone; the effect runs with every setting.
    of_the_running_effect = presets.matching("rainbow", running_config.as_dict())
    of_the_speed_alone = presets.matching("rainbow", {"speed": 0.5})
    of_no_setting = presets.matching("rainbow", {})

    assert of_the_running_effect is not None
    assert of_the_running_effect.id == "slow"
    assert of_the_speed_alone is not None
    assert of_the_speed_alone.id == "slow"
    assert of_no_setting is not None
    assert of_no_setting.id == "reset"


def test_no_preset_matches_an_effect_type_that_is_gone(
    presets: PresetManager,
) -> None:
    assert presets.matching("nosuchtype", {"speed": 1}) is None


def test_apply_starts_the_effect_with_the_presets_settings(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    virtual = presets.apply(BIRD, "rainbow", "slow")

    assert virtual is ledfx.virtuals.get_or_raise(BIRD)
    effect_type, config = ledfx.virtuals.running_effect(BIRD)
    assert effect_type == "rainbow"
    assert config.as_dict()["speed"] == 0.5


def test_apply_takes_the_preset_from_the_category_asked_for(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    ledfx.config.user_presets["single_color"] = {
        "red": Preset(name="Red", config={"color": "#aa0000"})
    }

    presets.apply(BIRD, "single_color", "red", "user_presets")

    assert ledfx.virtuals.running_effect(BIRD)[1].as_dict()["color"] == "#aa0000"


def test_apply_changes_nothing_when_there_is_no_such_preset(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    with pytest.raises(NotFound):
        presets.apply(BIRD, "rainbow", "no-such-preset")

    with pytest.raises(Conflict):  # no effect runs
        ledfx.virtuals.running_effect(BIRD)


def test_save_running_effect_stores_its_settings(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    presets.apply(BIRD, "rainbow", "slow")

    preset_id = presets.save_running_effect(BIRD, "Mine")

    saved = user_presets(ledfx)["rainbow"][preset_id]
    assert saved.name == "Mine"
    assert saved.config == ledfx.virtuals.running_effect(BIRD)[1].as_dict()


def test_save_running_effect_refuses_when_no_effect_runs(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    with pytest.raises(Conflict):
        presets.save_running_effect(BIRD, "Mine")

    # Nor while the last one fades out.
    presets.apply(BIRD, "rainbow", "slow")
    ledfx.virtuals.clear_effect(BIRD)
    with pytest.raises(Conflict):
        presets.save_running_effect(BIRD, "Mine")
    assert list(user_presets(ledfx)["rainbow"]) == ["slow"]


def test_create_or_replace_stores_a_preset_under_a_new_id(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    preset_id = presets.create_or_replace("rainbow", "My Rainbow", {"speed": 2.0})

    assert is_id(IdKind.USER_PRESET, preset_id)
    assert user_presets(ledfx)["rainbow"][preset_id] == Preset(
        name="My Rainbow", config={"speed": 2.0}
    )
    ledfx.config_store.request_save.assert_called_once()


def test_create_or_replace_replaces_the_preset_with_that_id(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    presets.create_or_replace("rainbow", "SLOW", {"speed": 0.1})

    assert user_presets(ledfx)["rainbow"] == {
        "slow": Preset(name="SLOW", config={"speed": 0.1})
    }


def test_rename_keeps_the_id_and_settings(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    presets.update("rainbow", "slow", name="Very Slow")

    assert user_presets(ledfx)["rainbow"] == {
        "slow": Preset(name="Very Slow", config={"speed": 0.5})
    }
    ledfx.config_store.request_save.assert_called_once()


def test_delete_keeps_the_effects_empty_entry(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    presets.delete("rainbow", "slow")

    # v1 tells an effect with no entry from one whose presets are all gone.
    assert user_presets(ledfx)["rainbow"] == {}
    ledfx.config_store.request_save.assert_called_once()


@pytest.mark.parametrize(
    ("effect_type", "preset_id"), [("rainbow", "fast"), ("single_color", "slow")]
)
def test_rename_and_delete_raise_not_found_for_a_missing_preset(
    ledfx: MagicMock, presets: PresetManager, effect_type: str, preset_id: str
) -> None:
    with pytest.raises(NotFound):
        presets.update(effect_type, preset_id, name="X")
    with pytest.raises(NotFound):
        presets.delete(effect_type, preset_id)

    ledfx.config_store.request_save.assert_not_called()


def test_safe_mode_refuses_every_change_and_changes_nothing(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    enter_safe_mode(ledfx)

    with pytest.raises(SafeMode):
        presets.create_or_replace("rainbow", "New", {})
    with pytest.raises(SafeMode):
        presets.update("rainbow", "slow", name="Renamed")
    with pytest.raises(SafeMode):
        presets.delete("rainbow", "slow")

    assert user_presets(ledfx) == {"rainbow": {"slow": SLOW}}
    ledfx.config_store.request_save.assert_not_called()


def test_resolve_finds_built_in_then_user_presets(presets: PresetManager) -> None:
    assert presets.resolve("rainbow", "slow") == {"speed": 0.5}
    assert presets.resolve("rainbow", "slow", category="ledfx_presets") is None
    reset = presets.resolve("rainbow", "reset")
    assert reset is not None
    assert reset["speed"] == 1.0
    assert presets.resolve("rainbow", "no-such-preset") is None


ENDPOINTS: tuple[type[RestEndpoint], ...] = (
    PresetsEndpoint,
    PresetDeleteEndpoint,
    VirtualPresetsEndpoint,
)

# Each v1 request that creates, renames or deletes a user preset.
V1_PRESET_WRITES: dict[str, Step] = {
    "save running effect": (
        "POST",
        "/api/virtuals/dj%20bird/presets",
        {"name": "New"},
    ),
    "rename": (
        "PUT",
        "/api/effects/rainbow/presets",
        {"category": "user_presets", "preset_id": "slow", "name": "Renamed"},
    ),
    "delete": (
        "DELETE",
        "/api/effects/rainbow/presets",
        {"category": "user_presets", "preset_id": "slow"},
    ),
    "delete by id": ("DELETE", "/api/effects/rainbow/presets/slow", None),
}


@pytest.mark.parametrize(
    "step", list(V1_PRESET_WRITES.values()), ids=list(V1_PRESET_WRITES)
)
async def test_v1_preset_writes_are_refused_in_safe_mode(
    ledfx: MagicMock, presets: PresetManager, step: Step
) -> None:
    """They go through the PresetManager's safe-mode check: a change that
    could never be saved is refused, not made in memory only."""
    ledfx.virtuals.set_effect("dj bird", "rainbow", None)
    enter_safe_mode(ledfx)
    ledfx.config_store.request_save.reset_mock()

    records = await replay(build_app(ledfx, ENDPOINTS), [step])

    assert records == [
        {
            "request": list(step),
            "status": 200,
            "body": '{"status": "failed", "payload": {"type": "error", "reason": '
            '"Config changes are disabled in safe mode: config.json is not '
            'valid JSON"}}',
        }
    ]
    assert user_presets(ledfx) == {"rainbow": {"slow": SLOW}}
    ledfx.config_store.request_save.assert_not_called()
