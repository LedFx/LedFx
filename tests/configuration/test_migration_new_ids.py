"""The step to new ids: every stored thing gets an id that never changes, and what names
it follows. That no reference is forgotten is checked against the models in
test_migration_new_ids_is_complete.py."""

import copy
import json
from pathlib import Path

import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.lenient import lenient_validate
from ledfx.configuration.migrations.legacy import legacy_to_v1
from ledfx.configuration.migrations.new_ids import (
    computed_id,
    give_new_ids,
    recovery_with_new_ids,
)
from ledfx.configuration.migrations.palette import give_the_palette_ids
from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.migrations.v2 import v1_to_v2
from ledfx.configuration.migrations.v3 import v2_to_v3
from ledfx.configuration.migrations.v4 import v3_to_v4
from ledfx.configuration.migrations.v5 import v4_to_v5
from ledfx.configuration.models import LedFxConfig
from ledfx.devices.hue import HueDevice
from ledfx.ids import IdKind, is_id

Raw = dict[str, object]


def device(device_id: str, name: str, device_type: str = "e131") -> Raw:
    return {"id": device_id, "type": device_type, "config": {"name": name}}


def virtual(
    virtual_id: str,
    name: str,
    segments: list[list[object]] | None = None,
    **fields: object,
) -> Raw:
    entry: Raw = {"id": virtual_id, "config": {"name": name}, "is_device": False}
    return {**entry, "segments": segments or [], **fields}


def own_virtual(of_device: Raw, virtual_id: str | None = None) -> Raw:
    """The virtual an add makes for a device."""
    device_id = str(of_device["id"])
    config = of_device["config"]
    assert isinstance(config, dict)
    return virtual(
        virtual_id or device_id,
        config["name"],
        [[device_id, 0, 9, False]],
        is_device=device_id,
    )


class Migrated:
    """The result of the step: what is called what, by the old ids."""

    def __init__(self, raw: Raw) -> None:
        self.report = MigrationReport()
        self.raw = give_new_ids(raw, self.report)
        # As the store reads it: nothing may go to the quarantine.
        self.quarantined: list[str] = []
        config = lenient_validate(
            LedFxConfig, copy.deepcopy(self.raw), "", self._quarantine
        )
        assert config is not None
        self.config = config

    def _quarantine(self, path: str, _value: object, _errors: list[str]) -> None:
        self.quarantined.append(path)

    def virtual_ids(self) -> list[str]:
        return [entry.id for entry in self.config.virtuals]

    def virtual_names(self) -> list[str]:
        return [entry.config.name for entry in self.config.virtuals]

    def device_names(self) -> list[object]:
        return [entry.config["name"] for entry in self.config.devices]

    def segment_devices(self, position: int) -> list[object]:
        return [segment[0] for segment in self.config.virtuals[position].segments]

    def removed_paths(self) -> list[str]:
        return [removed["path"] for removed in self.report.removed]


# ---- ids ----


def test_each_kind_gets_ids_of_its_own_form() -> None:
    migrated = Migrated(
        {
            "devices": [device("strip", "Strip")],
            "virtuals": [virtual("strip", "Strip")],
            "integrations": [{"id": "qlc", "type": "qlc", "config": {"name": "QLC+"}}],
            "scenes": {"party": {"name": "Party"}},
            "playlists": {"mix": {"id": "mix", "name": "Mix", "items": []}},
            "user_presets": {"energy": {"mine": {"name": "Mine", "config": {}}}},
            "venues": {"stage": {"name": "Stage"}},
        }
    )
    config = migrated.config
    assert is_id(IdKind.DEVICE, config.devices[0].id)
    assert is_id(IdKind.VIRTUAL, config.virtuals[0].id)
    assert is_id(IdKind.INTEGRATION, config.integrations[0].id)
    (scene_id,) = config.scenes
    assert is_id(IdKind.SCENE, scene_id)
    (playlist_id,) = config.playlists
    assert is_id(IdKind.PLAYLIST, playlist_id)
    assert config.playlists[playlist_id].id == playlist_id
    (preset_id,) = config.user_presets["energy"]
    assert is_id(IdKind.USER_PRESET, preset_id)
    (venue_id,) = config.venues
    assert is_id(IdKind.VENUE, venue_id)
    assert migrated.report.ids == {
        "devices": {"strip": config.devices[0].id},
        "virtuals": {"strip": config.virtuals[0].id},
        "integrations": {"qlc": config.integrations[0].id},
        "scenes": {"party": scene_id},
        "playlists": {"mix": playlist_id},
        "user_presets": {"energy": {"mine": preset_id}},
        "venues": {"stage": venue_id},
    }
    assert migrated.quarantined == []


@pytest.mark.parametrize(
    ("stored", "expected"),
    [({}, "channel"), ({"pixel_order": "position"}, "position")],
    ids=["saved before the setting", "chosen"],
)
def test_a_saved_hue_device_keeps_its_pixel_order(
    stored: dict[str, str], expected: str
) -> None:
    """One saved before pixel_order existed is known by its entertainment_id
    and by the setting that is missing, so the step may touch neither."""
    settings = {
        "name": "Room",
        "ip_address": "192.0.2.7",
        "group_name": "TV",
        "entertainment_id": "area-1",
        "channel_ids": [0, 1],
        **stored,
    }
    twin = device("room", "Room")
    hue: Raw = {"id": "hue", "type": "hue", "config": settings}
    migrated = Migrated({"devices": [twin, hue]})
    kept = migrated.config.devices[1].config
    # The name in use changes, and nothing else.
    assert kept == {**settings, "name": "Room (2)"}
    assert HueDevice.Config.model_validate(kept).pixel_order == expected


