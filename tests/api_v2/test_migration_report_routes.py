"""/api/v2/system/migration-report: what the last update of the config changed."""

import json
from datetime import datetime
from pathlib import Path
from typing import Literal, get_args
from unittest.mock import MagicMock

import pytest

from ledfx.api.v2.models import migration_report as models
from ledfx.configuration.migration_report import write_report
from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION, report
from ledfx.configuration.migrations.report import (
    Cause,
    MigrationReport,
    Thing,
    no_such,
)
from ledfx.configuration.models import (
    DeviceEntry,
    IntegrationEntry,
    LedFxConfig,
    Playlist,
    Preset,
    SavedGradient,
    Scene,
    Venue,
    VirtualEntry,
)
from tests.api_v2.virtuals_client import Client, expect_problem
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import enter_safe_mode

REPORT = "/api/v2/system/migration-report"
SEEN = {"acknowledged": True}
NO_VIRTUAL = Cause("missing_reference", "why the virtual is missing", "virtual")
NO_SCENE = Cause("missing_reference", "why the scene is missing", "scene")
# The report names it, but it was deleted since.
DELETED_PLAYLIST = {"kind": "playlist", "id": None, "name": None, "effect_id": None}


@pytest.fixture
def v2_ledfx(tmp_path: Path) -> MagicMock:
    """A core whose config went through a migration that changed ids."""
    core = fake_ledfx()
    core.config_dir = str(tmp_path)
    core.config.scenes["scn_party00000"] = Scene(name="Party (2)")
    report = MigrationReport()
    report.ids["virtuals"]["desk"] = "vrt_desk000000"
    report.ids["venues"]["stage"] = "ven_stage00000"
    report.ids["user_presets"]["rainbow"] = {"calm": "pre_ca1m000000"}
    report.add_renamed("scene", "scn_party00000", "Party", "Party (2)")
    party: Thing = {"kind": "scene", "id": "scn_party00000"}
    report.add_removed("scenes.party.virtuals.gone", NO_VIRTUAL, party)
    report.add_removed("startup_scene_id", NO_SCENE, None)
    night: Thing = {"kind": "playlist", "id": "pls_deleted000"}
    report.add_kept("playlists.night.items.0", NO_SCENE, night, "gone")
    report.add_kept("playlists.night.items.1", NO_SCENE, night)
    core.config.migration_report = write_report(
        str(tmp_path), report, 0, "/somewhere/config_backup_VERSION_0.json"
    )
    return core


def report_file(core: MagicMock) -> Path:
    return Path(core.config_dir) / core.config.migration_report.file


async def test_the_report_is_served(v2_client: Client, v2_ledfx: MagicMock) -> None:
    resp = await v2_client.get(REPORT)
    assert resp.status == 200
    body = await resp.json()
    created = v2_ledfx.config.migration_report.created  # "+00:00" where v2 has "Z"
    assert datetime.fromisoformat(body.pop("created_at")) == (
        datetime.fromisoformat(created)
    )
    assert body == {
        "from": 0,
        "to": CURRENT_SCHEMA_VERSION,
        "backup": "config_backup_VERSION_0.json",
        "acknowledged": False,
        "ids": {
            "devices": {},
            "virtuals": {"desk": "vrt_desk000000"},
            "scenes": {},
            "playlists": {},
            "pad_sets": {"stage": "ven_stage00000"},
            "integrations": {},
            "user_presets": {"rainbow": {"calm": "pre_ca1m000000"}},
        },
        "renamed": [
            {
                "kind": "scene",
                "id": "scn_party00000",
                "from": "Party",
                "to": "Party (2)",
            }
        ],
        "removed": [
            {
                "path": "scenes.party.virtuals.gone",
                "reason": NO_VIRTUAL.reason,
                "code": "missing_reference",
                "missing": "virtual",
                "thing": {
                    "kind": "scene",
                    "id": "scn_party00000",
                    "name": "Party (2)",
                    "effect_id": None,
                },
            },
            {
                "path": "startup_scene_id",
                "reason": NO_SCENE.reason,
                "code": "missing_reference",
                "missing": "scene",
                "thing": None,
            },
        ],
        "kept": [
            {
                "path": "playlists.night.items.0",
                "reason": NO_SCENE.reason,
                "code": "missing_reference",
                "missing": "scene",
                "thing": DELETED_PLAYLIST,
                "value": "gone",
            },
            {
                "path": "playlists.night.items.1",
                "reason": NO_SCENE.reason,
                "code": "missing_reference",
                "missing": "scene",
                "thing": DELETED_PLAYLIST,
                "value": None,
            },
        ],
    }


