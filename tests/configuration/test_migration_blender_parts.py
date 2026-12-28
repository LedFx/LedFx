"""Blenders get parts of their own (schema_version 18 -> 19)."""

import copy
import json
import logging
from collections.abc import Callable
from pathlib import Path

import pytest

from ledfx.configuration.migrations import (
    CURRENT_SCHEMA_VERSION,
    blender_parts,
    run_migrations,
)
from ledfx.configuration.migrations.blender_parts import (
    CAN_BE_PARTS,
    HEARS_THE_RANGE,
    TWO_DIMENSIONAL,
    give_blenders_parts,
    recovery_with_parts,
)
from ledfx.configuration.migrations.new_ids import computed_id
from ledfx.configuration.migrations.report import GoneLight, MigrationReport
from ledfx.configuration.store import QUARANTINE_FILE_NAME, ConfigStore
from ledfx.consts import SILENCE_RECOVERY_FILE_NAME
from ledfx.effects import EffectRegistry
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.twod import Twod
from ledfx.ids import IdKind
from tests.test_utilities.fake_ledfx import fake_ledfx

Raw = dict[str, object]

# The id that "wall" of LedFx 2 got (new_ids).
WALL, STRIP = computed_id(IdKind.VIRTUAL, "wall", set()), "vrt_str1p000"
MASK, FRONT, BACK = "vrt_mask0000", "vrt_fr0nt000", "vrt_back0000"
RED: Raw = {"type": "single_color", "config": {"color": "#ff0000"}}
BLACK: Raw = {"type": "single_color", "config": {"color": "#000000"}}
FIRE: Raw = {"type": "fire", "config": {"speed": 0.2}}
TEXT: Raw = {"type": "texter2d", "config": {"text": "LedFx", "brightness": 0.5}}
RAINBOW: Raw = {"type": "rainbow", "config": {}}


# As the page of LedFx 2 made them. It called them "<id of the Blender's light>-mask".
ICONS = {
    "mask": "mdi:guy-fawkes-mask",
    "foreground": "mdi:star",
    "background": "mdi:wallpaper",
}


def at(value: object, *path: str | int) -> object:
    """What is there in a config."""
    for step in path:
        if isinstance(value, list):
            assert isinstance(step, int)
            value = value[step]
        else:
            assert isinstance(value, dict)
            value = value[step]
    return value


def at_dict(value: object, *path: str | int) -> Raw:
    found = at(value, *path)
    assert isinstance(found, dict)
    return found


def another(light_id: str, fit: str = "stretch") -> Raw:
    return {"type": "another_light", "config": {"virtual_id": light_id, "fit": fit}}


def blender(**settings: object) -> Raw:
    """As LedFx 2.2.1 stores it."""
    ids = {"mask": MASK, "foreground": FRONT, "background": BACK}
    fits = {f"{name}_stretch": "2d full" for name in ids}
    config = {"invert_mask": False, "mask_cutoff": 1.0, **ids, **fits, **settings}
    return {"type": "blender", "config": config}


def light(light_id: str, name: str, effect: Raw | None, **config: object) -> Raw:
    """A light with a device of its own, 8 rows of 8."""
    device = f"dev_{light_id[4:]}"
    return {
        "id": light_id,
        "config": {"name": name, "rows": 8, **config},
        "segments": [[device, 0, 63, False]],
        "is_device": device,
        "auto_generated": False,
        "active": effect is not None,
        "effect": effect,
        "effects": {}
        if effect is None
        else {str(effect["type"]): copy.deepcopy(effect)},
    }


def for_blender(light_id: str, role: str, effect: Raw | None, **config: object) -> Raw:
    return light(light_id, f"wall-{role}", effect, icon_name=ICONS[role], **config)


def blender_with(parts: Raw) -> Raw:
    config = {"invert_mask": False, "mask_cutoff": 1.0}
    return {"type": "blender", "config": config, "parts": parts}