def test_an_id_is_computed_from_the_old_one() -> None:
    """Frozen: a restored backup must get the ids it got before."""
    ids = {kind: computed_id(kind, "kitchen", set()) for kind in IdKind}
    assert ids == {
        IdKind.VIRTUAL: "vrt_qbyqxvfd2h",
        IdKind.DEVICE: "dev_7hhj2xrk44",
        IdKind.HUB: "hub_dgrj5mjxp4",
        IdKind.SCENE: "scn_3tqmhbrfxc",
        IdKind.USER_PRESET: "pst_1d02tyvgph",
        IdKind.PLAYLIST: "pls_nnwxzhpm58",
        IdKind.INTEGRATION: "int_ypspra490s",
        IdKind.VENUE: "ven_5ctkat48hw",
        IdKind.COLOR: "col_73byxg4pfn",
        IdKind.GRADIENT: "grd_mjek11hq2a",
        IdKind.DMX_MAPPING: "dmx_ndvq978pnc",
        IdKind.QLC_LISTENER: "lst_d3xnj1faxv",
        IdKind.SAVED_EFFECT: "eff_9jqbs7q0k0",
        IdKind.DRAFT: "drf_wy7b3xnrag",
        IdKind.FLASH: "fls_f9hqmrsb8g",
        IdKind.SONG_MOMENT: "mom_pzrsxbkzps",
    }
    preset_of_energy = computed_id(IdKind.USER_PRESET, "kitchen", set(), "energy")
    assert preset_of_energy == "pst_03x2kdfa6s"
    second = computed_id(IdKind.VIRTUAL, "kitchen", {"vrt_qbyqxvfd2h"})
    assert second == "vrt_dfyk6a3jd7"


def test_the_same_preset_id_of_two_effects_gives_two_ids() -> None:
    preset: Raw = {"name": "Mine", "config": {}}
    migrated = Migrated(
        {"user_presets": {"energy": {"mine": preset}, "fade": {"mine": preset}}}
    )
    presets = migrated.config.user_presets
    assert list(presets["energy"]) != list(presets["fade"])


def test_an_id_of_the_new_form_is_not_given_twice() -> None:
    """The second virtual has the id that is computed for the first."""
    migrated = Migrated(
        {
            "virtuals": [
                virtual("kitchen", "Kitchen"),
                virtual("vrt_qbyqxvfd2h", "Added since"),
            ]
        }
    )
    assert migrated.virtual_ids() == ["vrt_dfyk6a3jd7", "vrt_qbyqxvfd2h"]


def test_entries_with_the_same_id_each_get_one() -> None:
    """References go to the first."""
    migrated = Migrated(
        {
            "virtuals": [virtual("desk", "Desk"), virtual("desk", "Desk lamp")],
            "scenes": {"party": {"name": "Party", "virtuals": {"desk": {}}}},
        }
    )
    first, second = migrated.virtual_ids()
    assert first != second
    (scene,) = migrated.config.scenes.values()
    assert list(scene.virtuals) == [first]


def test_the_step_twice_is_the_step_once() -> None:
    once = Migrated(example_from_the_plan())
    twice = Migrated(once.raw)
    assert twice.raw == once.raw
    assert twice.report.is_empty


def test_what_an_older_ledfx_added_since_gets_an_id() -> None:
    """2.1.9 can write in a migrated file. What it found there keeps its id,
    also when it added something with an old id that was in use before."""
    once = Migrated({"virtuals": [virtual("desk", "Desk")]})
    raw = copy.deepcopy(once.raw)
    virtuals = raw["virtuals"]
    assert isinstance(virtuals, list)
    virtuals.append(virtual("desk", "Desk 2"))
    again = Migrated(raw)
    kept, added = again.virtual_ids()
    assert [kept] == once.virtual_ids()
    assert is_id(IdKind.VIRTUAL, added)
    assert added != kept


def test_the_input_stays_as_it_is() -> None:
    raw = example_from_the_plan()
    before = json.dumps(raw)
    give_new_ids(raw, MigrationReport())
    assert json.dumps(raw) == before


# ---- devices and their own virtuals ----


def example_from_the_plan() -> Raw:
    """A device whose own virtual has another id, since a user virtual had
    the device's."""
    kitchen = device("kitchen", "Kitchen")
    return {
        "devices": [kitchen],
        "virtuals": [
            virtual("kitchen", "Kitchen", [["kitchen", 0, 4, False]]),
            own_virtual(kitchen, "kitchen-1"),
        ],
        "scenes": {
            "dinner": {
                "name": "Dinner",
                "virtuals": {
                    "kitchen-1": {"type": "energy", "config": {}},
                    "kitchen": {"type": "fade", "config": {}},
                },
            }
        },
    }


def test_an_own_virtual_with_another_id_than_its_device() -> None:
    migrated = Migrated(example_from_the_plan())
    user, own = migrated.config.virtuals
    device_id = migrated.config.devices[0].id
    assert (own.is_device, user.is_device) == (device_id, False)
    assert migrated.virtual_names() == ["Kitchen (2)", "Kitchen"]
    assert migrated.segment_devices(0) == migrated.segment_devices(1) == [device_id]
    (dinner,) = migrated.config.scenes.values()
    assert {key: entry.type for key, entry in dinner.virtuals.items()} == {
        own.id: "energy",
        user.id: "fade",
    }
    assert migrated.report.renamed == [
        {"kind": "virtual", "id": user.id, "from": "Kitchen", "to": "Kitchen (2)"}
    ]