def _store_a_thing(config: LedFxConfig, thing: Thing) -> None:
    """Put a thing called "Now" in config, under the id that thing has."""
    id = thing["id"]
    match thing["kind"]:
        case "device":
            entry = DeviceEntry(id=id, type="govee", config={"name": "Now"})
            config.devices.append(entry)
        case "integration":
            config.integrations.append(
                IntegrationEntry(id=id, type="qlc", config={"name": "Now"})
            )
        case "virtual":
            config.virtuals.append(
                VirtualEntry.model_validate({"id": id, "config": {"name": "Now"}})
            )
        case "playlist":
            config.playlists[id] = Playlist(id=id, name="Now", items=[])
        case "venue":
            config.venues[id] = Venue(name="Now")
        case "user_preset":
            config.user_presets["energy"] = {id: Preset(name="Now")}
        case "gradient":
            config.user_gradients[id] = SavedGradient(
                name="Now", value="linear-gradient(90deg, #ff0000 0%, #0000ff 100%)"
            )
        case _:
            raise AssertionError(thing["kind"])


@pytest.mark.parametrize(
    "thing",
    [
        Thing(kind="device", id="lamp"),
        Thing(kind="virtual", id="shelf"),
        Thing(kind="integration", id="qlc"),
        Thing(kind="playlist", id="night"),
        Thing(kind="venue", id="stage"),
        Thing(kind="user_preset", id="calm", effect_type="energy"),
        Thing(kind="gradient", id="grd_dusk000000"),
    ],
    ids=lambda thing: thing["kind"],
)
async def test_an_entry_has_the_name_its_thing_has_now(
    v2_client: Client, v2_ledfx: MagicMock, thing: Thing
) -> None:
    _store_a_thing(v2_ledfx.config, thing)
    report = MigrationReport()
    report.add_removed("somewhere", Cause("became_gap", "why"), thing)
    v2_ledfx.config.migration_report = write_report(
        v2_ledfx.config_dir, report, 6, None
    )
    (removed,) = (await (await v2_client.get(REPORT)).json())["removed"]
    kind = "pad_set" if thing["kind"] == "venue" else thing["kind"]
    assert removed["thing"] == {
        "kind": kind,
        "id": thing["id"],
        "name": "Now",
        "effect_id": thing.get("effect_type"),
    }


def test_v2_has_every_kind_that_the_file_can_have() -> None:
    for stored, shown in (
        (report.ReportedKind, models.ReportedKind),
        (report.ThingKind, models.ThingKind),
    ):
        (kinds, _) = get_args(shown)
        assert set(get_args(kinds)) == {*get_args(stored)} - {"venue"} | {"pad_set"}


async def test_the_report_calls_a_venue_a_pad_set(
    v2_client: Client, v2_ledfx: MagicMock
) -> None:
    """The file has the word of config.json."""
    report = MigrationReport()
    report.add_renamed("venue", "ven_stage00000", "Stage", "Stage (2)")
    report.add_removed("integrations.desk", no_such("venue"), None)
    v2_ledfx.config.migration_report = write_report(
        v2_ledfx.config_dir, report, 6, None
    )
    shown = await (await v2_client.get(REPORT)).json()
    assert shown["renamed"][0]["kind"] == "pad_set"
    (removed,) = shown["removed"]
    assert removed["missing"] == "pad_set"


# As main wrote it at e763f4cdb, for a Govee light with 300 segments and two
# equal gradients. No release wrote one like it, but people run main.
BEFORE_THE_CODES = """{
    "from": 6,
    "to": 9,
    "created": "2026-12-22T12:38:39+11:00",
    "backup": "config_backup_VERSION_20261222-123839.json",
    "ids": {
        "devices": {},
        "virtuals": {},
        "scenes": {},
        "playlists": {},
        "integrations": {},
        "venues": {},
        "user_presets": {}
    },
    "renamed": [],
    "removed": [
        {
            "path": "devices.lamp.config.pixel_count",
            "reason": "a Govee light has at most 255 segments: it had 300, and has 255 now"
        }
    ],
    "kept": [
        {
            "path": "user_gradients.Second",
            "reason": "It equals another saved gradient, which lights refer to now",
            "value": "First"
        }
    ]
}"""


async def test_a_report_from_before_the_codes_is_served(
    v2_client: Client, v2_ledfx: MagicMock
) -> None:
    report_file(v2_ledfx).write_text(BEFORE_THE_CODES, encoding="utf-8")
    resp = await v2_client.get(REPORT)
    assert resp.status == 200
    report = await resp.json()
    assert report["removed"] == [
        {
            "path": "devices.lamp.config.pixel_count",
            "code": None,
            "reason": "a Govee light has at most 255 segments: "
            "it had 300, and has 255 now",
            "missing": None,
            "thing": None,
        }
    ]
    assert report["kept"] == [
        {
            "path": "user_gradients.Second",
            "code": None,
            "reason": "It equals another saved gradient, which lights refer to now",
            "missing": None,
            "thing": None,
            "value": "First",
        }
    ]
    assert (await v2_client.patch(REPORT, json=SEEN)).status == 200


