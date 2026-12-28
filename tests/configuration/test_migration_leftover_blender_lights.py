"""The last lights that LedFx 2 made for Blenders (schema_version 19 -> 20)."""

import copy
import json
import logging
from collections.abc import Callable
from pathlib import Path

import pytest

from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION, run_migrations
from ledfx.configuration.migrations.blender_parts import give_blenders_parts
from ledfx.configuration.migrations.leftover_blender_lights import (
    take_in_leftover_lights,
)
from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.store import ConfigStore
from ledfx.consts import SILENCE_RECOVERY_FILE_NAME
from tests.configuration.test_migration_blender_parts import (
    BACK,
    DAMAGE,
    FIRE,
    FRONT,
    MASK,
    RAINBOW,
    RED,
    STRIP,
    TEXT,
    WALL,
    Converted,
    Raw,
    Setup,
    a_blender_itself,
    another,
    another_icon,
    at,
    blender,
    blender_with,
    chosen_later,
    dimmed,
    in_a_scene_that_leaves_the_blender,
    in_a_scene_without_the_blender,
    in_another_light,
    larger,
    light,
    other_frequencies,
    other_groups,
    other_rows,
    parts_of,
    renamed,
    renamed_by_its_end,
    renamed_like_another_one,
    saved,
    shifted,
    stopped,
    switched_off,
    unknown_effect,
    with_dmx,
    with_now_playing,
    with_pads,
    with_qlc,
    with_qlc_for_its_effect,
    with_radial,
    with_radial_that_goes,
)

BANDS: Raw = {"type": "bands", "config": {}}
BUILT: Raw = {"type": "eff_1", "config": {"speed": 2.0}}


@pytest.fixture
def setup(caplog: pytest.LogCaptureFixture) -> Setup:
    caplog.set_level(logging.INFO)
    return Setup()


def of_rc1(setup: Setup) -> Raw:
    """What 3.0.0rc1 made of it: the setup at version 19."""
    raw = give_blenders_parts(setup.raw(), MigrationReport())
    return {**raw, "schema_version": 19}


def updated(setup: Setup) -> Converted:
    before = of_rc1(setup)
    kept = copy.deepcopy(before)
    out = take_in_leftover_lights(before, setup.report)
    assert before == kept
    assert take_in_leftover_lights(out, MigrationReport()) == out
    # Who comes from LedFx 2 gets the same, from both steps in one go.
    assert run_migrations(setup.raw()) == {
        **out,
        "schema_version": CURRENT_SCHEMA_VERSION,
    }
    return Converted(out)


def told(setup: Setup) -> list[tuple[str, str | None]]:
    """What the report has: the code and the id of each entry."""
    entries = (*setup.report.kept, *setup.report.removed)
    return [(entry["code"], (entry["thing"] or {}).get("id")) for entry in entries]


# ---- those that go into their Blender ----


def range_of_the_wall(setup: Setup) -> None:
    setup.config_of(WALL)["frequency_max"] = 200
    setup.lights[MASK]["effect"] = BANDS


def built_by_somebody(setup: Setup) -> None:
    """In 3.0.0rc1, the light was still there to choose it for."""
    setup.lights[MASK]["effect"] = copy.deepcopy(BUILT)
    setup.others["effect_definitions"] = {
        "eff_1": {"name": "Mine", "definition": {"nodes": "unread"}}
    }


def shared_by_another_size(setup: Setup) -> None:
    setup.lights[STRIP] = light(STRIP, "Strip", blender(), rows=1)