def test_a_virtual_whose_device_is_gone_becomes_an_ordinary_one() -> None:
    part: Raw = {"device_id": "gone", "part": "front"}
    migrated = Migrated(
        {"virtuals": [virtual("desk", "Desk", is_device="gone", part_of=part)]}
    )
    assert migrated.config.virtuals[0].is_device is False
    assert migrated.config.virtuals[0].part_of is None
    assert migrated.removed_paths() == [
        "virtuals.desk.is_device",
        "virtuals.desk.part_of",
    ]


def test_one_virtual_is_the_devices_own() -> None:
    strip = device("strip", "Strip")
    migrated = Migrated(
        {
            "devices": [strip],
            "virtuals": [own_virtual(strip), virtual("b", "B", is_device="strip")],
        }
    )
    first, second = migrated.config.virtuals
    assert first.is_device == migrated.config.devices[0].id
    assert second.is_device is False
    assert migrated.removed_paths() == ["virtuals.b.is_device"]
    (removed,) = migrated.report.removed
    assert removed["code"] == "second_own_virtual"


def test_a_part_follows_its_device() -> None:
    migrated = Migrated(
        {
            "devices": [device("lamp", "Lamp", "lifx")],
            "virtuals": [
                virtual(
                    "lamp-front",
                    "Lamp-Front",
                    part_of={"device_id": "lamp", "part": "front"},
                )
            ],
        }
    )
    part_of = migrated.config.virtuals[0].part_of
    assert part_of is not None
    assert (part_of.device_id, part_of.part) == (migrated.config.devices[0].id, "front")


# ---- gaps ----


def test_a_gap_needs_no_device() -> None:
    """With the placeholder that 2.1.9 makes, without it as the matrix
    editor leaves it, and as LedFx stores it now."""
    strip = device("strip", "Strip")
    placeholder = device("gap-matrix", "gap-matrix", "dummy")
    migrated = Migrated(
        {
            "devices": [strip, placeholder],
            "virtuals": [
                own_virtual(strip),
                own_virtual(placeholder),
                virtual(
                    "matrix",
                    "Matrix",
                    [
                        ["strip", 0, 3, False],
                        ["gap-matrix", 0, 1, False],
                        ["gap-other", 0, 1, False],
                        ["gap", 0, 1, False],
                        ["strip", 4, 9, False],
                    ],
                ),
            ],
        }
    )
    (strip_entry,) = migrated.config.devices
    assert migrated.virtual_names() == ["Strip", "Matrix"]
    assert migrated.segment_devices(1) == [
        strip_entry.id,
        "gap",
        "gap",
        "gap",
        strip_entry.id,
    ]
    assert migrated.removed_paths() == ["devices.gap-matrix", "virtuals.gap-matrix"]
    assert [(gone["code"], gone["thing"]) for gone in migrated.report.removed] == [
        ("gap_device", {"kind": "device", "id": "gap-matrix"}),
        ("gap_device", {"kind": "virtual", "id": "gap-matrix"}),
    ]


def test_a_scene_loses_the_virtual_of_a_gap_without_a_word() -> None:
    """A scene saved from what runs lists every virtual, so with a matrix the
    report would say it for each scene."""
    placeholder = device("gap-matrix", "gap-matrix", "dummy")
    migrated = Migrated(
        {
            "devices": [placeholder],
            "virtuals": [virtual("matrix", "Matrix"), own_virtual(placeholder)],
            "scenes": {
                "party": {
                    "name": "Party",
                    "virtuals": {"matrix": {}, "gap-matrix": {}, "gone": {}},
                }
            },
        }
    )
    (scene,) = migrated.config.scenes.values()
    assert list(scene.virtuals) == migrated.virtual_ids()
    assert migrated.removed_paths() == [
        "devices.gap-matrix",
        "virtuals.gap-matrix",
        "scenes.party.virtuals.gone",
    ]


def test_a_real_device_called_gap_matrix_keeps_its_pixels() -> None:
    """The matrix's own segments with that id are gaps: the editor made them.
    Those of any other virtual are on the device."""
    real = device("gap-matrix", "Gap Matrix")
    migrated = Migrated(
        {
            "devices": [real],
            "virtuals": [
                virtual("matrix", "Matrix", [["gap-matrix", 0, 1, False]]),
                own_virtual(real),
                virtual("shelf", "Shelf", [["gap-matrix", 2, 5, False]]),
            ],
        }
    )
    (device_entry,) = migrated.config.devices
    assert migrated.segment_devices(0) == ["gap"]
    assert migrated.segment_devices(1) == [device_entry.id]
    assert migrated.segment_devices(2) == [device_entry.id]
    # Someone may have put the pixels there by hand, so the report has it.
    assert migrated.removed_paths() == ["virtuals.matrix.segments"]
    (removed,) = migrated.report.removed
    assert removed["code"] == "became_gap"
    assert removed["thing"] == {"kind": "virtual", "id": "matrix"}


@pytest.mark.parametrize("name", ["Gap", "GAP", "Gap!"])
def test_a_light_called_gap_keeps_its_pixels(name: str) -> None:
    """Its id was "gap", and up to 2.2.1 a segment on that is no gap."""
    light = device("gap", name)
    migrated = Migrated(
        {
            "devices": [light],
            "virtuals": [
                own_virtual(light),
                virtual("shelf", "Shelf", [["gap", 0, 4, False], ["gap", 5, 9, True]]),
                # And this is a gap.
                virtual("matrix", "Matrix", [["gap-matrix", 0, 1, False]]),
            ],
        }
    )
    (device_entry,) = migrated.config.devices
    assert is_id(IdKind.DEVICE, device_entry.id)
    assert migrated.segment_devices(0) == [device_entry.id]
    assert migrated.segment_devices(1) == [device_entry.id, device_entry.id]
    assert migrated.segment_devices(2) == ["gap"]
    assert migrated.report.removed == []
    assert migrated.report.kept == []