class Setup:
    """A wall whose Blender has the three lights that the page of LedFx 2 made for it,
    and a strip."""

    def __init__(self) -> None:
        self.lights = {
            WALL: light(WALL, "Wall", blender()),
            MASK: for_blender(MASK, "mask", FIRE),
            FRONT: for_blender(FRONT, "foreground", TEXT),
            BACK: for_blender(BACK, "background", RED),
            STRIP: light(STRIP, "Strip", RAINBOW),
        }
        self.dummies = {MASK, FRONT, BACK}
        self.others: Raw = {"scenes": {}, "user_presets": {}}
        self.report = MigrationReport()

    def config_of(self, light_id: str) -> Raw:
        config = self.lights[light_id]["config"]
        assert isinstance(config, dict)
        return config

    def scene(self, name: str, **lights: Raw) -> None:
        scenes = self.others["scenes"]
        assert isinstance(scenes, dict)
        entries = {IDS[key]: copy.deepcopy(entry) for key, entry in lights.items()}
        scenes[f"scn_{name}"] = {"name": name, "virtuals": entries}

    def preset(self, effect_type: str, preset_id: str, config: object) -> None:
        presets = self.others["user_presets"]
        assert isinstance(presets, dict)
        presets.setdefault(effect_type, {})[preset_id] = {
            "name": "P",
            "config": copy.deepcopy(config),
        }

    def raw(self) -> Raw:
        return {
            "schema_version": 18,
            "devices": [
                {
                    "id": entry["is_device"],
                    "type": "dummy" if light_id in self.dummies else "ddp",
                    "config": {
                        "name": light_id,
                        "pixel_count": 64,
                        "ip_address": "127.0.0.1",
                    },
                }
                for light_id, entry in self.lights.items()
            ],
            "virtuals": list(self.lights.values()),
            **self.others,
        }

    def converted(self) -> "Converted":
        raw = self.raw()
        before = copy.deepcopy(raw)
        out = give_blenders_parts(raw, self.report)
        assert raw == before
        again = MigrationReport()
        assert give_blenders_parts(out, again) == out
        assert again.is_empty
        assert not any(f'"{name}_stretch"' in json.dumps(out) for name in ICONS)
        return Converted(out)


IDS = {"wall": WALL, "mask": MASK, "front": FRONT, "back": BACK, "strip": STRIP}


class Converted:
    def __init__(self, raw: Raw) -> None:
        self.raw = raw
        self.lights = by_id(raw, "virtuals")
        self.devices = set(by_id(raw, "devices"))

    def parts(self, light_id: str = WALL) -> Raw:
        """Those of its effect now."""
        return parts_of(self.lights[light_id]["effect"])

    def scene(self, name: str) -> object:
        return at(self.raw, "scenes", f"scn_{name}", "virtuals")

    def scene_parts(self, name: str) -> Raw:
        return parts_of(at(self.scene(name), WALL))

    def preset(self) -> object:
        return at(self.raw, "user_presets", "blender", "pst_mix")


def parts_of(stored: object) -> Raw:
    assert isinstance(stored, dict)
    return stored.get("parts", {})


def by_id(raw: Raw, section: str) -> dict[str, Raw]:
    stored = raw[section]
    assert isinstance(stored, list)
    return {str(entry["id"]): entry for entry in stored}


@pytest.fixture
def setup(caplog: pytest.LogCaptureFixture) -> Setup:
    caplog.set_level(logging.INFO)
    return Setup()


def why_it_stays(caplog: pytest.LogCaptureFixture, light_id: str) -> str:
    """From the log, which has one line for it."""
    stays = f"({light_id}) stays beside its Blender: "
    [line] = [line for line in caplog.messages if stays in line]
    return line.split(stays)[1]


# ---- the usual setup ----


def test_the_three_lights_go_into_the_blender(setup: Setup) -> None:
    out = setup.converted()
    effect = blender_with({"mask": FIRE, "foreground": TEXT, "background": RED})
    assert out.lights[WALL]["effect"] == effect
    assert out.lights[WALL]["effects"] == {"blender": effect}
    assert set(out.lights) == {WALL, STRIP}
    assert out.devices == {f"dev_{WALL[4:]}", "dev_str1p000"}


def test_nothing_is_to_do_then(setup: Setup) -> None:
    setup.converted()
    assert setup.report.is_empty
    assert set(setup.report.gone_lights) == {MASK, FRONT, BACK}


def test_a_scene_keeps_what_it_showed_on_them(setup: Setup) -> None:
    setup.scene("Party", wall=blender(), mask=RED, front=RAINBOW, back=FIRE)
    setup.scene("Calm", wall=RED, mask=RED, front=RED, back=RED)
    setup.scene("Legacy", wall=blender(), mask={}, front=TEXT, back=RED)
    out = setup.converted()
    party: Raw = {"mask": RED, "foreground": RAINBOW, "background": FIRE}
    assert out.scene_parts("Party") == party
    assert out.scene("Party") == {WALL: blender_with(party)}
    assert out.scene("Calm") == {WALL: RED}
    # It didn't set the mask, so that has the look of now.
    assert out.scene_parts("Legacy") == out.parts()


