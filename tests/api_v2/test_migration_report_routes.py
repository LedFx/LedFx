"""/api/v2/system/migration-report: what the last update of the config changed."""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.migration_report import write_report
from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.migrations.report import MigrationReport
from tests.api_v2.virtuals_client import Client, expect_problem
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import enter_safe_mode

REPORT = "/api/v2/system/migration-report"
SEEN = {"acknowledged": True}


@pytest.fixture
def v2_ledfx(tmp_path: Path) -> MagicMock:
    """A core whose config went through a migration that changed ids."""
    core = fake_ledfx()
    core.config_dir = str(tmp_path)
    report = MigrationReport()
    report.ids["virtuals"]["desk"] = "vrt_desk000000"
    report.ids["user_presets"]["rainbow"] = {"calm": "pre_ca1m000000"}
    report.add_renamed("scene", "scn_party00000", "Party", "Party (2)")
    report.add_removed("scenes.party.virtuals.gone", "it names no virtual")
    report.add_kept("playlists.night.items.0", "it names no scene", "gone")
    report.add_kept("playlists.night.items.1", "it names no scene")
    core.config.migration_report = write_report(
        str(tmp_path), report, 0, "/somewhere/config_backup_VERSION_0.json"
    )
    return core


def report_file(core: MagicMock) -> Path:
    return Path(core.config_dir) / core.config.migration_report.file


async def test_the_report_is_served(v2_client: Client, v2_ledfx: MagicMock) -> None:
    resp = await v2_client.get(REPORT)
    assert resp.status == 200
    assert await resp.json() == {
        "from": 0,
        "to": CURRENT_SCHEMA_VERSION,
        "created": v2_ledfx.config.migration_report.created,
        "backup": "config_backup_VERSION_0.json",
        "acknowledged": False,
        "ids": {
            "devices": {},
            "virtuals": {"desk": "vrt_desk000000"},
            "scenes": {},
            "playlists": {},
            "venues": {},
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
            {"path": "scenes.party.virtuals.gone", "reason": "it names no virtual"}
        ],
        "kept": [
            {
                "path": "playlists.night.items.0",
                "reason": "it names no scene",
                "value": "gone",
            },
            {
                "path": "playlists.night.items.1",
                "reason": "it names no scene",
                "value": None,
            },
        ],
    }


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
