import copy
import json
import logging
import os

import pytest

from ledfx.configuration.migrations import (
    CURRENT_SCHEMA_VERSION,
    MIGRATIONS,
    run_migrations,
    schema_version_of,
)
from ledfx.configuration.migrations.legacy import LEGACY_EFFECT_IDS, legacy_to_v1
from ledfx.configuration.migrations.real_strobe import keep_real_strobe_trigger
from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.migrations.v2 import SCENE_FIELDS, v1_to_v2
from ledfx.configuration.migrations.v3 import v2_to_v3
from ledfx.configuration.migrations.v5 import v4_to_v5
from ledfx.configuration.models import Scene
from tests.test_utilities.logged import logged

LEGACY_DIR = os.path.join(os.path.dirname(__file__), "legacy")
CURRENT_FIXTURES = os.path.join(os.path.dirname(__file__), "..", "configs")


def _load(path: str) -> dict[str, object]:
    with open(path, encoding="utf-8") as file:
        return json.load(file)


def migrate_to(version: int, raw: dict[str, object]) -> dict[str, object]:
    """raw after the steps up to this version. The step to new ids changes
    every id, so a test of an earlier one stops before it."""
    data = copy.deepcopy(raw)
    for step in MIGRATIONS:
        if schema_version_of(raw) < step.to <= version:
            data = step.run(data, MigrationReport())
    return data


def test_the_steps_are_numbered_without_a_gap() -> None:
    """A step gets the next number when it goes live. With a gap, a step that
    fills it later would never run on a config that is past it."""
    numbers = [step.to for step in MIGRATIONS]
    assert numbers == list(range(1, len(MIGRATIONS) + 1))


def _strip_versions(data: dict[str, object]) -> dict[str, object]:
    return {
        k: v
        for k, v in data.items()
        if k not in ("configuration_version", "schema_version")
    }


@pytest.mark.parametrize("name", ["v0_displays", "v0_devices_only", "v2_3_5_equalizer"])
def test_legacy_port_matches_migrate_config_golden(name: str) -> None:
    raw = _load(os.path.join(LEGACY_DIR, f"{name}.json"))
    golden = _load(os.path.join(LEGACY_DIR, f"{name}.golden.json"))
    assert _strip_versions(legacy_to_v1(raw)) == _strip_versions(golden)


@pytest.mark.parametrize("name", sorted(os.listdir(CURRENT_FIXTURES)))
def test_current_236_configs_are_untouched(name: str) -> None:
    raw = _load(os.path.join(CURRENT_FIXTURES, name))
    assert raw["configuration_version"] == "2.3.6"
    assert _strip_versions(legacy_to_v1(raw)) == _strip_versions(raw)


def test_legacy_port_does_not_mutate_input() -> None:
    raw = _load(os.path.join(LEGACY_DIR, "v0_displays.json"))
    before = json.dumps(raw, sort_keys=True)
    legacy_to_v1(raw)
    assert json.dumps(raw, sort_keys=True) == before


def test_schema_version_of() -> None:
    assert schema_version_of({}) == 0
    assert schema_version_of({"schema_version": 1}) == 1
    assert schema_version_of({"schema_version": "1"}) == 0
    assert schema_version_of({"schema_version": True}) == 0


def test_run_migrations_sets_version_and_copies() -> None:
    raw: dict[str, object] = {"configuration_version": "2.3.6", "devices": []}
    out = run_migrations(raw)
    assert out["schema_version"] == CURRENT_SCHEMA_VERSION
    assert "schema_version" not in raw


def test_run_migrations_skips_applied_steps() -> None:
    raw: dict[str, object] = {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "devices": [{"id": "x"}],
    }
    assert run_migrations(raw) == raw


def test_legacy_effect_ids_snapshot_is_frozen() -> None:
    assert isinstance(LEGACY_EFFECT_IDS, frozenset)
    assert {"rainbow", "equalizer2d", "singleColor"} <= LEGACY_EFFECT_IDS
    assert len(LEGACY_EFFECT_IDS) == 63


def _old(version: object | None = None, **extra: object) -> dict[str, object]:
    raw: dict[str, object] = {"crossfade": 1, "devices": [], **extra}
    if version is not None:
        raw["configuration_version"] = version
    return raw