@pytest.mark.parametrize(
    ("change", "mask"),
    [
        (larger, FIRE),
        (other_rows, FIRE),
        (other_groups, FIRE),
        (dimmed, {"type": "fire", "config": {"speed": 0.2, "brightness": 0.5}}),
        (switched_off, FIRE),
        (stopped, FIRE),
        (range_of_the_wall, BANDS),
        (built_by_somebody, BUILT),
        (renamed_like_another_one, FIRE),
    ],
)
def test_the_effect_of_a_light_that_stayed_is_in_its_blender(
    setup: Setup, change: Callable[[Setup], None], mask: Raw
) -> None:
    change(setup)
    setup.scene("Party", wall=blender(), mask=RED, front=TEXT, back=RAINBOW)
    setup.preset("blender", "pst_mix", blender()["config"])
    assert at(of_rc1(setup), "virtuals", 0, "effect", "parts", "mask") == another(MASK)
    out = updated(setup)
    parts: Raw = {"mask": mask, "foreground": TEXT, "background": RED}
    assert out.parts() == parts_of(out.preset()) == parts
    in_party = out.scene_parts("Party")
    assert at(in_party["mask"], "type") == "single_color"
    assert in_party["background"] == RAINBOW
    party = out.scene("Party")
    assert isinstance(party, dict)
    assert set(party) == {WALL}
    assert set(out.lights) == {WALL, STRIP}
    assert "dev_mask0000" not in out.devices
    was_off = change in (switched_off, stopped)
    code = "blender_can_light_up_again" if was_off else "blender_took_in_its_lights"
    assert told(setup) == [(code, WALL)]


def test_a_scene_that_switched_the_light_on_was_not_dark(setup: Setup) -> None:
    larger(setup)
    switched_off(setup)
    setup.lights[WALL] = light(WALL, "Wall", RAINBOW)
    setup.scene("Party", wall=blender(), mask=RED)
    updated(setup)
    assert told(setup) == [("blender_took_in_its_lights", WALL)]


def test_the_report_names_no_light_that_goes(setup: Setup) -> None:
    """The mask had a Blender once, which showed the foreground. It is forgotten."""
    without_blender(setup)
    before = {
        "fire": FIRE,
        "blender": blender(mask=FRONT, foreground="", background=""),
    }
    setup.lights[MASK]["effects"] = before
    out = updated(setup)
    assert set(out.lights) == {WALL, STRIP}
    assert sorted(told(setup)) == sorted(
        ("unused_light_of_a_blender", light_id) for light_id in (MASK, FRONT, BACK)
    )


def test_the_report_names_the_light_that_stays(setup: Setup) -> None:
    """The mask had a Blender once too, and only that of the wall is still there."""
    larger(setup)
    setup.lights[MASK]["effects"] = {
        "fire": FIRE,
        "blender": blender(mask=FRONT, foreground="", background=""),
    }
    out = updated(setup)
    assert out.parts()["foreground"] == TEXT
    assert told(setup) == [("blender_took_in_its_lights", WALL)]


def test_blenders_that_share_one_get_a_copy_each(setup: Setup) -> None:
    shared_by_another_size(setup)
    out = updated(setup)
    assert out.parts(WALL) == out.parts(STRIP)
    assert out.parts(WALL) == {"mask": FIRE, "foreground": TEXT, "background": RED}
    assert set(out.lights) == {WALL, STRIP}
    assert told(setup) == [
        ("blender_took_in_its_lights", WALL),
        ("blender_took_in_its_lights", STRIP),
    ]


def test_one_that_was_chosen_in_rc1_goes_into_that_blender_too(setup: Setup) -> None:
    chosen_later(setup)
    out = updated(setup)
    assert out.parts()["mask"] == out.parts(STRIP)["mask"] == FIRE
    assert MASK not in out.lights


def test_only_a_preset_shows_it(setup: Setup) -> None:
    setup.lights[WALL] = light(WALL, "Wall", RAINBOW)
    setup.preset("blender", "pst_mix", blender()["config"])
    out = updated(setup)
    mixed = {"mask": FIRE, "foreground": TEXT, "background": RED}
    assert parts_of(out.preset()) == mixed
    assert set(out.lights) == {WALL, STRIP}
    assert told(setup) == [("blender_took_in_its_lights", "pst_mix")]


