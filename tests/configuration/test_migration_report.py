"""The report of a migration that changed ids: written beside config.json,
named by it, and served by the API (docs of the shapes: the endpoints)."""

import errno
import json
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from aiohttp import web

from ledfx.api.config import ConfigEndpoint
from ledfx.api.info import InfoEndpoint
from ledfx.api.migration_report import MigrationReportEndpoint
from ledfx.api.migration_report_ack import MigrationReportAckEndpoint
from ledfx.api.v2.models.migration_report import MigrationReport as V2Report
from ledfx.configuration import migrations
from ledfx.configuration.migration_report import write_report
from ledfx.configuration.migrations import (
    CURRENT_SCHEMA_VERSION,
    MIGRATIONS,
    ReportingStep,
)
from ledfx.configuration.migrations.new_ids import give_new_ids
from ledfx.configuration.migrations.report import MigrationReport, no_such
from ledfx.configuration.models import MigrationReportFile
from ledfx.configuration.store import ConfigStore
from ledfx.ids import IdKind, is_id
from tests.test_utilities.fake_ledfx import fake_ledfx

OLD: dict[str, object] = {
    "configuration_version": "2.3.6",
    "virtuals": [{"id": "desk", "config": {"name": "Desk"}}],
    "scenes": {"party": {"name": "Party"}, "party-1": {"name": "Party"}},
}
SNAPSHOT: dict[str, object] = {
    "version": 1,
    "phase": "pending",
    "silence_scene_id": "party",
    "virtuals": {"desk": {"active": True, "effect_type": None, "effect_config": None}},
    "playlist": {"active": False},
}


# The step that gives new ids, which MIGRATIONS doesn't have yet.
NEW_IDS = ReportingStep(CURRENT_SCHEMA_VERSION + 1, give_new_ids)