def test_exactly_236_is_returned_unchanged() -> None:
    raw = _old("2.3.6")
    assert legacy_to_v1(raw) == raw


def test_2310_counts_as_newer_than_236() -> None:
    raw = _old("2.3.10")
    assert legacy_to_v1(raw) == raw


@pytest.mark.parametrize("version", ["not-a-version", 5, None, ["2.3.6"]])
def test_invalid_or_non_string_version_is_migrated_with_eq_fix(
    version: object,
) -> None:
    eq = {"ring": False, "center": False}
    raw = _old(
        version,
        virtuals=[
            {
                "id": "m",
                "config": {"name": "M"},
                "effect": {"type": "equalizer2d", "config": dict(eq)},
            }
        ],
    )
    raw["configuration_version"] = version
    out = legacy_to_v1(raw)
    assert "crossfade" not in out
    virtuals = out["virtuals"]
    assert isinstance(virtuals, list)
    effect = virtuals[0]["effect"]
    # InvalidVersion (str) and non-string (None/list) run the fix; the int 5
    # parses as "5" >= 2.3.6 so the fix is skipped.
    assert effect["config"].get("flip_vertical", False) is (version != 5)


def test_a_scene_from_before_236_keeps_all_that_people_gave_it() -> None:
    scene = {
        "name": "Party",
        "scene_image": "image:party.png",
        "scene_tags": "party, winter",
        "scene_puturl": "http://192.0.2.7/api",
        "scene_payload": '{"on": true}',
        "scene_midiactivate": "Launchpad X MIDI 1 Note: 0x90 buttonNumber: 81",
        "virtuals": {"strip": {"type": "rainbow", "config": {"flip": True}}},
        # A moment of a song, as LedFx kept them until schema version 2.
        "4uLU6hMC-43000": ["4uLU6hMC", "Song", 43000],
    }
    out = legacy_to_v1(_old("2.3.5", scenes={"party": scene}))
    assert out["scenes"] == {"party": scene}


@pytest.mark.parametrize("audio_device", [0, 3])
def test_audio_settings_from_before_236_stay_with_any_input(audio_device: int) -> None:
    audio = {"audio_device": audio_device, "min_volume": 0.1, "delay_ms": 120}
    out = legacy_to_v1(_old("2.3.5", audio=audio))
    assert out["audio"] == audio


def test_audio_settings_from_before_audio_device_go() -> None:
    out = legacy_to_v1(_old("1.0.0", audio={"host_api": 0, "device_index": 2}))
    assert "audio" not in out


def test_missing_version_with_virtuals_list() -> None:
    raw = _old(
        virtuals=[{"id": "v", "config": {"name": "V"}, "segments": []}],
        user_presets={},
    )
    out = legacy_to_v1(raw)
    assert "crossfade" not in out
    assert out["virtuals"] == [
        {"id": "v", "config": {"name": "V"}, "segments": [], "auto_generated": False}
    ]


def test_malformed_entries_pass_through_without_phantom_virtual() -> None:
    raw = _old(
        "1.0.0",
        devices=[
            "junk",
            {"id": "noname", "type": "wled", "config": {}},
            {"id": "ok", "type": "wled", "config": {"name": "Ok", "pixel_count": 3}},
        ],
        user_presets={"rainbow": {"p": "bad"}, "fire": "bad"},
        scenes={"s": {"name": "S", "virtuals": {"ok": "bad"}}, "t": "bad"},
    )
    out = legacy_to_v1(raw)
    devices = out["devices"]
    assert isinstance(devices, list)
    assert devices[0] == "junk"
    virtuals = out["virtuals"]
    assert isinstance(virtuals, list)
    assert [v["is_device"] for v in virtuals] == ["ok"]
    assert out["user_presets"] == {"rainbow": {"p": "bad"}, "fire": "bad"}
    assert out["scenes"] == {
        "s": {"name": "S", "virtuals": {"ok": "bad"}},
        "t": "bad",
    }


def test_run_migrations_from_version_skips_applied_steps() -> None:
    raw: dict[str, object] = {"devices": ["junk"], "crossfade": 1}
    out = run_migrations(raw, from_version=CURRENT_SCHEMA_VERSION)
    assert out == raw
    assert (
        run_migrations(raw, from_version=0)["schema_version"] == CURRENT_SCHEMA_VERSION
    )