def test_a_scene_changes_what_only_a_preset_shows(setup: Setup) -> None:
    """Somebody chooses the preset, and then the scene."""
    setup.lights[WALL] = light(WALL, "Wall", RAINBOW)
    setup.preset("blender", "pst_mix", blender()["config"])
    setup.scene("Red mask", mask=RED)
    setup.scene("All", wall=RAINBOW, mask=RAINBOW, front=RED, back=RAINBOW)
    out = updated(setup)
    assert parts_of(out.preset()) == {
        "mask": another(MASK),
        "foreground": TEXT,
        "background": RED,
    }
    assert out.scene("Red mask") == {MASK: RED}
    assert set(out.lights) == {WALL, STRIP, MASK}
    assert told(setup) == [
        ("light_of_a_blender_stays", MASK),
        ("blender_took_in_its_lights", "pst_mix"),
    ]
    assert 'the scene "Red mask" changes it' in setup.report.kept[0]["reason"]


def test_a_dimmed_effect_that_was_dimmed_itself(setup: Setup) -> None:
    """The brightness of a light never counted for an effect with rows."""
    setup.lights[MASK]["effect"] = {"type": "fire", "config": {"brightness": 0.5}}
    setup.config_of(MASK)["max_brightness"] = 0.5
    setup.config_of(FRONT)["max_brightness"] = 0.5
    parts = updated(setup).parts()
    assert parts["mask"] == {"type": "fire", "config": {"brightness": 0.25}}
    assert parts["foreground"] == TEXT


def test_what_scenes_and_playlists_are_otherwise_stays(setup: Setup) -> None:
    larger(setup)
    setup.scene("Calm", wall=RED, mask=FIRE, strip=RAINBOW)
    playlist = {"id": "pl_1", "name": "P", "items": [{"scene_id": "scn_Calm"}]}
    setup.others["playlists"] = {"pl_1": playlist}
    setup.others["silence_scene"] = {"enabled": True, "scene_id": "scn_Calm"}
    out = updated(setup)
    assert out.scene("Calm") == {WALL: RED, STRIP: RAINBOW}
    assert out.raw["playlists"] == setup.others["playlists"]
    assert out.raw["silence_scene"] == setup.others["silence_scene"]


# ---- those that no Blender shows ----


def without_blender(setup: Setup) -> None:
    setup.lights[WALL] = light(WALL, "Wall", RAINBOW)


def test_lights_that_no_blender_shows_go(setup: Setup) -> None:
    without_blender(setup)
    setup.scene("Calm", wall=RED, mask=FIRE)
    out = updated(setup)
    assert set(out.lights) == {WALL, STRIP}
    assert out.devices == {f"dev_{WALL[4:]}", "dev_str1p000"}
    assert out.scene("Calm") == {WALL: RED}
    assert told(setup) == [
        ("unused_light_of_a_blender", light_id) for light_id in (MASK, FRONT, BACK)
    ]


# ---- those that stay ----


def own_frequencies(setup: Setup) -> None:
    other_frequencies(setup)
    setup.lights[MASK]["effect"] = BANDS


def built_and_turned(setup: Setup) -> None:
    built_by_somebody(setup)
    setup.config_of(MASK)["rotate"] = 1


def built_with_own_frequencies(setup: Setup) -> None:
    built_by_somebody(setup)
    setup.config_of(MASK)["frequency_max"] = 200


def repeated(setup: Setup) -> None:
    larger(setup)
    setup.lights[WALL] = light(WALL, "Wall", blender(mask_stretch="2d tile"))


def something_new(setup: Setup) -> None:
    """Of a version that doesn't exist yet."""
    larger(setup)
    setup.others["cues"] = [{"at": 3, "lights": {MASK: "on"}}]