@pytest.mark.parametrize("action", ["stop", "forceblack"])
def test_a_scene_that_stops_one(setup: Setup, action: str) -> None:
    setup.scene("Party", wall=blender(), mask={"action": action})
    assert setup.converted().scene_parts("Party") == {
        "mask": BLACK,
        "foreground": TEXT,
        "background": RED,
    }


def test_a_scene_with_a_preset_for_one(setup: Setup) -> None:
    setup.preset("fire", "pst_mine", {"speed": 0.9})
    named: Raw = {"type": "fire", "action": "activate", "preset": "pst_mine"}
    setup.scene("Mine", wall=blender(), mask=named)
    setup.scene("Reset", wall=blender(), mask={**named, "preset": "reset"})
    setup.scene("Gone", wall=blender(), mask={**named, "preset": "pst_gone"})
    built_in: Raw = {"type": "bleep", "action": "activate", "preset": "pipe"}
    setup.scene("Built in", wall=blender(), mask=built_in)
    out = setup.converted()

    masks = {name: out.scene_parts(name)["mask"] for name in ("Mine", "Reset", "Gone")}
    assert masks["Mine"] == {"type": "fire", "config": {"speed": 0.9}}
    assert masks["Reset"] == masks["Gone"] == {"type": "fire", "config": {}}
    pipe = out.scene_parts("Built in")["mask"]
    assert at(pipe, "config", "scroll_time") == 1.0


def test_a_preset_has_a_copy_of_what_they_show_now(setup: Setup) -> None:
    setup.preset("blender", "pst_mix", blender()["config"])
    out = setup.converted()
    assert parts_of(out.preset()) == out.parts()
    assert at(out.preset(), "config") == {"invert_mask": False, "mask_cutoff": 1.0}


def test_a_scene_with_a_preset_of_the_blender(setup: Setup) -> None:
    """It loses the preset only where it showed something else on the lights."""
    setup.preset("blender", "pst_mix", blender(invert_mask=True)["config"])
    named: Raw = {"type": "blender", "action": "activate", "preset": "pst_mix"}
    setup.scene("Same", wall=named, mask=FIRE)
    setup.scene("Other", wall=named, mask=RED)
    out = setup.converted()
    assert out.scene("Same") == {WALL: named}
    assert at(out.scene("Other"), WALL) == {
        "type": "blender",
        "action": "activate",
        "config": {"invert_mask": True, "mask_cutoff": 1.0},
        "parts": {"mask": RED, "foreground": TEXT, "background": RED},
    }


def test_each_blender_that_shares_one_gets_its_own(setup: Setup) -> None:
    setup.lights[STRIP] = light(STRIP, "Strip", blender(background="", foreground=WALL))
    out = setup.converted()
    assert out.parts(STRIP) == {"mask": FIRE, "foreground": another(WALL)}
    assert out.parts(STRIP)["mask"] is not out.parts(WALL)["mask"]
    assert set(out.lights) == {WALL, STRIP}


def test_an_effect_from_before(setup: Setup) -> None:
    """The light shows something else now, and goes back to the Blender later."""
    setup.lights[WALL]["effect"] = RAINBOW
    out = setup.converted()
    assert out.lights[WALL]["effect"] == RAINBOW
    before = parts_of(at(out.lights[WALL], "effects", "blender"))
    assert before == {"mask": FIRE, "foreground": TEXT, "background": RED}


def test_the_page_stopped_them_when_the_blender_stopped(setup: Setup) -> None:
    setup.lights[WALL]["effect"] = RAINBOW
    setup.lights[MASK] |= {"effect": None, "last_effect": "fire", "active": False}
    out = setup.converted()
    before = parts_of(at(out.lights[WALL], "effects", "blender"))
    assert before == {"mask": FIRE, "foreground": TEXT, "background": RED}


def test_one_that_never_had_an_effect_leaves_the_part_open(setup: Setup) -> None:
    setup.lights[BACK] = for_blender(BACK, "background", None)
    out = setup.converted()
    assert out.parts() == {"mask": FIRE, "foreground": TEXT}
    assert BACK not in out.lights


# ---- the settings of the light ----


def test_a_dimmed_light(setup: Setup) -> None:
    """A Blender never dimmed a 2D effect with its light."""
    setup.config_of(FRONT)["max_brightness"] = 0.5
    out = setup.converted()
    assert out.parts()["foreground"] == TEXT