def test_v2_drops_runtime_keys() -> None:
    out = run_migrations(
        {"schema_version": 1, "hosts": ["1.2.3.4"], "ledfx_presets": {}, "port": 1}
    )
    del out["flush_on_deactivate"], out["audio"]  # later steps give them
    assert out == {"schema_version": CURRENT_SCHEMA_VERSION, "port": 1}


def test_v2_scene_fields_match_the_scene_model() -> None:
    assert SCENE_FIELDS == frozenset(Scene.model_fields)


def _spotify_v1(integrations: list[object]) -> dict[str, object]:
    return {
        "schema_version": 1,
        "scenes": {
            "s1": {
                "name": "S1",
                "virtuals": {},
                "abc-1000": ["abc", "Song", 1000],
                "x": [1],
            },
            "s2": {"name": "S2", "virtuals": {}},
        },
        "integrations": integrations,
    }


def test_v2_moves_spotify_triggers_replacing_the_stale_copy() -> None:
    stale: dict[str, object] = {
        "s1": {"name": "S1", "virtuals": {"v": 1}, "abc-1000": ["abc", "Song", 1]}
    }
    out = migrate_to(
        2,
        _spotify_v1(
            [
                {"id": "spotify", "type": "spotify", "data": stale},
                {"id": "qlc", "type": "qlc", "data": [1]},
            ]
        ),
    )
    # "x" is not a trigger: it stays for the loader to quarantine.
    assert out["scenes"] == {
        "s1": {"name": "S1", "virtuals": {}, "x": [1]},
        "s2": {"name": "S2", "virtuals": {}},
    }
    assert out["integrations"] == [
        {
            "id": "spotify",
            "type": "spotify",
            "data": {"s1": {"abc-1000": ["abc", "Song", 1000]}},
        },
        {"id": "qlc", "type": "qlc", "data": [1]},
    ]


def test_v2_keeps_the_triggers_spotify_already_has() -> None:
    """LedFx 2.1.9 started on a config of this release: it left the triggers in
    the Spotify entry, and put the ones made since in the scenes."""
    stored: dict[str, object] = {
        "s1": {"abc-1000": ["abc", "Song", 1], "old-5": ["old", "Old", 5]},
        "s2": {"two-7": ["two", "Two", 7]},
        "deleted": {"gone-9": ["gone", "Gone", 9]},
    }
    out = migrate_to(
        2, _spotify_v1([{"id": "spotify", "type": "spotify", "data": stored}])
    )
    data = {
        "s1": {"abc-1000": ["abc", "Song", 1000], "old-5": ["old", "Old", 5]},
        "s2": {"two-7": ["two", "Two", 7]},
    }
    assert out["integrations"] == [{"id": "spotify", "type": "spotify", "data": data}]
    # Running the step again changes nothing.
    assert v1_to_v2(out) == out


def test_v2_leaves_triggers_without_a_spotify_entry_for_a_later_step() -> None:
    v1 = _spotify_v1([])
    assert migrate_to(2, v1) == v1


def _e131(address: object) -> dict[str, object]:
    return {
        "id": "strip",
        "type": "e131",
        "config": {"name": "Strip", "ip_address": address},
    }


