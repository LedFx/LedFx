"""The step to the new names of three effect types."""

import json
import os
import re
from pathlib import Path

import pytest

from ledfx.configuration.migrations import run_migrations
from ledfx.configuration.migrations.effect_type_names import (
    NEW_NAMES,
    recovery_with_new_type_names,
    rename_effect_types,
)
from ledfx.configuration.migrations.report import MigrationReport, no_such
from ledfx.configuration.store import SILENCE_RECOVERY_FILE_NAME, ConfigStore
from tests.configuration.model_schema import _registry_by_kind

RED = {"color": "#ff0000"}
BLUE = {"color": "#0000ff"}


def renamed(raw: dict[str, object]) -> dict[str, object]:
    return rename_effect_types(raw, MigrationReport())


def effect(effect_type: str, config: dict[str, str] = RED) -> dict[str, object]:
    return {"type": effect_type, "config": config}


def stored(effect_type: str) -> dict[str, object]:
    """A config with the type in every place that can hold one."""
    return {
        "virtuals": [
            {
                "id": "strip",
                "effect": effect(effect_type),
                "effects": {
                    effect_type: effect(effect_type),
                    "rainbow": effect("rainbow"),
                },
                "last_effect": effect_type,
            }
        ],
        "scenes": {
            "party": {"name": "Party", "virtuals": {"strip": effect(effect_type)}}
        },
        "user_presets": {
            effect_type: {"mine": {"name": "Mine", "config": RED}},
            "rainbow": {"slow": {"name": "Slow", "config": {}}},
        },
        "integrations": [
            {
                "id": "desk",
                "type": "qlc",
                "data": [["effect_set", {"effect_type": effect_type}, True, {"1": 9}]],
            }
        ],
    }


@pytest.mark.parametrize(("old", "new"), NEW_NAMES.items())
def test_a_type_gets_its_new_name_wherever_it_is_stored(old: str, new: str) -> None:
    raw = stored(old)
    assert renamed(raw) == stored(new)
    assert raw == stored(old)
    # A second time, it changes nothing.
    assert renamed(stored(new)) == stored(new)


def test_the_report_names_the_presets_by_the_new_types() -> None:
    report = MigrationReport()
    report.ids["user_presets"] = {
        "singleColor": {"mine": "pst_0000000001"},
        "rainbow": {"slow": "pst_0000000002"},
    }
    path = "user_presets.multiBar.old.config.mask"
    report.add_removed(
        path,
        no_such("virtual"),
        {"kind": "user_preset", "id": "pst_0000000003", "effect_type": "multiBar"},
    )
    report.add_removed("startup_scene_id", no_such("scene"), None)

    rename_effect_types({}, report)

    assert report.ids["user_presets"] == {
        "single_color": {"mine": "pst_0000000001"},
        "rainbow": {"slow": "pst_0000000002"},
    }
    of_a_preset, of_ledfx = report.removed
    assert of_a_preset["path"] == path  # of the old file
    assert of_a_preset["thing"] is not None
    assert of_a_preset["thing"]["effect_type"] == "multi_bar"
    assert of_ledfx["thing"] is None


def test_the_other_types_keep_their_names() -> None:
    assert renamed(stored("real_strobe")) == stored("real_strobe")


def test_what_an_older_ledfx_stored_under_the_old_name_is_the_newer() -> None:
    """One that is run on a migrated file writes the old name beside the new."""
    raw: dict[str, object] = {
        "virtuals": [
            {
                "id": "strip",
                "effects": {
                    "singleColor": effect("singleColor", BLUE),
                    "single_color": effect("single_color", RED),
                },
            }
        ],
        "user_presets": {
            "singleColor": {
                "both": {"name": "Both", "config": BLUE},
                "later": {"name": "Later", "config": BLUE},
            },
            "single_color": {
                "both": {"name": "Both", "config": RED},
                "first": {"name": "First", "config": RED},
            },
        },
    }
    assert renamed(raw) == {
        "virtuals": [
            {"id": "strip", "effects": {"single_color": effect("single_color", BLUE)}}
        ],
        "user_presets": {
            "single_color": {
                "both": {"name": "Both", "config": BLUE},
                "first": {"name": "First", "config": RED},
                "later": {"name": "Later", "config": BLUE},
            }
        },
    }