def test_gaps_beside_a_light_called_gap_are_its_pixels_and_reported() -> None:
    """A file with new ids and gaps, in which an older LedFx added such a light:
    "gap" can be either there. The older LedFx lit it, so it stays lit."""
    light = device("gap", "Gap")
    strip = device("dev_str1p00000", "Strip")
    matrix: list[list[object]] = [["dev_str1p00000", 0, 3, False], ["gap", 0, 1, False]]
    migrated = Migrated(
        {
            "devices": [strip, light],
            "virtuals": [
                own_virtual(light),
                virtual("vrt_matr1x0000", "Matrix", matrix),
                virtual("shelf", "Shelf", [["gap", 2, 5, False]]),
            ],
        }
    )
    light_id = migrated.config.devices[1].id
    assert migrated.segment_devices(0) == [light_id]
    assert migrated.segment_devices(1) == ["dev_str1p00000", light_id]
    assert migrated.segment_devices(2) == [light_id]
    (removed,) = migrated.report.removed
    assert removed == {
        "path": "virtuals.vrt_matr1x0000.segments",
        "code": "became_device",
        "reason": 'gaps, or pixels of the device with the id "gap": they are the device\'s now',
        "missing": None,
        "thing": {"kind": "virtual", "id": "vrt_matr1x0000"},
    }


def test_a_dummy_device_of_the_user_stays() -> None:
    dummy = device("test", "Test", "dummy")
    migrated = Migrated({"devices": [dummy], "virtuals": [own_virtual(dummy)]})
    assert migrated.device_names() == ["Test"]
    assert migrated.report.removed == []


# ---- references that name nothing ----


def test_a_segment_on_an_unknown_device_stays() -> None:
    """Without it, the pixels of the next one would move. Reported once."""
    segments: list[list[object]] = [["gone", 0, 4, False], ["gone", 5, 9, False]]
    migrated = Migrated({"virtuals": [virtual("desk", "Desk", segments)]})
    assert migrated.segment_devices(0) == ["gone", "gone"]
    assert migrated.report.kept == [
        {
            "path": "virtuals.desk.segments",
            "reason": "no such device",
            "code": "missing_reference",
            "missing": "device",
            "thing": {"kind": "virtual", "id": migrated.config.virtuals[0].id},
            "value": "gone",
        }
    ]


@pytest.mark.parametrize("nothing_chosen", ["", "unknown", None])
def test_an_effect_with_no_virtual_chosen_is_not_reported(
    nothing_chosen: str | None,
) -> None:
    effect: Raw = {"type": "radial", "config": {"source_virtual": nothing_chosen}}
    migrated = Migrated({"virtuals": [virtual("desk", "Desk", effect=effect)]})
    stored = migrated.config.virtuals[0].effect
    assert stored is not None
    assert stored.config == {"source_virtual": nothing_chosen}
    assert migrated.report.kept == []


def test_the_settings_of_an_unknown_effect_follow_too() -> None:
    effect: Raw = {"type": "gone2d", "config": {"mask": "desk", "foreground": "gone"}}
    migrated = Migrated(
        {"virtuals": [virtual("desk", "Desk", effects={"gone2d": effect})]}
    )
    stored = migrated.config.virtuals[0].effects["gone2d"].config
    assert stored == {"mask": migrated.config.virtuals[0].id, "foreground": "gone"}
    assert migrated.report.kept == [
        {
            "path": "virtuals.desk.effects.gone2d.config.foreground",
            "reason": "no such virtual",
            "code": "missing_reference",
            "missing": "virtual",
            "thing": {"kind": "virtual", "id": migrated.config.virtuals[0].id},
            "value": "gone",
        }
    ]


def test_settings_that_name_nothing_are_cleared() -> None:
    migrated = Migrated(
        {
            "scenes": {"party": {"name": "Party", "virtuals": {"gone": {}}}},
            "playlists": {
                "mix": {
                    "id": "mix",
                    "name": "Mix",
                    "items": [{"scene_id": "gone"}, {"scene_id": "party"}],
                }
            },
            "startup_scene_id": "gone",
            "startup_playlist_id": "gone",
            "silence_scene": {"enabled": True, "scene_id": "gone"},
            "now_playing": {
                "gradient": {"enabled": True, "virtual_ids": ["gone"]},
                "track_text": {"virtual_ids": ["gone"], "preset": "gone"},
            },
        }
    )
    config = migrated.config
    (party_id,) = config.scenes
    (mix,) = config.playlists.values()
    assert config.scenes[party_id].virtuals == {}
    assert [item.scene_id for item in mix.items] == [party_id]
    assert (config.startup_scene_id, config.startup_playlist_id) == ("", "")
    assert config.silence_scene.scene_id is None
    # An empty list means every virtual to the gradient, so it is off now.
    assert config.now_playing.gradient.virtual_ids == []
    assert not config.now_playing.gradient.enabled
    assert config.now_playing.track_text.virtual_ids == []
    assert config.now_playing.track_text.preset == ""
    assert migrated.removed_paths() == [
        "scenes.party.virtuals.gone",
        "playlists.mix.items[0]",
        "startup_scene_id",
        "startup_playlist_id",
        "silence_scene.scene_id",
        "now_playing.gradient.virtual_ids[0]",
        "now_playing.track_text.virtual_ids[0]",
        "now_playing.track_text.preset",
    ]
    assert [removed["thing"] for removed in migrated.report.removed] == [
        {"kind": "scene", "id": party_id},
        {"kind": "playlist", "id": mix.id},
        *[None] * 6,
    ]
    assert [removed["missing"] for removed in migrated.report.removed] == [
        *["virtual", "scene", "scene", "playlist", "scene"],
        *["virtual", "virtual", "user_preset"],
    ]