@pytest.mark.parametrize(
    ("address", "migrated"),
    [
        ("multicast", {"name": "Strip", "transmission": "multicast"}),
        (" MultiCast ", {"name": "Strip", "transmission": "multicast"}),
        ("239.255.0.1", {"name": "Strip", "transmission": "multicast"}),
        ("239.255.255.255", {"name": "Strip", "transmission": "multicast"}),
        (
            "192.0.2.5",
            {"name": "Strip", "transmission": "unicast", "ip_address": "192.0.2.5"},
        ),
        # A fixed group outside sACN's 239.255.0.0/16 keeps its one
        # destination: multicast would send to the sACN groups instead.
        (
            "239.0.0.1",
            {"name": "Strip", "transmission": "unicast", "ip_address": "239.0.0.1"},
        ),
        (
            "239.1.2.3",
            {"name": "Strip", "transmission": "unicast", "ip_address": "239.1.2.3"},
        ),
        (
            "224.0.0.5",
            {"name": "Strip", "transmission": "unicast", "ip_address": "224.0.0.5"},
        ),
        (
            "wled-kitchen.local",
            {
                "name": "Strip",
                "transmission": "unicast",
                "ip_address": "wled-kitchen.local",
            },
        ),
        # Spaces are dropped for unicast too: a Host refuses them.
        (
            " 192.0.2.5 ",
            {"name": "Strip", "transmission": "unicast", "ip_address": "192.0.2.5"},
        ),
    ],
)
def test_v3_gives_e131_devices_a_transmission(
    address: str, migrated: dict[str, object]
) -> None:
    out = v2_to_v3({"devices": [_e131(address)]})
    assert out["devices"] == [{"id": "strip", "type": "e131", "config": migrated}]