@pytest.mark.parametrize(
    "raw",
    [
        {},
        {"virtuals": None, "scenes": [], "user_presets": 1, "integrations": "x"},
        {
            "virtuals": [None, {"effect": None, "effects": [], "last_effect": 3}],
            "scenes": {"a": None, "b": {"virtuals": None}, "c": {"virtuals": {"v": 1}}},
            "user_presets": {"rainbow": None},
            "integrations": [
                None,
                {"type": "qlc", "data": None},
                {"type": "qlc", "data": [None, [], ["effect_set", None, True, {}]]},
                {"type": "spotify", "data": {}},
            ],
        },
        {"virtuals": [{"effect": {"type": ["singleColor"]}}]},
    ],
)
def test_what_it_cannot_read_stays(raw: dict[str, object]) -> None:
    assert renamed(raw) == raw


def test_presets_that_cannot_be_read_do_not_hide_the_others() -> None:
    mine = {"mine": {"name": "Mine", "config": RED}}
    raw: dict[str, object] = {
        "user_presets": {"singleColor": None, "single_color": mine}
    }
    assert renamed(raw) == {"user_presets": {"single_color": mine}}


def test_what_the_silence_scene_puts_back_gets_the_new_name() -> None:
    def snapshot(effect_type: str | None) -> dict[str, object]:
        saved = {"effect_type": effect_type, "effect_config": RED}
        return {"version": 1, "virtuals": {"strip": saved, "odd": None}}

    migrated = recovery_with_new_type_names(snapshot("singleColor"))
    assert migrated == snapshot("single_color")
    assert recovery_with_new_type_names(migrated) == migrated
    assert recovery_with_new_type_names(snapshot(None)) == snapshot(None)
    for unreadable in (None, "text", {"virtuals": "text"}):
        assert recovery_with_new_type_names(unreadable) == unreadable


def test_a_file_of_the_version_before_gets_the_step(tmp_path: Path) -> None:
    raw = {"schema_version": 11, **stored("singleColor")}
    assert run_migrations(raw)["scenes"] == stored("single_color")["scenes"]

    (tmp_path / "config.json").write_text(json.dumps(raw))
    recovery = tmp_path / SILENCE_RECOVERY_FILE_NAME
    recovery.write_text(
        json.dumps({"virtuals": {"strip": {"effect_type": "singleColor"}}})
    )
    ConfigStore.load(str(tmp_path))
    assert json.loads(recovery.read_text()) == {
        "virtuals": {"strip": {"effect_type": "single_color"}}
    }


def test_every_effect_type_is_in_snake_case() -> None:
    """The type is the name of the module, and files hold it: a new effect with
    an odd one would need a step of its own to lose it."""
    types = [effect_type for effect_type, _effect in _registry_by_kind()["effects"]]
    assert set(NEW_NAMES.values()) <= set(types)
    assert [name for name in types if not re.fullmatch(r"[a-z][a-z0-9_]*", name)] == []


CONFIGS = os.path.join(os.path.dirname(__file__), "..", "configs")


@pytest.mark.parametrize(
    "name",
    ["hammer_test.json", "remapping_config.json", "release_2_2_1.json"],
)
def test_no_old_name_is_left_in_a_real_config(name: str) -> None:
    """Each has old names, so a place the step doesn't know shows here."""
    with open(os.path.join(CONFIGS, name), encoding="utf-8") as file:
        raw = json.load(file)
    assert any(f'"{old}"' in json.dumps(raw) for old in NEW_NAMES)
    text = json.dumps(renamed(raw))
    assert not any(f'"{old}"' in text for old in NEW_NAMES)