def test_a_preset_in_the_report_has_its_effect_type() -> None:
    preset: Raw = {"name": "Mine", "config": {"mask": "gone"}}
    migrated = Migrated({"user_presets": {"blender": {"mine": preset}}})
    (kept,) = migrated.report.kept
    assert kept["thing"] == {
        "kind": "user_preset",
        "id": migrated.report.ids["user_presets"]["blender"]["mine"],
        "effect_type": "blender",
    }


def test_a_very_long_effect_type_is_not_in_the_report() -> None:
    preset: Raw = {"name": "Mine", "config": {"mask": "gone"}}
    migrated = Migrated({"user_presets": {"x" * 101: {"mine": preset}}})
    (kept,) = migrated.report.kept
    assert kept["path"] == "user_presets.....mine.config.mask"
    assert kept["thing"] is None


def test_the_second_integration_with_an_id_is_reported_by_its_own() -> None:
    lost: Raw = {"id": "one", "type": "spotify", "data": {"gone": NOTHING}}
    migrated = Migrated({"integrations": [{**lost, "data": NOTHING}, lost]})
    (removed,) = migrated.report.removed
    second = migrated.config.integrations[1]
    assert removed["thing"] == {"kind": "integration", "id": second.id}


def test_the_second_thing_with_an_id_is_reported_by_its_own() -> None:
    lost: list[list[object]] = [["gone", 0, 4, False]]
    migrated = Migrated(
        {"virtuals": [virtual("desk", "Desk"), virtual("desk", "Shelf", lost)]}
    )
    (kept,) = migrated.report.kept
    assert kept["thing"] == {"kind": "virtual", "id": migrated.virtual_ids()[1]}


# ---- venues ----

PADS: Raw = {"rows": 1, "cols": 1, "pads": [{"color": "#ff0000", "gradient": None}]}


def venue_with(*virtual_ids: object) -> Raw:
    return {
        "virtuals": [virtual("desk", "Desk")],
        "venues": {
            "stage": {
                "name": "Stage",
                "virtual_ids": list(virtual_ids),
                "color_pads": PADS,
            }
        },
    }


def test_a_venue_keeps_everything_but_the_ids() -> None:
    migrated = Migrated(venue_with("desk"))
    (desk_id,) = migrated.virtual_ids()
    venue_id = migrated.report.ids["venues"]["stage"]
    assert migrated.raw["venues"] == {
        venue_id: {"name": "Stage", "virtual_ids": [desk_id], "color_pads": PADS}
    }
    assert migrated.removed_paths() == []


def test_a_venue_whose_only_virtual_is_gone_stays_empty() -> None:
    migrated = Migrated(venue_with("gone"))
    venue_id = migrated.report.ids["venues"]["stage"]
    assert migrated.raw["venues"] == {
        venue_id: {"name": "Stage", "virtual_ids": [], "color_pads": PADS}
    }
    assert migrated.removed_paths() == ["venues.stage.virtual_ids[0]"]
    (removed,) = migrated.report.removed
    assert removed["thing"] == {"kind": "venue", "id": venue_id}


def test_a_member_of_a_venue_that_is_no_text_is_set_aside() -> None:
    """The step leaves it. Loading then puts the whole list in the quarantine
    file, so nothing is lost without a word."""
    migrated = Migrated(venue_with("desk", 5))
    venue_id = migrated.report.ids["venues"]["stage"]
    assert migrated.removed_paths() == []
    (desk_id,) = migrated.virtual_ids()
    assert migrated.raw["venues"] == {
        venue_id: {"name": "Stage", "virtual_ids": [desk_id, 5], "color_pads": PADS}
    }
    assert migrated.quarantined == [f"venues.{venue_id}.virtual_ids"]


def test_two_venues_with_one_name_keep_it() -> None:
    """LedFx lets venues share a name."""
    twins: Raw = {"stage": {"name": "Stage"}, "stage-1": {"name": "Stage"}}
    migrated = Migrated({"venues": twins})
    assert [venue.name for venue in migrated.config.venues.values()] == ["Stage"] * 2
    assert migrated.report.renamed == []


# ---- presets ----


def scene_with_preset(effect_type: str, preset_id: str) -> Raw:
    return {
        "virtuals": [virtual("desk", "Desk")],
        "scenes": {
            "party": {
                "name": "Party",
                "virtuals": {
                    "desk": {
                        "action": "activate",
                        "type": effect_type,
                        "preset": preset_id,
                    }
                },
            }
        },
        "user_presets": {
            "energy": {
                "mine": {"name": "Mine", "config": {}},
                "clear-sky": {"name": "Clear Sky", "config": {}},
                "reset": {"name": "Reset", "config": {}},
            }
        },
    }


def preset_of_scene(migrated: Migrated) -> str | None:
    (scene,) = migrated.config.scenes.values()
    (entry,) = scene.virtuals.values()
    return entry.preset


def test_the_settings_of_a_user_preset_follow_too() -> None:
    preset: Raw = {"name": "Mine", "config": {"mask": "desk", "foreground": ""}}
    migrated = Migrated(
        {
            "virtuals": [virtual("desk", "Desk")],
            "user_presets": {"blender": {"mine": preset}},
        }
    )
    (stored,) = migrated.config.user_presets["blender"].values()
    assert (stored.config["mask"], stored.config["foreground"]) == (
        migrated.virtual_ids()[0],
        "",
    )