@pytest.mark.parametrize("kind", ["device", "virtual", "integration"])
async def test_of_two_things_with_one_id_the_first_is_named(
    v2_client: Client,
    v2_ledfx: MagicMock,
    kind: Literal["device", "virtual", "integration"],
) -> None:
    """It is the one that runs."""
    config = v2_ledfx.config
    for name in ("Runs", "Doesn't"):
        named: dict[str, object] = {"name": name}
        config.devices.append(DeviceEntry(id="lamp", type="govee", config=named))
        config.virtuals.append(
            VirtualEntry.model_validate({"id": "lamp", "config": named})
        )
        config.integrations.append(
            IntegrationEntry(id="lamp", type="qlc", config=named)
        )
    report = MigrationReport()
    lamp: Thing = {"kind": kind, "id": "lamp"}
    report.add_removed("somewhere", Cause("became_gap", "why"), lamp)
    v2_ledfx.config.migration_report = write_report(
        v2_ledfx.config_dir, report, 6, None
    )
    (removed,) = (await (await v2_client.get(REPORT)).json())["removed"]
    assert removed["thing"]["name"] == "Runs"


async def test_a_virtual_reported_by_its_old_id_is_found(
    v2_client: Client, v2_ledfx: MagicMock
) -> None:
    """The gaps of the matrix editor are reported before the new ids."""
    v2_ledfx.config.virtuals.append(
        VirtualEntry.model_validate(
            {"id": "vrt_desk000000", "config": {"name": "Desk"}}
        )
    )
    report = MigrationReport()
    report.ids["virtuals"]["desk"] = "vrt_desk000000"
    desk: Thing = {"kind": "virtual", "id": "desk"}
    report.add_removed("virtuals.desk.segments", Cause("became_gap", "why"), desk)
    v2_ledfx.config.migration_report = write_report(
        v2_ledfx.config_dir, report, 0, None
    )
    (removed,) = (await (await v2_client.get(REPORT)).json())["removed"]
    assert (removed["thing"]["id"], removed["thing"]["name"]) == (
        "vrt_desk000000",
        "Desk",
    )


async def test_a_patch_says_that_the_user_has_seen_it(
    v2_client: Client, v2_ledfx: MagicMock
) -> None:
    for _twice in range(2):
        resp = await v2_client.patch(REPORT, json=SEEN)
        assert resp.status == 200
        assert (await resp.json())["acknowledged"] is True
    assert v2_ledfx.config.migration_report.acknowledged is True
    v2_ledfx.config_store.request_save.assert_called_once_with()
    assert (await (await v2_client.get(REPORT)).json())["acknowledged"] is True


@pytest.mark.parametrize("body", [{}, {"acknowledged": False}, {**SEEN, "from": 1}])
async def test_nothing_else_can_be_changed(
    v2_client: Client, v2_ledfx: MagicMock, body: dict[str, bool | int]
) -> None:
    resp = await v2_client.patch(REPORT, json=body)
    await expect_problem(resp, 422, "validation")
    assert v2_ledfx.config.migration_report.acknowledged is False


async def test_without_a_report_there_is_nothing_to_acknowledge(
    v2_client: Client, v2_ledfx: MagicMock
) -> None:
    v2_ledfx.config.migration_report = None
    resp = await v2_client.get(REPORT)
    assert (resp.status, await resp.json()) == (200, None)
    await expect_problem(await v2_client.patch(REPORT, json=SEEN), 409, "conflict")


@pytest.mark.parametrize("content", [None, "{", "null", "[]", json.dumps({"from": 0})])
async def test_a_report_that_cant_be_read_is_unavailable(
    v2_client: Client, v2_ledfx: MagicMock, content: str | None
) -> None:
    if content is None:
        report_file(v2_ledfx).unlink()
    else:
        report_file(v2_ledfx).write_text(content, encoding="utf-8")
    await expect_problem(await v2_client.get(REPORT), 503, "unavailable")
    resp = await v2_client.patch(REPORT, json=SEEN)
    await expect_problem(resp, 503, "unavailable")
    assert v2_ledfx.config.migration_report.acknowledged is False


async def test_safe_mode_refuses_the_patch(
    v2_client: Client, v2_ledfx: MagicMock
) -> None:
    enter_safe_mode(v2_ledfx)
    await expect_problem(await v2_client.patch(REPORT, json=SEEN), 409, "safe-mode")
    assert (await v2_client.get(REPORT)).status == 200