@pytest.mark.parametrize(
    ("wall", "front", "own", "becomes"),
    [(0, 0, 0, None), (1, 0, 0, 3), (0, 1, 1, 2), (3, 1, 2, 0), (2, 2, 1, 1)],
)
def test_turned_lights(
    setup: Setup, wall: int, front: int, own: int, becomes: int | None
) -> None:
    setup.config_of(WALL)["rotate"] = wall
    setup.config_of(FRONT)["rotate"] = front
    if own:
        setup.lights[FRONT]["effect"] = {**TEXT, "config": {"rotate": own}}
    setup.preset("blender", "pst_mix", blender()["config"])
    out = setup.converted()
    foreground = out.parts()["foreground"]
    settings = at(foreground, "config")
    assert isinstance(settings, dict)
    assert settings.get("rotate") == becomes
    assert parts_of(out.preset())["foreground"] == foreground
    assert out.parts()["mask"] == FIRE  # not 2D


# ---- those that stay ----


def test_a_light_with_leds_stays(setup: Setup) -> None:
    setup.dummies.remove(MASK)
    setup.lights[WALL]["effect"] = blender(mask_stretch="2d tile", background=STRIP)
    out = setup.converted()
    assert out.parts() == {
        "mask": another(MASK, "tile"),
        "foreground": TEXT,
        "background": another(STRIP),
    }
    assert MASK in out.lights
    assert setup.report.kept == []  # somebody chose it


def test_a_light_that_is_gone_keeps_its_id(setup: Setup) -> None:
    del setup.lights[MASK]
    assert setup.converted().parts()["mask"] == another(MASK)


def with_pads(setup: Setup) -> None:
    setup.others["venues"] = {"ven_1": {"name": "Bar", "virtual_ids": [MASK]}}


def with_dmx(setup: Setup) -> None:
    mapping = {"id": "dmx_1", "target_type": "virtual", "virtual_id": MASK}
    data = {"mappings": [mapping]}
    setup.others["integrations"] = [{"id": "int_1", "type": "dmx_input", "data": data}]


def with_qlc(setup: Setup) -> None:
    data: list[object] = [["effect_set", {"virtual_id": MASK}, True, {}]]
    setup.others["integrations"] = [{"id": "int_1", "type": "qlc", "data": data}]


def with_qlc_for_its_effect(setup: Setup) -> None:
    data: list[object] = [["effect_set", {"effect_type": "bands"}, False, {}]]
    setup.others["integrations"] = [{"id": "int_1", "type": "qlc", "data": data}]
    setup.scene("Bands", wall=blender(), mask={"type": "bands", "config": {}})


def dimmed(setup: Setup) -> None:
    setup.config_of(MASK)["max_brightness"] = 0.5


def with_now_playing(setup: Setup) -> None:
    setup.others["now_playing"] = {"track_text": {"virtual_ids": [MASK]}}


def with_radial(setup: Setup) -> None:
    radial: Raw = {"type": "radial", "config": {"source_virtual": MASK}}
    setup.lights[STRIP] = light(STRIP, "Strip", radial)


def with_radial_that_goes(setup: Setup) -> None:
    radial: Raw = {"type": "radial", "config": {"source_virtual": MASK}}
    setup.lights[FRONT] = for_blender(FRONT, "foreground", radial)


def in_another_light(setup: Setup) -> None:
    segments = [["dev_str1p000", 0, 9, False], ["dev_mask0000", 0, 9, False]]
    setup.lights[STRIP]["segments"] = segments


def chosen_later(setup: Setup) -> None:
    chosen: Raw = {"type": "blender", "config": {}, "parts": {"mask": another(MASK)}}
    setup.lights[STRIP] = light(STRIP, "Strip", chosen)


def larger(setup: Setup) -> None:
    setup.lights[MASK]["segments"] = [["dev_mask0000", 0, 127, False]]


def other_rows(setup: Setup) -> None:
    setup.config_of(MASK)["rows"] = 4


def other_groups(setup: Setup) -> None:
    setup.config_of(MASK)["grouping"] = 2


def shifted(setup: Setup) -> None:
    setup.config_of(MASK)["center_offset"] = 3


def other_frequencies(setup: Setup) -> None:
    setup.config_of(MASK)["frequency_max"] = 200
    setup.scene("Bands", wall=blender(), mask={"type": "bands", "config": {}})


def unknown_effect(setup: Setup) -> None:
    setup.lights[MASK] = for_blender(MASK, "mask", {"type": "eff_1", "config": {}})