def test_a_scene_follows_a_user_preset() -> None:
    migrated = Migrated(scene_with_preset("energy", "mine"))
    new_id = migrated.report.ids["user_presets"]["energy"]["mine"]
    assert preset_of_scene(migrated) == new_id


def test_the_track_text_follows_its_preset() -> None:
    presets: Raw = {
        "mine": {"name": "Mine", "config": {}},
        "reset": {"name": "Reset", "config": {}},
    }
    chosen: list[str] = []
    new_ids: list[str] = []
    for preset_id in presets:
        migrated = Migrated(
            {
                "user_presets": {"texter2d": presets},
                "now_playing": {"track_text": {"preset": preset_id}},
            }
        )
        assert migrated.report.removed == []
        chosen.append(migrated.config.now_playing.track_text.preset)
        new_ids.append(migrated.report.ids["user_presets"]["texter2d"]["mine"])
    # "reset" is a built-in preset, which wins over a user's.
    assert chosen == [new_ids[-1], "reset"]


@pytest.mark.parametrize("builtin", ["clear-sky", "reset"])
def test_a_scene_keeps_a_built_in_preset(builtin: str) -> None:
    """It is the one the scene shows today, also when a user preset has the
    same id."""
    assert preset_of_scene(Migrated(scene_with_preset("energy", builtin))) == builtin


@pytest.mark.parametrize(
    ("effect_type", "preset"), [("energy", "gone"), ("fade", "mine")]
)
def test_a_scenes_preset_that_is_gone_stays(effect_type: str, preset: str) -> None:
    """The scene shows the effect's defaults. Without the preset it would
    leave the virtual as it is."""
    migrated = Migrated(scene_with_preset(effect_type, preset))
    assert preset_of_scene(migrated) == preset
    assert migrated.report.kept == [
        {
            "path": "scenes.party.virtuals.desk.preset",
            "reason": "no such preset",
            "code": "missing_reference",
            "missing": "user_preset",
            "thing": {"kind": "scene", "id": next(iter(migrated.config.scenes))},
            "value": preset,
        }
    ]


# ---- integrations ----


# What an event sends, or a scene does to a virtual: nothing.
NOTHING: Raw = {}


def with_integration(integration_type: str, data: object) -> Raw:
    return {
        "virtuals": [virtual("desk", "Desk"), virtual("dj bird", "DJ Bird")],
        "scenes": {"party": {"name": "Party"}, "calm": {"name": "party"}},
        "integrations": [
            {
                "id": "one",
                "type": integration_type,
                "config": {"name": "One"},
                "data": data,
            }
        ],
    }


def test_spotify_triggers_follow_their_scene() -> None:
    song = ["spotify:1", "Song", 0]
    migrated = Migrated(
        with_integration("spotify", {"party": {"1-0": song}, "gone": {"2-0": song}})
    )
    party_id = migrated.report.ids["scenes"]["party"]
    assert migrated.config.integrations[0].data == {party_id: {"1-0": song}}
    assert migrated.removed_paths() == ["integrations.one.data.gone"]
    (removed,) = migrated.report.removed
    one_id = migrated.config.integrations[0].id
    assert removed["thing"] == {"kind": "integration", "id": one_id}


def test_qlc_events_follow_their_scene() -> None:
    payload = {"1": 255}
    migrated = Migrated(
        with_integration(
            "qlc",
            [
                ["scene_activated", {"scene_id": "party"}, True, payload],
                # Never sent: the event above has the scene's id.
                ["scene_activated", {"scene_id": "Party"}, True, {"2": 0}],
                ["scene_deactivated", {"scene_id": "Party"}, False, payload],
                ["scene_activated", None, True, payload],
                ["effect_set", {"effect_name": "Scroll"}, True, payload],
                ["scene_activated", {"scene_id": "gone"}, True, payload],
                "damaged",
            ],
        )
    )
    party_id = migrated.report.ids["scenes"]["party"]
    assert migrated.config.integrations[0].data == [
        ["scene_activated", {"scene_id": party_id}, True, payload],
        ["scene_deactivated", {"scene_id": party_id}, False, payload],
        ["scene_activated", None, True, payload],
        ["effect_set", {"effect_name": "Scroll"}, True, payload],
        "damaged",
    ]
    assert migrated.removed_paths() == ["integrations.one.data[5]"]


def test_dmx_mappings_follow_their_virtual() -> None:
    color: Raw = {"type": "color", "virtual_id": "desk"}
    trigger: Raw = {
        "type": "trigger",
        "venue_id": "",
        "_type_field_cache": {
            "color": dict(color),
            "fixture": {"virtual_id": "gone"},
        },
    }
    stored: list[object] = [color, trigger, {**color, "virtual_id": "gone"}, "damaged"]
    migrated = Migrated(with_integration("dmx_input", copy.deepcopy(stored)))
    new_color = {**color, "virtual_id": migrated.report.ids["virtuals"]["desk"]}
    assert migrated.config.integrations[0].data == [
        new_color,
        {
            **trigger,
            "_type_field_cache": {"color": new_color, "fixture": {"virtual_id": ""}},
        },
        {**color, "virtual_id": ""},
        "damaged",
    ]
    assert migrated.removed_paths() == ["integrations.one.data[2].virtual_id"]

    in_a_dict = {"mappings": [color], "paused": True}
    migrated = Migrated(with_integration("dmx_input", copy.deepcopy(in_a_dict)))
    assert migrated.config.integrations[0].data == {
        **in_a_dict,
        "mappings": [new_color],
    }