def its_device_elsewhere(setup: Setup) -> None:
    larger(setup)
    setup.others["cues"] = {"device": "dev_mask0000"}


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (with_pads, "a set of pads uses it"),
        (with_dmx, "an integration uses it"),
        (with_qlc, "an integration uses it"),
        (with_qlc_for_its_effect, "QLC+ waits for its effect"),
        (with_now_playing, "it follows the song that plays"),
        (with_radial, "another light uses it"),
        (in_another_light, "another light uses it"),
        (something_new, "something else uses it"),
        (its_device_elsewhere, "something else uses it"),
        (shifted, "it shows its effect shifted"),
        (own_frequencies, "it hears its own part of the sound"),
        (repeated, "a Blender repeats its picture"),
        (unknown_effect, "LedFx doesn't know its effect"),
        (built_and_turned, "it is turned another way than its Blender"),
        (built_with_own_frequencies, "it hears its own part of the sound"),
        (a_blender_itself, "it has a Blender itself"),
        (in_a_scene_without_the_blender, 'the scene "Red mask" changes that light'),
        (in_a_scene_that_leaves_the_blender, 'but not "Wall", which has the Blender'),
    ],
)
def test_one_that_is_there_for_more_stays_as_it_is(
    setup: Setup, change: Callable[[Setup], None], why: str
) -> None:
    change(setup)
    before = copy.deepcopy(setup.lights[MASK])
    out = updated(setup)
    assert at(out.parts()["mask"], "config", "virtual_id") == MASK
    assert "dev_mask0000" in out.devices
    if change is not a_blender_itself:
        assert out.lights[MASK] == before
    assert told(setup) == [("light_of_a_blender_stays", MASK)]
    assert why in setup.report.kept[0]["reason"]
    assert out.parts()["background"] == RED  # the others went


@pytest.mark.parametrize("change", [with_pads, with_now_playing, something_new])
def test_one_that_no_blender_shows_stays_if_something_uses_it(
    setup: Setup, change: Callable[[Setup], None]
) -> None:
    without_blender(setup)
    change(setup)
    out = updated(setup)
    assert set(out.lights) == {WALL, STRIP, MASK}


def test_an_effect_that_moved_goes_on_showing_a_light(setup: Setup) -> None:
    with_radial_that_goes(setup)
    larger(setup)
    out = updated(setup)
    assert at(out.parts()["foreground"], "config", "source_virtual") == MASK
    assert set(out.lights) == {WALL, STRIP, MASK}


def on_leds(setup: Setup) -> None:
    setup.dummies.remove(MASK)


@pytest.mark.parametrize("change", [renamed, renamed_by_its_end, another_icon, on_leds])
def test_somebodys_own_light_is_left_alone(
    setup: Setup, change: Callable[[Setup], None]
) -> None:
    change(setup)
    larger(setup)
    before = copy.deepcopy(setup.lights[MASK])
    out = updated(setup)
    assert out.parts()["mask"] == another(MASK)
    assert out.lights[MASK] == before
    assert setup.report.is_empty


# ---- what is damaged ----


@pytest.mark.parametrize("damage", DAMAGE)
@pytest.mark.parametrize("part", ["config", "segments", "effect", "effects", "active"])
def test_a_damaged_light_holds_up_no_other(
    setup: Setup, part: str, damage: object
) -> None:
    dimmed(setup)
    setup.config_of(BACK)["max_brightness"] = 0.5
    setup.lights[MASK][part] = damage
    out = take_in_leftover_lights(of_rc1(setup), setup.report)
    background = at(out, "virtuals", 0, "effect", "parts", "background")
    half = {"color": "#ff0000", "brightness": 0.5}
    assert background == {"type": "single_color", "config": half}


@pytest.mark.parametrize("damage", ["1", float("nan")])
@pytest.mark.parametrize("setting", ["rows", "rotate", "max_brightness", "grouping"])
def test_one_whose_settings_it_cannot_read_stays(
    setup: Setup, setting: str, damage: object
) -> None:
    setup.config_of(MASK)[setting] = damage
    out = Converted(take_in_leftover_lights(of_rc1(setup), setup.report))
    assert out.parts()["mask"] == another(MASK)
    assert MASK in out.lights
    assert told(setup) == [("light_of_a_blender_stays", MASK)]


@pytest.mark.parametrize("damage", DAMAGE)
def test_a_blender_that_it_cannot_read_stays(setup: Setup, damage: object) -> None:
    raw = of_rc1(setup)
    broken = at(raw, "virtuals", 0, "effect")
    assert isinstance(broken, dict)
    broken["parts"] = {"mask": damage, "foreground": {"type": damage}}
    out = take_in_leftover_lights(raw, setup.report)
    # The NaN isn't equal to itself.
    assert repr(at(out, "virtuals", 0, "effect")) == repr(broken)