def a_blender_itself(setup: Setup) -> None:
    inner = blender(mask=STRIP, foreground=STRIP, background=STRIP)
    setup.lights[MASK] = for_blender(MASK, "mask", inner)


def switched_off(setup: Setup) -> None:
    setup.lights[MASK]["active"] = False


def stopped(setup: Setup) -> None:
    setup.lights[MASK] |= {"effect": None, "last_effect": "fire"}


def in_a_scene_without_the_blender(setup: Setup) -> None:
    setup.scene("Red mask", mask=RED)


def in_a_scene_that_leaves_the_blender(setup: Setup) -> None:
    setup.scene("Red mask", mask=RED, wall={"action": "ignore"})


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (with_pads, "a set of pads"),
        (with_dmx, "an integration"),
        (with_qlc, "an integration"),
        (with_qlc_for_its_effect, "QLC+ waits"),
        (with_now_playing, "Now Playing"),
        (with_radial, "another effect"),
        (with_radial_that_goes, "another effect"),
        (in_another_light, "another light is made of it"),
        (chosen_later, "another Blender has it"),
        (larger, "another size"),
        (other_rows, "another size"),
        (other_groups, "another size"),
        (shifted, "shifted"),
        (dimmed, "a brightness of its own"),
        (other_frequencies, "other frequencies"),
        (unknown_effect, "can't run its effect"),
        (a_blender_itself, "can't run its effect"),
        (switched_off, "switched off"),
        (stopped, "switched off"),
        (in_a_scene_without_the_blender, 'but not "Wall"'),
        (in_a_scene_that_leaves_the_blender, 'the scene "Red mask"'),
    ],
)
def test_one_that_is_there_for_more_stays_as_it_is(
    setup: Setup,
    caplog: pytest.LogCaptureFixture,
    change: Callable[[Setup], None],
    why: str,
) -> None:
    change(setup)
    setup.scene("Party", wall=blender(), mask=FIRE)
    before = copy.deepcopy(setup.lights[MASK])
    out = setup.converted()
    assert out.parts()["mask"] == another(MASK)
    assert out.scene_parts("Party")["mask"] == another(MASK)
    assert at(out.scene("Party"), MASK) == FIRE
    assert "dev_mask0000" in out.devices
    if change is not a_blender_itself:
        assert out.lights[MASK] == before
    assert why in why_it_stays(caplog, MASK)
    assert setup.report.is_empty  # nothing looks different
    # The others went.
    assert out.parts()["background"] == RED


def renamed(setup: Setup) -> None:
    setup.config_of(MASK)["name"] = "Clouds"


def renamed_by_its_end(setup: Setup) -> None:
    setup.config_of(MASK)["name"] = "wall-mask 2"


def renamed_like_another_one(setup: Setup) -> None:
    """There is even a light of that name, with a Blender that shows other lights."""
    setup.config_of(STRIP)["name"] = "kitchen"
    setup.lights[STRIP]["effect"] = blender(mask=WALL, foreground="", background="")
    setup.config_of(MASK)["name"] = "kitchen-mask"


def another_icon(setup: Setup) -> None:
    setup.config_of(MASK)["icon_name"] = "mdi:star"


@pytest.mark.parametrize(
    "change", [renamed, renamed_by_its_end, renamed_like_another_one, another_icon]
)
def test_a_light_that_somebody_made_or_renamed_stays(
    setup: Setup, change: Callable[[Setup], None]
) -> None:
    change(setup)
    before = copy.deepcopy(setup.lights[MASK])
    out = setup.converted()
    assert out.parts()["mask"] == another(MASK)
    assert out.lights[MASK] == before
    assert setup.report.is_empty
    assert out.parts()["background"] == RED  # the others went


@pytest.mark.parametrize(
    ("name", "was_made_for_it"),
    [
        ("wall", True),  # its id in LedFx 2
        (WALL, True),  # its id now
        ("Living room", True),  # its name: so the old page does it since LedFx 3
        ("living room", False),
        ("", False),
        ("strip", False),
    ],
)
def test_the_name_that_the_page_gave_it(
    setup: Setup, name: str, was_made_for_it: bool
) -> None:
    setup.config_of(WALL)["name"] = "Living room"
    setup.config_of(MASK)["name"] = f"{name}-mask"
    out = setup.converted()
    assert (MASK not in out.lights) == was_made_for_it
    assert out.parts()["mask"] == (FIRE if was_made_for_it else another(MASK))