def test_dmx_mappings_follow_their_venue() -> None:
    trigger: Raw = {"id": "dmx_0123456789", "type": "trigger", "venue_id": "stage"}
    color: Raw = {
        "type": "color",
        "venue_id": "stage",
        "_type_field_cache": {
            "trigger": {"venue_id": "stage"},
            "fixture": {"venue_id": "gone"},
        },
    }
    stored: list[object] = [trigger, color, {**trigger, "venue_id": "gone"}]
    raw = with_integration("dmx_input", copy.deepcopy(stored))
    raw["venues"] = {"stage": {"name": "Stage", "virtual_ids": ["desk"]}}
    migrated = Migrated(raw)
    stage = migrated.report.ids["venues"]["stage"]
    assert migrated.config.integrations[0].data == [
        {**trigger, "venue_id": stage},
        {
            **color,
            "venue_id": stage,
            "_type_field_cache": {
                "trigger": {"venue_id": stage},
                "fixture": {"venue_id": ""},
            },
        },
        {**trigger, "venue_id": ""},
    ]
    (removed,) = migrated.report.removed
    assert removed["path"] == "integrations.one.data[2].venue_id"
    assert (removed["reason"], removed["missing"]) == ("no such set of pads", "venue")


def test_home_assistant_gets_the_lights_to_remove() -> None:
    """One for each old id. What an earlier run listed stays listed."""
    migrated = Migrated(with_integration("mqtt_hass", []))
    assert migrated.config.integrations[0].data == {
        "pending_retractions": ["desk", "dj bird"]
    }
    raw = copy.deepcopy(migrated.raw)
    virtuals = raw["virtuals"]
    assert isinstance(virtuals, list)
    virtuals.append(virtual("shelf", "Shelf"))
    assert Migrated(raw).config.integrations[0].data == {
        "pending_retractions": ["desk", "dj bird", "shelf"]
    }


def test_the_light_of_a_gap_is_removed_too() -> None:
    raw = with_integration("mqtt_hass", [])
    placeholder = device("gap-desk", "gap-desk", "dummy")
    raw["devices"] = [placeholder]
    raw["virtuals"] = [own_virtual(placeholder)]
    assert Migrated(raw).config.integrations[0].data == {
        "pending_retractions": ["gap-desk"]
    }


# ---- names ----


def test_the_second_of_a_name_gets_another() -> None:
    """The first number nothing has, also nothing further on."""
    migrated = Migrated(
        {
            "scenes": {
                "party": {"name": "Party"},
                "party-1": {"name": "party "},
                "party-2": {"name": "Party (2)"},
            }
        }
    )
    names = [scene.name for scene in migrated.config.scenes.values()]
    assert names == ["Party", "party (3)", "Party (2)"]
    assert migrated.report.renamed == [
        {
            "kind": "scene",
            "id": migrated.report.ids["scenes"]["party-1"],
            "from": "party ",
            "to": "party (3)",
        }
    ]


def test_a_device_and_its_own_virtual_are_renamed_together() -> None:
    first, second = device("a", "Strip"), device("b", "strip")
    migrated = Migrated(
        {
            "devices": [first, second],
            "virtuals": [own_virtual(first), own_virtual(second)],
        }
    )
    assert migrated.device_names() == ["Strip", "strip (2)"]
    assert migrated.virtual_names() == ["Strip", "strip (2)"]


@pytest.mark.parametrize("is_device", [{}, {"a": 1}, [], ["strip"], 5])
def test_a_link_to_a_device_that_is_no_text_stops_nothing(is_device: object) -> None:
    """A value edited by hand. The virtual counts as an ordinary one."""
    strip = device("strip", "Strip")
    raw: Raw = {
        "devices": [strip],
        "virtuals": [virtual("odd", "Strip", is_device=is_device), own_virtual(strip)],
    }
    migrated = Migrated(raw)
    assert migrated.virtual_names() == ["Strip (2)", "Strip"]
    assert migrated.quarantined == ["virtuals.0.is_device"]


def test_a_device_follows_its_own_virtual() -> None:
    """The own virtual of "Lamp" was renamed to "Desk", so the one of the
    device "Desk" has to change."""
    lamp, desk = device("lamp", "Lamp"), device("desk", "Desk")
    renamed = virtual("lamp", "Desk", is_device="lamp")
    migrated = Migrated(
        {"devices": [lamp, desk], "virtuals": [renamed, own_virtual(desk)]}
    )
    assert migrated.device_names() == ["Lamp", "Desk (2)"]
    assert migrated.virtual_names() == ["Desk", "Desk (2)"]


def test_presets_of_two_effects_may_share_a_name() -> None:
    migrated = Migrated(
        {
            "user_presets": {
                "energy": {"a": {"name": "Mine", "config": {}}},
                "fade": {"a": {"name": "Mine", "config": {}}},
            }
        }
    )
    assert migrated.report.renamed == []


def test_blank_names_stay() -> None:
    """They can't be told from each other with a number either, and the
    user can give them a name."""
    migrated = Migrated({"scenes": {"a": {"name": ""}, "b": {"name": " "}}})
    assert [scene.name for scene in migrated.config.scenes.values()] == ["", " "]


# ---- what can't be read ----


def test_entries_that_cannot_be_read_are_left_for_the_quarantine() -> None:
    raw: Raw = {
        "devices": ["text", {"id": 5}, {"type": "e131", "config": {}}],
        "virtuals": [None, {"id": "desk", "segments": ["text", []], "config": 7}],
        "scenes": {"party": "text", "calm": {"name": 5, "virtuals": []}},
        "playlists": {"mix": {"items": [7, {"scene_id": 7}]}},
        "user_presets": {"energy": "text"},
        "integrations": {"not": "a list"},
        "now_playing": [],
        "silence_scene": None,
        "startup_scene_id": 7,
    }
    migrated = give_new_ids(raw, MigrationReport())
    assert migrated["devices"] == raw["devices"]
    assert migrated["user_presets"] == raw["user_presets"]
    assert migrated["integrations"] == raw["integrations"]