@pytest.mark.parametrize("address", ["239.255.0.1", "239.255.255.255"])
def test_v3_logs_a_multicast_address_it_replaces(
    address: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        v2_to_v3({"devices": [_e131(address)]})
    [entry] = logged(caplog, "ledfx.configuration.migrations.v3", logging.INFO)
    assert address in entry.getMessage()


@pytest.mark.parametrize(
    "config",
    [
        {"name": "Strip", "transmission": "multicast"},
        {"name": "Strip", "transmission": "unicast", "ip_address": "192.0.2.5"},
        # A multicast config that kept the unicast address it had.
        {"name": "Strip", "transmission": "multicast", "ip_address": "192.0.2.5"},
    ],
)
def test_v3_leaves_an_entry_that_has_a_transmission_alone(
    config: dict[str, object],
) -> None:
    entry = {"id": "strip", "type": "e131", "config": config}
    assert v2_to_v3({"devices": [entry]}) == {"devices": [entry]}


@pytest.mark.parametrize("address", ["multicast", "239.1.2.3", "192.0.2.5"])
def test_v3_twice_is_v3_once(address: str) -> None:
    once = v2_to_v3({"devices": [_e131(address)]})
    assert v2_to_v3(once) == once


@pytest.mark.parametrize("address", ["multicast", " MultiCast ", "239.255.0.1"])
def test_v3_makes_a_unicast_device_with_a_multicast_address_multicast(
    address: str,
) -> None:
    """An older LedFx keeps the transmission it finds, and edits only the
    address. Unicast refuses such an address, so the device would not load."""
    config = {"name": "Strip", "transmission": "unicast", "ip_address": address}
    entry = {"id": "strip", "type": "e131", "config": config}
    out = v2_to_v3({"devices": [entry]})
    assert out["devices"] == [
        {**entry, "config": {"name": "Strip", "transmission": "multicast"}}
    ]


def test_new_format_entries_without_a_schema_version_keep_their_transmission() -> None:
    # An import file written by hand, or by a client that drops the
    # version: it counts as the oldest schema and runs every step up to v3.
    entry = {
        "id": "strip",
        "type": "e131",
        "config": {"name": "Strip", "transmission": "multicast"},
    }
    out = migrate_to(3, {"devices": [entry]})
    assert out["devices"] == [entry]


def test_v3_leaves_other_devices_and_malformed_entries_alone() -> None:
    wled = {"id": "w", "type": "wled", "config": {"ip_address": "multicast"}}
    no_config = {"id": "e", "type": "e131"}
    raw: dict[str, object] = {"devices": ["junk", wled, no_config], "port": 1}
    assert v2_to_v3(raw) == raw


def test_v3_does_not_mutate_its_input() -> None:
    raw: dict[str, object] = {"devices": [_e131("multicast")]}
    before = json.dumps(raw, sort_keys=True)
    v2_to_v3(raw)
    assert json.dumps(raw, sort_keys=True) == before


def test_a_v2_config_migrates_to_v3() -> None:
    out = migrate_to(3, {"schema_version": 2, "devices": [_e131("multicast")]})
    assert out["devices"] == [
        {
            "id": "strip",
            "type": "e131",
            "config": {"name": "Strip", "transmission": "multicast"},
        }
    ]


def test_v4_keeps_every_stored_wled_led_count() -> None:
    # Stored counts were probed (or read when the device was added), even
    # a count of 1: none becomes unknown.
    wled = {
        "id": "kitchen",
        "type": "wled",
        "config": {"name": "Kitchen", "ip_address": "127.0.0.1", "pixel_count": 1},
    }
    out = migrate_to(4, {"schema_version": 3, "devices": [wled]})
    assert out["devices"] == [wled]


def _device(device_id: str, device_type: str, name: str) -> dict[str, object]:
    return {"id": device_id, "type": device_type, "config": {"name": name}}


def _part_virtual(
    virtual_id: str, name: str, device_ids: list[str], auto_generated: bool = True
) -> dict[str, object]:
    return {
        "id": virtual_id,
        "config": {"name": name},
        "segments": [[device_id, 0, 9, False] for device_id in device_ids],
        "auto_generated": auto_generated,
    }


def _parts(raw: dict[str, object]) -> dict[object, object]:
    """Each virtual's part_of, by its id (None where it has none)."""
    virtuals = raw["virtuals"]
    assert isinstance(virtuals, list)
    parts: dict[object, object] = {}
    for entry in virtuals:
        assert isinstance(entry, dict)
        parts[entry["id"]] = entry.get("part_of")
    return parts


V5_DEVICES = [
    _device("kitchen", "wled", "Kitchen"),
    _device("mirror", "lifx", "Mirror"),
    _device("pad", "launchpad", "Pad"),
    _device("strip", "dummy", "Strip"),
]


def test_v5_links_each_part_virtual_to_its_device() -> None:
    raw: dict[str, object] = {
        "devices": V5_DEVICES,
        "virtuals": [
            _part_virtual("kitchen-seg-1", "Kitchen-Seg-1", ["kitchen"]),
            _part_virtual("kitchen-left", "Kitchen-Left", ["kitchen"]),
            _part_virtual("mirror-front", "Mirror-Front", ["mirror"]),
            _part_virtual("mirror-back", "Mirror-Back", ["mirror"]),
            _part_virtual("pad-topbar", "Pad-TopBar", ["pad"]),
            _part_virtual("strip-top", "Strip-Top", ["strip"]),
        ],
    }
    assert _parts(v4_to_v5(raw)) == {
        # A WLED segment, by LedFx's default name or the user's: the
        # entry keeps no segment id, so its slot can't be known offline.
        "kitchen-seg-1": {"device_id": "kitchen", "part": None},
        "kitchen-left": {"device_id": "kitchen", "part": None},
        "mirror-front": {"device_id": "mirror", "part": "front"},
        "mirror-back": {"device_id": "mirror", "part": "back"},
        "pad-topbar": {"device_id": "pad", "part": "topbar"},
        "strip-top": {"device_id": "strip", "part": None},
    }


def test_v5_links_a_wled_segment_with_no_part() -> None:
    """A stored WLED part keeps no segment id, and its name may be the
    user's: "Seg-2" can name slot 5, and "Seg-01" is slot 1. The link takes
    no part key, rather than a wrong one."""
    raw: dict[str, object] = {
        "devices": V5_DEVICES,
        "virtuals": [
            _part_virtual("kitchen-seg-01", "Kitchen-Seg-01", ["kitchen"]),
            _part_virtual("kitchen-seg-2", "Kitchen-Seg-2", ["kitchen"]),
        ],
    }
    assert _parts(v4_to_v5(raw)) == {
        "kitchen-seg-01": {"device_id": "kitchen", "part": None},
        "kitchen-seg-2": {"device_id": "kitchen", "part": None},
    }


def test_v5_leaves_entries_with_a_malformed_device_id_alone() -> None:
    """A device id that isn't a string, on a device or in a segment, is
    left for validation to quarantine: the step doesn't fail on it."""
    raw: dict[str, object] = {
        "devices": [*V5_DEVICES, {"id": [], "type": "wled", "config": {"name": "Bad"}}],
        "virtuals": [
            {
                "id": "bad-top",
                "auto_generated": True,
                "config": {"name": "Bad-Top"},
                "segments": [[[], 0, 9, False]],
            }
        ],
    }
    assert v4_to_v5(raw) == raw


def test_v5_links_only_what_was_made_as_a_part() -> None:
    raw: dict[str, object] = {
        "devices": V5_DEVICES,
        "virtuals": [
            # The user's own virtual, named like a part.
            _part_virtual("kitchen-seg-1", "Kitchen-Seg-1", ["kitchen"], False),
            # Spread over two devices.
            _part_virtual("kitchen-seg-2", "Kitchen-Seg-2", ["kitchen", "strip"]),
            # Not named after the device it is on.
            _part_virtual("party", "Party", ["kitchen"]),
            # On a device the config does not have.
            _part_virtual("gone-front", "Gone-Front", ["gone"]),
            # A device's own virtual.
            {
                **_part_virtual("kitchen", "Kitchen", ["kitchen"]),
                "is_device": "kitchen",
            },
        ],
    }
    assert _parts(v4_to_v5(raw)) == dict.fromkeys(
        ["kitchen-seg-1", "kitchen-seg-2", "party", "gone-front", "kitchen"]
    )


def test_v5_keeps_a_link_already_made() -> None:
    linked = {
        **_part_virtual("kitchen-left", "Kitchen-Left", ["kitchen"]),
        "part_of": {"device_id": "kitchen", "part": "segment-0"},
    }
    raw: dict[str, object] = {"devices": V5_DEVICES, "virtuals": [linked]}
    assert v4_to_v5(raw) == raw


def test_v5_twice_is_v5_once() -> None:
    raw: dict[str, object] = {
        "devices": V5_DEVICES,
        "virtuals": [_part_virtual("mirror-front", "Mirror-Front", ["mirror"])],
    }
    once = v4_to_v5(raw)
    assert v4_to_v5(once) == once


def test_v5_leaves_malformed_entries_alone() -> None:
    raw: dict[str, object] = {
        "devices": [*V5_DEVICES, "not a device", {"id": "x"}],
        "virtuals": [
            "not a virtual",
            {"id": "a", "auto_generated": True},
            {"id": "b", "auto_generated": True, "segments": "none"},
            {"id": "c", "auto_generated": True, "segments": [["kitchen"]]},
        ],
    }
    assert v4_to_v5(raw) == raw
    assert v4_to_v5({"virtuals": "none"}) == {"virtuals": "none"}


def test_v5_does_not_mutate_its_input() -> None:
    raw: dict[str, object] = {
        "devices": V5_DEVICES,
        "virtuals": [_part_virtual("mirror-front", "Mirror-Front", ["mirror"])],
    }
    snapshot = copy.deepcopy(raw)
    v4_to_v5(raw)
    assert raw == snapshot


def test_a_v4_config_migrates_to_v5() -> None:
    raw: dict[str, object] = {
        "schema_version": 4,
        "devices": V5_DEVICES,
        "virtuals": [_part_virtual("mirror-back", "Mirror-Back", ["mirror"])],
    }
    out = migrate_to(5, raw)
    assert _parts(out) == {"mirror-back": {"device_id": "mirror", "part": "back"}}


# ---- step 6: Real Strobe effects saved before the trigger selector ----


def _strobe_config(**config: object) -> dict[str, object]:
    return {"strobe_width": 48, **config}


def _saved_before_triggers() -> dict[str, object]:
    old = _strobe_config()
    return {
        "schema_version": 5,
        "virtuals": [
            {
                "id": "v",
                "effect": {"type": "real_strobe", "config": old},
                "effects": {
                    "real_strobe": {"type": "real_strobe", "config": old},
                    "singleColor": {"type": "singleColor", "config": {}},
                },
            },
            {"id": "w", "effect": {}},
        ],
        "scenes": {
            "s": {
                "name": "S",
                "virtuals": {
                    "v": {"type": "real_strobe", "config": old},
                    "w": {"type": "real_strobe", "config": {}},
                    "x": {"action": "stop"},
                },
            }
        },
        "user_presets": {
            "real_strobe": {"mine": {"name": "Mine", "config": old}},
            "singleColor": {"red": {"name": "Red", "config": {"color": "red"}}},
        },
    }


def _at(data: object, *path: str | int) -> object:
    """The value at path in nested JSON-shaped dicts and lists."""
    for key in path:
        if isinstance(key, int):
            assert isinstance(data, list)
            data = data[key]
        else:
            assert isinstance(data, dict)
            data = data[key]
    return data


def test_real_strobe_trigger_step_keeps_the_volume_beat_wherever_real_strobe_is_saved() -> (
    None
):
    out = migrate_to(6, _saved_before_triggers())
    saved = _strobe_config(bass_strobe_trigger="volume beat")
    assert _at(out, "virtuals", 0, "effect", "config") == saved
    assert _at(out, "virtuals", 0, "effects", "real_strobe", "config") == saved
    assert _at(out, "scenes", "s", "virtuals", "v", "config") == saved
    assert _at(out, "scenes", "s", "virtuals", "w", "config") == {
        "bass_strobe_trigger": "volume beat"
    }
    assert _at(out, "user_presets", "real_strobe", "mine") == {
        "name": "Mine",
        "config": saved,
    }


def test_real_strobe_trigger_step_leaves_other_effects_and_entries_alone() -> None:
    raw = _saved_before_triggers()
    out = migrate_to(6, raw)
    assert _at(out, "virtuals", 0, "effects", "singleColor") == {
        "type": "singleColor",
        "config": {},
    }
    assert _at(out, "virtuals", 1) == {"id": "w", "effect": {}}
    assert _at(out, "scenes", "s", "virtuals", "x") == {"action": "stop"}
    assert _at(out, "user_presets", "singleColor") == _at(
        raw, "user_presets", "singleColor"
    )
    assert raw == _saved_before_triggers()  # not mutated


@pytest.mark.parametrize("stored", ["tempo beat", "kick", "volume beat"])
def test_real_strobe_trigger_step_keeps_a_stored_trigger(stored: str) -> None:
    raw: dict[str, object] = {
        "schema_version": 5,
        "virtuals": [
            {
                "id": "v",
                "effect": {
                    "type": "real_strobe",
                    "config": _strobe_config(bass_strobe_trigger=stored),
                },
            }
        ],
        "user_presets": {
            "real_strobe": {
                "p": {"name": "P", "config": {"bass_strobe_trigger": stored}}
            }
        },
    }
    out = migrate_to(6, raw)
    assert _at(out, "virtuals", 0, "effect", "config", "bass_strobe_trigger") == stored
    assert _at(out, "user_presets", "real_strobe", "p", "config") == {
        "bass_strobe_trigger": stored
    }


def test_real_strobe_trigger_step_without_a_config() -> None:
    """A virtual or a preset without one runs on the defaults, so it gets the
    old trigger. A scene skips such an entry, and must go on skipping it."""
    bare: dict[str, object] = {"type": "real_strobe"}
    out = migrate_to(
        6,
        {
            "schema_version": 5,
            "virtuals": [{"id": "v", "effect": bare, "effects": {"real_strobe": bare}}],
            "scenes": {"s": {"name": "S", "virtuals": {"v": bare}}},
            "user_presets": {"real_strobe": {"p": {"name": "P"}}},
        },
    )
    saved = {"bass_strobe_trigger": "volume beat"}
    assert _at(out, "virtuals", 0, "effect", "config") == saved
    assert _at(out, "virtuals", 0, "effects", "real_strobe", "config") == saved
    assert _at(out, "user_presets", "real_strobe", "p", "config") == saved
    assert _at(out, "scenes", "s", "virtuals", "v") == bare


def test_real_strobe_trigger_step_is_idempotent() -> None:
    once = keep_real_strobe_trigger(_saved_before_triggers())
    assert keep_real_strobe_trigger(once) == once


@pytest.mark.parametrize(
    "raw",
    [
        {"virtuals": "junk", "scenes": [], "user_presets": None},
        {"virtuals": ["junk", {"effect": None, "effects": []}]},
        {"scenes": {"s": "junk", "t": {"virtuals": []}}},
        {"user_presets": {"real_strobe": ["junk"]}},
        {"user_presets": {"real_strobe": {"p": "junk", "q": {"config": None}}}},
    ],
)
def test_real_strobe_trigger_step_passes_malformed_entries_through(
    raw: dict[str, object],
) -> None:
    assert keep_real_strobe_trigger(raw) == raw