@pytest.fixture(autouse=True)
def new_ids_step(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(migrations, "MIGRATIONS", [*MIGRATIONS, NEW_IDS])
    for module in (
        "ledfx.api.config",
        "ledfx.configuration.migration_report",
        "ledfx.configuration.store",
    ):
        monkeypatch.setattr(f"{module}.CURRENT_SCHEMA_VERSION", NEW_IDS.to)


def write_config(config_dir: Path, config: dict[str, object]) -> None:
    (config_dir / "config.json").write_text(json.dumps(config), encoding="utf-8")


def config_on_disk(config_dir: Path) -> dict[str, object]:
    return json.loads((config_dir / "config.json").read_text(encoding="utf-8"))


def reports_in(config_dir: Path) -> list[Path]:
    return sorted(config_dir.glob("config_migration_*.json"))


def core_with(store: ConfigStore) -> MagicMock:
    core = fake_ledfx()
    core.config = store.data
    core.config_store = store
    core.config_dir = store.config_dir
    core.http.base_url = "http://localhost:8888"
    core.silence_scene = None
    return core


async def body_of(response: web.Response) -> dict[str, object]:
    assert response.status == 200
    return json.loads(response.text or "")


# ---- at load ----


def test_a_migration_writes_a_report_that_config_json_names(tmp_path: Path) -> None:
    write_config(tmp_path, OLD)
    store = ConfigStore.load(str(tmp_path))
    (path,) = reports_in(tmp_path)
    report = json.loads(path.read_text(encoding="utf-8"))
    (virtual,) = store.data.virtuals
    first, second = store.data.scenes
    assert report["ids"]["virtuals"] == {"desk": virtual.id}
    assert report["ids"]["scenes"] == {"party": first, "party-1": second}
    assert report["renamed"] == [
        {"kind": "scene", "id": second, "from": "Party", "to": "Party (2)"}
    ]
    assert (report["removed"], report["kept"]) == ([], [])
    assert (report["from"], report["to"]) == (0, NEW_IDS.to)
    (backup,) = tmp_path.glob("config_backup_VERSION_*.json")
    assert report["backup"] == backup.name
    stored = store.data.migration_report
    assert stored is not None
    assert (stored.file, stored.created) == (path.name, report["created"])
    assert config_on_disk(tmp_path)["migration_report"] == stored.model_dump()


def test_the_next_start_keeps_the_report(tmp_path: Path) -> None:
    write_config(tmp_path, OLD)
    first = ConfigStore.load(str(tmp_path))
    second = ConfigStore.load(str(tmp_path))
    assert second.data.migration_report == first.data.migration_report
    assert second.serialise() == first.serialise()
    assert len(reports_in(tmp_path)) == 1


def test_a_config_with_nothing_to_report_gets_none(tmp_path: Path) -> None:
    write_config(tmp_path, {"configuration_version": "2.3.6", "port": 1234})
    store = ConfigStore.load(str(tmp_path))
    assert store.data.migration_report is None
    assert reports_in(tmp_path) == []


def test_the_silence_scenes_file_gets_the_new_ids(tmp_path: Path) -> None:
    write_config(tmp_path, OLD)
    recovery = tmp_path / "silence_scene_recovery.json"
    recovery.write_text(json.dumps(SNAPSHOT), encoding="utf-8")
    store = ConfigStore.load(str(tmp_path))
    snapshot = json.loads(recovery.read_text(encoding="utf-8"))
    assert list(snapshot["virtuals"]) == [store.data.virtuals[0].id]
    assert is_id(IdKind.SCENE, snapshot["silence_scene_id"])


def test_a_damaged_silence_file_is_left_alone(tmp_path: Path) -> None:
    write_config(tmp_path, OLD)
    recovery = tmp_path / "silence_scene_recovery.json"
    recovery.write_text("{", encoding="utf-8")
    assert ConfigStore.load(str(tmp_path)).error is None
    assert recovery.read_text(encoding="utf-8") == "{"


# ---- when something goes wrong ----


@pytest.mark.parametrize("failing", ["write_report", "write_atomically"])
def test_without_a_report_config_json_stays_the_old_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    """A full disk, say. LedFx runs with the new ids, but saves nothing. The
    next start migrates again, and gets the same ids."""
    write_config(tmp_path, OLD)
    recovery = tmp_path / "silence_scene_recovery.json"
    recovery.write_text(json.dumps(SNAPSHOT), encoding="utf-8")
    with monkeypatch.context() as broken:
        broken.setattr(
            f"ledfx.configuration.store.{failing}",
            MagicMock(side_effect=OSError("disk full")),
        )
        store = ConfigStore.load(str(tmp_path))
    assert store.error is not None
    assert "disk full" in store.error
    assert config_on_disk(tmp_path) == OLD

    again = ConfigStore.load(str(tmp_path))
    assert again.error is None
    assert again.data.virtuals == store.data.virtuals
    assert config_on_disk(tmp_path)["schema_version"] == NEW_IDS.to


# Half of an emoji: JSON can hold it, but UTF-8 has no bytes for it. Both names
# are the same but for case, so the report names them.
HALF_AN_EMOJI: dict[str, object] = {
    "configuration_version": "2.3.6",
    "scenes": {
        "fire": {"name": "Fire \ud83d"},
        "fire-1": {"name": "fire \ud83d"},
    },
}


def test_a_report_can_hold_half_an_emoji(tmp_path: Path) -> None:
    write_config(tmp_path, HALF_AN_EMOJI)
    store = ConfigStore.load(str(tmp_path))
    assert store.error is None
    names = {scene.name for scene in store.data.scenes.values()}
    assert names == {"Fire \ud83d", "fire \ud83d (2)"}
    assert config_on_disk(tmp_path)["schema_version"] == NEW_IDS.to
    [report] = reports_in(tmp_path)
    assert "fire \\ud83d (2)" in report.read_text(encoding="utf-8")


def test_without_a_backup_config_json_stays_the_old_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_config(tmp_path, OLD)
    with monkeypatch.context() as broken:
        broken.setattr(
            "ledfx.configuration.store.shutil.copyfileobj",
            MagicMock(side_effect=OSError("disk full")),
        )
        store = ConfigStore.load(str(tmp_path))
    assert store.error is not None
    assert config_on_disk(tmp_path) == OLD
    assert reports_in(tmp_path) == []

    again = ConfigStore.load(str(tmp_path))
    assert again.error is None
    assert again.data.virtuals == store.data.virtuals


def test_a_step_that_fails_leaves_the_config_for_the_next_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_config(tmp_path, OLD)
    with monkeypatch.context() as broken:
        broken.setattr(
            "ledfx.configuration.migrations.new_ids._replace_gaps",
            MagicMock(side_effect=RuntimeError("a bug")),
        )
        store = ConfigStore.load(str(tmp_path))
    assert store.error is not None
    assert config_on_disk(tmp_path) == OLD

    assert ConfigStore.load(str(tmp_path)).error is None
    assert config_on_disk(tmp_path)["schema_version"] == NEW_IDS.to


def test_the_restored_backup_gives_the_same_ids(tmp_path: Path) -> None:
    """After a trip to an older release, so that what keeps the ids, such as
    Home Assistant, still finds its things."""
    write_config(tmp_path, OLD)
    first = ConfigStore.load(str(tmp_path)).data
    [backup] = tmp_path.glob("config_backup_VERSION_*.json")
    backup.replace(tmp_path / "config.json")
    second = ConfigStore.load(str(tmp_path)).data
    assert second.virtuals == first.virtuals
    assert second.scenes == first.scenes


def test_power_lost_before_the_save_changes_no_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The report and the silence scene's file are new, config.json is old."""
    write_config(tmp_path, OLD)
    recovery = tmp_path / "silence_scene_recovery.json"
    recovery.write_text(json.dumps(SNAPSHOT), encoding="utf-8")
    with monkeypatch.context() as killed:
        killed.setattr(ConfigStore, "save_now", MagicMock(side_effect=SystemExit))
        with pytest.raises(SystemExit):
            ConfigStore.load(str(tmp_path))
    assert config_on_disk(tmp_path) == OLD
    snapshot = recovery.read_text(encoding="utf-8")

    store = ConfigStore.load(str(tmp_path))
    assert list(json.loads(snapshot)["virtuals"]) == [store.data.virtuals[0].id]
    assert recovery.read_text(encoding="utf-8") == snapshot


# ---- over the API ----


async def test_info_says_that_there_is_a_report(tmp_path: Path) -> None:
    write_config(tmp_path, OLD)
    core = core_with(ConfigStore.load(str(tmp_path)))
    (path,) = reports_in(tmp_path)
    report = json.loads(path.read_text(encoding="utf-8"))
    info = await body_of(await InfoEndpoint(core).get())
    assert info["migration_report"] == {
        "file": path.name,
        "from": 0,
        "to": NEW_IDS.to,
        "created": report["created"],
        "acknowledged": False,
    }


async def test_the_report_is_served_and_acknowledged(tmp_path: Path) -> None:
    write_config(tmp_path, OLD)
    core = core_with(ConfigStore.load(str(tmp_path)))
    (path,) = reports_in(tmp_path)
    report = json.loads(path.read_text(encoding="utf-8"))
    served = await body_of(await MigrationReportEndpoint(core).get())
    assert served == {
        "status": "success",
        "migration_report": {**report, "acknowledged": False},
    }

    for _twice in range(2):
        answer = await body_of(await MigrationReportAckEndpoint(core).post())
        assert answer == {"status": "success"}
    assert core.config_store.save_now()

    reloaded = core_with(ConfigStore.load(str(tmp_path)))
    served = await body_of(await MigrationReportEndpoint(reloaded).get())
    assert served["migration_report"] == {**report, "acknowledged": True}
    info = await body_of(await InfoEndpoint(reloaded).get())
    about = info["migration_report"]
    assert isinstance(about, dict)
    assert about["acknowledged"] is True


async def test_a_step_before_the_new_ids_reports_a_thing_that_has_one_now(
    tmp_path: Path,
) -> None:
    """The Govee step knows the lamp by its old id. v2 gives the new one, and
    v1 only what it always did."""
    lamp = {
        "id": "lamp",
        "type": "govee",
        "config": {"name": "Lamp", "ip_address": "127.0.0.1", "pixel_count": 300},
    }
    write_config(tmp_path, {"schema_version": 6, "devices": [lamp]})
    core = core_with(ConfigStore.load(str(tmp_path)))
    (device,) = core.config.devices
    assert is_id(IdKind.DEVICE, device.id)
    device.config["name"] = "Bedside"
    report_file = core.config.migration_report
    stored = await core.migration_reports.read(report_file)

    v2 = V2Report.of(stored, core.migration_reports, acknowledged=False)
    (removed,) = v2.removed
    assert removed.thing is not None
    assert (removed.thing.id, removed.thing.name) == (device.id, "Bedside")

    served = (await body_of(await MigrationReportEndpoint(core).get()))[
        "migration_report"
    ]
    assert isinstance(served, dict)
    assert served["removed"] == [{"path": removed.path, "reason": removed.reason}]


async def test_v1_shows_what_a_kept_reference_names(tmp_path: Path) -> None:
    report = MigrationReport()
    report.add_kept("somewhere", no_such("scene"), None, "gone")
    core = core_with(ConfigStore.load(str(tmp_path)))
    core.config.migration_report = write_report(str(tmp_path), report, 6, None)
    served = (await body_of(await MigrationReportEndpoint(core).get()))[
        "migration_report"
    ]
    assert isinstance(served, dict)
    assert served["kept"] == [
        {"path": "somewhere", "reason": "no such scene", "value": "gone"}
    ]


async def test_without_a_report_v1_says_failed(tmp_path: Path) -> None:
    core = core_with(ConfigStore.load(str(tmp_path)))
    for response in (
        await MigrationReportEndpoint(core).get(),
        await MigrationReportAckEndpoint(core).post(),
    ):
        answer = await body_of(response)
        assert answer == {
            "status": "failed",
            "payload": {"type": "error", "reason": "There is no migration report"},
        }
    info = await body_of(await InfoEndpoint(core).get())
    assert info["migration_report"] is None


@pytest.mark.parametrize(
    "name", ["config.json", "../other.json", "config_migration_0_6_mine.json"]
)
async def test_only_a_report_is_ever_opened(tmp_path: Path, name: str) -> None:
    """A config.json edited by hand, or by someone else, may name any file. Here
    each holds a real report, so only its name can be what is wrong."""
    config_dir = tmp_path / "ledfx"
    config_dir.mkdir()
    write_config(config_dir, OLD)
    store = ConfigStore.load(str(config_dir))
    (report,) = reports_in(config_dir)
    (config_dir / name).write_bytes(report.read_bytes())
    store.data.migration_report = MigrationReportFile(
        file=name, from_version=0, to_version=6, created="now"
    )
    answer = await body_of(await MigrationReportEndpoint(core_with(store)).get())
    assert answer["status"] == "failed"


@pytest.mark.parametrize("content", ["null", "[]", "{}"])
async def test_a_file_that_holds_no_report_isnt_served(
    tmp_path: Path, content: str
) -> None:
    write_config(tmp_path, OLD)
    core = core_with(ConfigStore.load(str(tmp_path)))
    (path,) = reports_in(tmp_path)
    path.write_text(content, encoding="utf-8")
    answer = await body_of(await MigrationReportEndpoint(core).get())
    assert answer["status"] == "failed"


def import_of(config: dict[str, object]) -> MagicMock:
    """The request that imports config."""
    request = MagicMock()

    async def imported_file() -> dict[str, object]:
        return config

    request.json = imported_file
    return request


async def test_an_import_writes_a_report_of_its_own(tmp_path: Path) -> None:
    """The one that the imported file names is not here."""
    core = core_with(ConfigStore.load(str(tmp_path)))
    theirs = {"file": "config.json", "from_version": 0, "to_version": 6, "created": ""}
    request = import_of({**OLD, "migration_report": theirs})
    await body_of(await ConfigEndpoint(core).post(request))
    (path,) = reports_in(tmp_path)
    (backup,) = tmp_path.glob("config_backup_IMPORT_*.json")
    report = json.loads(path.read_text(encoding="utf-8"))
    assert (report["backup"], list(report["ids"]["virtuals"])) == (
        backup.name,
        ["desk"],
    )
    stored = config_on_disk(tmp_path)["migration_report"]
    assert isinstance(stored, dict)
    assert stored["file"] == path.name


async def test_an_imported_config_brings_no_report_along(tmp_path: Path) -> None:
    """The file that it names is on another machine, also when the import
    itself has nothing to report."""
    core = core_with(ConfigStore.load(str(tmp_path)))
    theirs = {"file": "theirs.json", "from_version": 0, "to_version": 6, "created": ""}
    config = {"configuration_version": "2.3.6", "port": 1234}
    await body_of(
        await ConfigEndpoint(core).post(
            import_of({**config, "migration_report": theirs})
        )
    )
    stored = config_on_disk(tmp_path)
    assert (stored["port"], stored["migration_report"]) == (1234, None)


async def test_an_import_may_hold_half_an_emoji(tmp_path: Path) -> None:
    core = core_with(ConfigStore.load(str(tmp_path)))
    await body_of(await ConfigEndpoint(core).post(import_of(HALF_AN_EMOJI)))
    [report] = reports_in(tmp_path)
    assert "fire \\ud83d (2)" in report.read_text(encoding="utf-8")


async def test_an_import_with_no_room_for_the_report_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def disk_is_full(*_report: object) -> MigrationReportFile:
        raise OSError(errno.ENOSPC, "No space left on device")

    core = core_with(ConfigStore.load(str(tmp_path)))
    before = config_on_disk(tmp_path)
    monkeypatch.setattr("ledfx.settings.write_report", disk_is_full)
    response = await ConfigEndpoint(core).post(import_of(OLD))
    assert response.status == 500
    assert config_on_disk(tmp_path) == before
    core.loop.call_soon_threadsafe.assert_not_called()


async def test_an_import_writes_its_report_off_the_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    written_on: list[threading.Thread] = []

    def record_thread(
        config_dir: str, report: MigrationReport, from_version: int, backup: str | None
    ) -> MigrationReportFile:
        written_on.append(threading.current_thread())
        return write_report(config_dir, report, from_version, backup)

    monkeypatch.setattr("ledfx.settings.write_report", record_thread)
    core = core_with(ConfigStore.load(str(tmp_path)))

    await body_of(await ConfigEndpoint(core).post(import_of(OLD)))

    assert len(written_on) == 1
    assert written_on[0] is not threading.current_thread()