# ---- the report ----


def test_the_report_holds_no_secret() -> None:
    """Everyone who can reach the API can read it."""
    secret = "hunter2-" * 13
    raw = with_integration("mqtt_hass", [])
    raw["devices"] = [
        {
            "id": "hue",
            "type": "hue",
            "config": {"name": "Hue", "username": secret, "clientkey": secret},
        }
    ]
    raw["integrations"] = [
        {
            "id": "ha",
            "type": "mqtt_hass",
            "config": {"name": "HA", "password": secret},
            "data": [secret],
        },
        {
            "id": "qlc",
            "type": "qlc",
            "config": {"name": "QLC+"},
            "data": [secret, ["scene_activated", {"scene_id": secret}, True, NOTHING]],
        },
    ]
    raw["virtuals"] = [virtual("desk", "Desk", [[secret, 0, 1, False]])]
    raw["scenes"] = {"party": {"name": "Party", "virtuals": {secret: NOTHING}}}
    report = MigrationReport()
    give_new_ids(raw, report)
    assert report.removed
    assert report.kept
    assert "hunter2" not in json.dumps([report.ids, report.removed, report.kept])


# ---- silence_scene_recovery.json ----


def test_the_silence_recovery_file_follows() -> None:
    migrated = Migrated(
        {
            "virtuals": [virtual("desk", "Desk"), virtual("shelf", "Shelf")],
            "scenes": {"party": {"name": "Party"}},
            "playlists": {"mix": {"id": "mix", "name": "Mix", "items": []}},
        }
    )
    ids = migrated.report.ids
    snapshot: Raw = {
        "version": 1,
        "phase": "pending",
        "silence_scene_id": "party",
        "virtuals": {
            "desk": {
                "active": True,
                "effect_type": "blender",
                "effect_config": {"mask": "shelf", "foreground": ""},
            },
            "gone": {"active": False, "effect_type": None, "effect_config": None},
        },
        "playlist": {
            "active": True,
            "playlist_id": "mix",
            "runtime_items": [{"scene_id": "party", "duration_ms": 500}],
        },
    }
    rewritten = recovery_with_new_ids(snapshot, ids)
    assert rewritten == {
        **snapshot,
        "silence_scene_id": ids["scenes"]["party"],
        "virtuals": {
            ids["virtuals"]["desk"]: {
                "active": True,
                "effect_type": "blender",
                "effect_config": {"mask": ids["virtuals"]["shelf"], "foreground": ""},
            },
            "gone": {"active": False, "effect_type": None, "effect_config": None},
        },
        "playlist": {
            "active": True,
            "playlist_id": ids["playlists"]["mix"],
            "runtime_items": [{"scene_id": ids["scenes"]["party"], "duration_ms": 500}],
        },
    }
    assert recovery_with_new_ids(rewritten, ids) == rewritten


# ---- a whole config ----


def test_a_config_that_ledfx_2_2_1_wrote() -> None:
    """Made by the release itself, through its API, with what the bundled UI
    sends. 2.2.0 writes the same."""
    path = Path(__file__).parents[1] / "configs" / "release_2_2_1.json"
    raw: Raw = json.loads(path.read_text(encoding="utf-8"))
    for step in (legacy_to_v1, v1_to_v2, v2_to_v3, v3_to_v4, v4_to_v5):
        raw = step(raw)
    raw = give_the_palette_ids(raw, MigrationReport())
    del raw["configuration_version"]  # the store takes it out
    migrated = Migrated(raw)
    ids = migrated.report.ids
    assert migrated.quarantined == []
    assert migrated.report.kept == []
    assert migrated.removed_paths() == ["devices.gap-wall", "virtuals.gap-wall"]
    assert [renamed["to"] for renamed in migrated.report.renamed] == [
        "Shelf (2)",
        "Shelf (2)",
    ]

    virtuals = {entry.config.name: entry for entry in migrated.config.virtuals}
    panel = ids["devices"]["panel"]
    wall = virtuals["Wall"]
    assert [segment[0] for segment in wall.segments] == [panel, "gap", panel]
    assert wall.effect is not None
    assert {
        setting: wall.effect.config[setting]
        for setting in ("mask", "foreground", "background")
    } == {
        "mask": virtuals["Mask"].id,
        "foreground": virtuals["Front"].id,
        "background": virtuals["Back"].id,
    }
    radial = virtuals["Küche"].effect
    assert radial is not None
    assert radial.config["source_virtual"] == wall.id

    party = migrated.config.scenes[ids["scenes"]["party"]]
    entry = party.virtuals[VirtualId(virtuals["Desk Strip"].id)]
    assert entry.preset == ids["user_presets"]["rainbow"]["slow-rainbow"]
    (evening,) = migrated.config.playlists.values()
    assert [item.scene_id for item in evening.items] == [
        ids["scenes"]["movie-night"],
        ids["scenes"]["party"],
    ]

    home_assistant, qlc, spotify = migrated.config.integrations
    assert isinstance(home_assistant.data, dict)
    assert home_assistant.data["pending_retractions"] == [
        "gap-wall",
        *ids["virtuals"],
    ]
    movie_night = ids["scenes"]["movie-night"]
    assert qlc.data == [
        ["scene_activated", {"scene_id": movie_night}, True, {"1": 255}]
    ]
    assert isinstance(spotify.data, dict)
    assert list(spotify.data) == [movie_night]