def test_the_lights_of_an_old_file_go_too() -> None:
    """From the ids of LedFx 2 on."""
    raw = Setup().raw()
    old = json.dumps(raw).replace(WALL, "wall")
    for role, light_id in (("mask", MASK), ("foreground", FRONT), ("background", BACK)):
        old = old.replace(light_id, f"wall-{role}")
    out = Converted(run_migrations({**json.loads(old), "schema_version": 10}))
    assert set(out.lights) == {WALL, computed_id(IdKind.VIRTUAL, STRIP, set())}
    assert [at(part, "type") for part in out.parts().values()] == [
        "fire",
        "texter2d",
        "single_color",
    ]


def test_blenders_of_different_sizes_share_one(
    setup: Setup, caplog: pytest.LogCaptureFixture
) -> None:
    """It has the size of the first, so its own size isn't why."""
    setup.lights[STRIP] = light(STRIP, "Strip", blender(), rows=1)
    assert setup.converted().parts()["mask"] == another(MASK)
    assert why_it_stays(caplog, MASK) == "Blenders of different sizes use it"


def test_one_that_cannot_be_read_does_not_hold_up_the_rest(
    setup: Setup, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def raises(light_to_read: Raw) -> tuple[int, float, float]:
        if light_to_read["id"] == MASK:
            raise TypeError("the password")
        return shape(light_to_read)

    shape = blender_parts.shape_of
    monkeypatch.setattr(blender_parts, "shape_of", raises)
    setup.scene("Party", wall=blender(), mask=FIRE, back=RAINBOW)
    out = setup.converted()
    kept = {"mask": another(MASK), "foreground": TEXT}
    assert out.parts() == {**kept, "background": RED}
    assert out.scene_parts("Party") == {**kept, "background": RAINBOW}
    [error] = [each for each in caplog.records if each.levelno == logging.ERROR]
    assert MASK in error.getMessage()
    assert "the password" not in caplog.text


DAMAGE: list[object] = [None, [], "wide", float("nan"), {"a": 1}]


@pytest.mark.parametrize("damage", DAMAGE)
@pytest.mark.parametrize("part", ["config", "segments", "effect", "effects", "active"])
def test_a_damaged_light_does_not_stop_the_update(
    setup: Setup, part: str, damage: object
) -> None:
    setup.scene("Party", wall=blender(), mask=FIRE, back=RAINBOW)
    setup.lights[MASK][part] = damage
    out = setup.converted()
    assert out.parts()["foreground"] == TEXT
    assert out.scene_parts("Party")["background"] == RAINBOW


@pytest.mark.parametrize("damage", DAMAGE)
@pytest.mark.parametrize(
    "setting", ["rows", "rotate", "max_brightness", "grouping", "name", "mapping"]
)
def test_a_damaged_setting_does_not_stop_the_update(
    setup: Setup, setting: str, damage: object
) -> None:
    setup.config_of(MASK)[setting] = damage
    assert setup.converted().parts()["foreground"] == TEXT


@pytest.mark.parametrize("damage", ["1", float("nan")])
@pytest.mark.parametrize(
    "setting",
    [
        "rows",
        "rotate",
        "max_brightness",
        "grouping",
        "center_offset",
        "frequency_min",
        "frequency_max",
    ],
)
@pytest.mark.parametrize("light_id", [WALL, MASK])
def test_a_light_whose_settings_it_cannot_read_stays(
    setup: Setup,
    caplog: pytest.LogCaptureFixture,
    light_id: str,
    setting: str,
    damage: object,
) -> None:
    setup.config_of(light_id)[setting] = damage
    out = setup.converted()
    assert MASK in out.lights
    assert out.parts()["mask"] == another(MASK)
    assert why_it_stays(caplog, MASK) == "one of the settings can't be read"


def test_an_effect_whose_turn_it_cannot_read(
    setup: Setup, caplog: pytest.LogCaptureFixture
) -> None:
    text: Raw = {"type": "texter2d", "config": {"text": "LedFx", "rotate": "1"}}
    setup.lights[FRONT] = for_blender(FRONT, "foreground", text, rotate=1)
    assert setup.converted().parts()["foreground"] == another(FRONT)
    assert why_it_stays(caplog, FRONT) == "one of the settings can't be read"


def test_what_does_not_matter_for_its_effect(setup: Setup) -> None:
    """Fire hears no frequencies of the light, and a 2D effect isn't shifted."""
    setup.config_of(MASK)["frequency_max"] = 200
    setup.config_of(FRONT)["center_offset"] = 3
    # It always shows the same on it.
    setup.scene("Fire", mask=FIRE)
    out = setup.converted()
    assert set(out.lights) == {WALL, STRIP}
    assert out.scene("Fire") == {}


def test_only_a_preset_uses_it(setup: Setup, caplog: pytest.LogCaptureFixture) -> None:
    setup.lights[WALL] = light(WALL, "Wall", RAINBOW)
    setup.preset("blender", "pst_mix", blender()["config"])
    out = setup.converted()
    assert MASK in out.lights
    assert "no light has that Blender now" in why_it_stays(caplog, MASK)


def test_a_preset_for_lights_that_are_turned_differently(
    setup: Setup, caplog: pytest.LogCaptureFixture
) -> None:
    setup.preset("blender", "pst_mix", blender()["config"])
    setup.lights[STRIP] = light(STRIP, "Strip", blender(), rotate=1)
    setup.converted()
    assert "turned in different ways" in why_it_stays(caplog, FRONT)


# ---- what is damaged ----


@pytest.mark.parametrize(
    "raw",
    [
        {},
        {"virtuals": None, "scenes": [], "user_presets": {"blender": []}},
        {"virtuals": [1, {}, {"id": 3}, {"id": "a", "effect": {"type": "blender"}}]},
        {"virtuals": [{"id": "a", "effect": {"type": "blender", "config": None}}]},
        {"scenes": {"a": None, "b": {"virtuals": {"c": {"type": "blender"}}}}},
    ],
)
def test_what_it_cannot_read_stays(raw: Raw) -> None:
    report = MigrationReport()
    assert give_blenders_parts(raw, report) == raw
    assert report.is_empty


@pytest.mark.parametrize("damage", [None, [], {"a": 1}])
@pytest.mark.parametrize("section", ["devices", "virtuals", "scenes", "integrations"])
def test_an_entry_with_a_damaged_id_does_not_stop_the_update(
    setup: Setup, section: str, damage: object
) -> None:
    raw = setup.raw()
    others = raw.get(section, [])
    broken: list[object] = [{"id": damage, "type": "dummy", "config": {}}]
    raw[section] = [*others, *broken] if isinstance(others, list) else broken
    out = Converted(give_blenders_parts(raw, MigrationReport()) | {"devices": []})
    assert out.parts()["foreground"] == TEXT


def test_settings_that_are_no_ids_go(setup: Setup) -> None:
    broken = blender(mask=None, foreground=3, background="", mask_stretch=[])
    setup.lights[WALL] = light(WALL, "Wall", broken)
    out = setup.converted()
    assert out.parts() == {}
    assert out.lights[WALL]["effect"] == {
        "type": "blender",
        "config": {"invert_mask": False, "mask_cutoff": 1.0},
    }


def test_a_name_with_half_an_emoji_can_be_logged(
    setup: Setup, caplog: pytest.LogCaptureFixture
) -> None:
    setup.config_of(MASK)["name"] = "Fire \ud83d-mask"
    shifted(setup)
    setup.converted()
    assert "Fire ?-mask" in caplog.text
    caplog.text.encode()


# ---- the effects that it knows ----


def test_it_knows_what_the_effects_are_like() -> None:
    """The lists are from when the step was made, so an effect that is new since then
    isn't in them. If this fails for an old one, it draws in another way now: leave the
    lists as they are, and take the effect out of here."""
    classes = EffectRegistry(fake_ledfx()).classes()
    known = {name: classes[name] for name in CAN_BE_PARTS}
    flat = {name for name, effect in known.items() if issubclass(effect, Twod)}
    assert flat == TWO_DIMENSIONAL
    # Only these can ask for the sound of their light's frequencies.
    assert all(issubclass(known[name], AudioReactiveEffect) for name in HEARS_THE_RANGE)


# ---- the files ----


def store(folder: Path, setup: Setup) -> ConfigStore:
    (folder / "config.json").write_text(json.dumps(setup.raw()), "utf-8")
    return ConfigStore.load(str(folder))


def recovery(folder: Path) -> Raw:
    return json.loads((folder / SILENCE_RECOVERY_FILE_NAME).read_text("utf-8"))


def saved(effect: Raw | None) -> Raw:
    """A light in the silence scene's file."""
    return {
        "active": effect is not None,
        "effect_type": effect and effect["type"],
        "effect_config": effect and effect["config"],
    }


def test_the_file_of_the_silence_scene(tmp_path: Path, setup: Setup) -> None:
    """It has what the lights showed before the silence."""
    setup.others["now_playing"] = {"track_text": {"virtual_ids": [BACK]}}
    lights = {
        WALL: saved(blender()),
        MASK: saved(RAINBOW),
        FRONT: saved(None),
        BACK: saved(RED),
        STRIP: saved(RAINBOW),
    }
    snapshot = {"version": 1, "phase": "active", "virtuals": lights}
    file = tmp_path / SILENCE_RECOVERY_FILE_NAME
    file.write_text(json.dumps(snapshot), "utf-8")

    store(tmp_path, setup)

    migrated = recovery(tmp_path)
    assert migrated["virtuals"] == {
        WALL: {
            **saved(blender_with({})),
            "effect_parts": {
                "mask": RAINBOW,
                "background": another(BACK),
            },
        },
        BACK: saved(RED),
        STRIP: saved(RAINBOW),
    }

    # LedFx was killed before it wrote config.json: the next start does it again.
    store(tmp_path, setup)
    assert recovery(tmp_path) == migrated


def test_a_light_that_the_file_of_the_silence_scene_lacks(
    tmp_path: Path, setup: Setup
) -> None:
    """Somebody changed it in the silence, so it stays as it is now. LedFx leaves such
    a light out of the file."""
    lights = {WALL: saved(blender()), MASK: saved(RAINBOW), STRIP: saved(RAINBOW)}
    setup.config_of(FRONT)["rotate"] = 1
    setup.lights[BACK]["active"] = False
    setup.lights[WALL] |= {"effect": RAINBOW, "effects": {"blender": blender()}}
    snapshot = {"version": 1, "phase": "active", "virtuals": lights}
    file = tmp_path / SILENCE_RECOVERY_FILE_NAME
    file.write_text(json.dumps(snapshot), "utf-8")

    assert {entry.id for entry in store(tmp_path, setup).data.virtuals} == {WALL, STRIP}

    turned = {"type": "texter2d", "config": {**at_dict(TEXT, "config"), "rotate": 1}}
    assert at(recovery(tmp_path), "virtuals", WALL, "effect_parts") == {
        "mask": RAINBOW,
        "foreground": turned,
    }


@pytest.mark.parametrize("damage", [None, [], "wide", {"a": 1}])
@pytest.mark.parametrize("part", ["effect_type", "effect_config", "active"])
def test_a_damaged_light_in_the_file_of_the_silence_scene(
    part: str, damage: object
) -> None:
    lights = {WALL: saved(blender()), MASK: saved(FIRE), FRONT: saved(TEXT)}
    lights[MASK][part] = damage
    gone = {light_id: GoneLight(0, None, 1) for light_id in (MASK, FRONT)}
    out = recovery_with_parts({"virtuals": lights}, gone, {})
    assert at(out, "virtuals", WALL, "effect_parts", "foreground") == TEXT


@pytest.mark.parametrize("snapshot", [None, [], {}, {"virtuals": 1}])
def test_a_file_of_the_silence_scene_that_it_cannot_read(snapshot: object) -> None:
    assert recovery_with_parts(snapshot, {}, {}) == snapshot


def test_loading_stores_the_parts_and_says_why_one_stays(
    tmp_path: Path, setup: Setup
) -> None:
    shifted(setup)
    loaded = store(tmp_path, setup)
    assert loaded.error is None
    assert not (tmp_path / QUARANTINE_FILE_NAME).exists()
    assert {entry.config.name for entry in loaded.data.virtuals} == {
        "Wall",
        "wall-mask",
        "Strip",
    }
    effect = loaded.data.virtuals[0].effect
    assert effect is not None
    assert effect.parts["foreground"].type == "texter2d"
    [report] = tmp_path.glob("config_migration_*")
    kept = json.loads(report.read_text("utf-8"))["kept"]
    assert [entry["code"] for entry in kept] == ["light_of_a_blender_stays"]
    stored = (tmp_path / "config.json").read_text("utf-8")
    assert json.loads(stored)["schema_version"] == CURRENT_SCHEMA_VERSION
    ConfigStore.load(str(tmp_path))
    assert (tmp_path / "config.json").read_text("utf-8") == stored


def test_the_blender_of_the_test_bed_of_2_2_1() -> None:
    """Its three lights are parts of one device with LEDs."""
    file = Path(__file__).parents[1] / "configs" / "release_2_2_1.json"
    out = Converted(run_migrations(json.loads(file.read_text("utf-8"))))
    ids = {at(entry, "config", "name"): key for key, entry in out.lights.items()}
    shown = [another(ids[name]) for name in ("Mask", "Front", "Back")]
    assert list(out.parts(ids["Wall"]).values()) == shown