@pytest.mark.parametrize(
    "raw",
    [
        {},
        {"virtuals": None, "scenes": [], "user_presets": {"blender": []}},
        {"virtuals": [1, {}, {"id": 3}, {"id": "a", "effect": {"type": "blender"}}]},
        {"scenes": {"a": None, "b": {"virtuals": {"c": {"type": "blender"}}}}},
    ],
)
def test_what_it_cannot_read_stays(raw: Raw) -> None:
    report = MigrationReport()
    assert take_in_leftover_lights(raw, report) == raw
    assert report.is_empty


# ---- the files ----


def store(folder: Path, raw: Raw) -> ConfigStore:
    (folder / "config.json").write_text(json.dumps(raw), "utf-8")
    return ConfigStore.load(str(folder))


@pytest.mark.parametrize("version", [18, 19])
def test_the_page_can_say_it_once_and_the_backup_is_there(
    tmp_path: Path, setup: Setup, version: int
) -> None:
    larger(setup)
    with_now_playing(setup)
    setup.others["now_playing"] = {"track_text": {"virtual_ids": [BACK]}}
    raw = setup.raw() if version == 18 else of_rc1(setup)
    loaded = store(tmp_path, raw)
    assert loaded.error is None

    [backup] = tmp_path.glob("config_backup_VERSION_*.json")
    assert json.loads(backup.read_text("utf-8")) == raw
    named = loaded.data.migration_report
    assert named is not None
    report = json.loads((tmp_path / named.file).read_text("utf-8"))
    assert report["backup"] == backup.name
    codes = [entry["code"] for entry in (*report["kept"], *report["removed"])]
    assert codes == ["light_of_a_blender_stays", "blender_took_in_its_lights"]

    written = (tmp_path / "config.json").read_text("utf-8")
    again = ConfigStore.load(str(tmp_path))
    assert (tmp_path / "config.json").read_text("utf-8") == written
    assert again.data.migration_report == named
    assert len(list(tmp_path.glob("config_migration_*"))) == 1


@pytest.mark.parametrize("mask", [{**saved(RAINBOW), "active": False}, saved(None)])
def test_a_light_that_was_off_before_the_silence(
    tmp_path: Path, setup: Setup, mask: Raw
) -> None:
    """Its effect is in the Blender, as in config.json."""
    larger(setup)
    switched_off(setup)
    shown = {"mask": another(MASK), "foreground": TEXT, "background": RED}
    lights = {WALL: {**saved(blender_with({})), "effect_parts": shown}, MASK: mask}
    file = tmp_path / SILENCE_RECOVERY_FILE_NAME
    snapshot = {"version": 1, "phase": "active", "virtuals": lights}
    file.write_text(json.dumps(snapshot), "utf-8")
    store(tmp_path, of_rc1(setup))
    known = RAINBOW if mask["effect_type"] else FIRE
    parts = {"mask": known, "foreground": TEXT, "background": RED}
    after = json.loads(file.read_text("utf-8"))["virtuals"]
    assert after == {WALL: {**saved(blender_with({})), "effect_parts": parts}}


def test_the_file_of_the_silence_scene(tmp_path: Path, setup: Setup) -> None:
    """3.0.0rc1 wrote it, and somebody updated while the sound was off."""
    larger(setup)
    setup.config_of(BACK)["max_brightness"] = 0.5
    shown = {"mask": another(MASK), "background": another(BACK), "foreground": TEXT}
    lights = {
        WALL: {**saved(blender_with({})), "effect_parts": shown},
        MASK: saved(RAINBOW),
        BACK: saved(FIRE),
        STRIP: saved(RAINBOW),
    }
    file = tmp_path / SILENCE_RECOVERY_FILE_NAME
    snapshot = {"version": 1, "phase": "active", "virtuals": lights}
    file.write_text(json.dumps(snapshot), "utf-8")
    store(tmp_path, of_rc1(setup))
    dim_fire = {"type": "fire", "config": {"speed": 0.2, "brightness": 0.5}}
    assert json.loads(file.read_text("utf-8"))["virtuals"] == {
        WALL: {
            **saved(blender_with({})),
            "effect_parts": {
                "mask": RAINBOW,
                "background": dim_fire,
                "foreground": TEXT,
            },
        },
        STRIP: saved(RAINBOW),
    }
