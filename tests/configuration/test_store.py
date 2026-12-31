import asyncio
import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from ledfx.configuration.fields import SceneId
from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.migrations.new_ids import computed_id
from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.models import (
    DeviceEntry,
    EffectEntry,
    LedFxConfig,
    Scene,
    VirtualConfig,
    VirtualEntry,
)
from ledfx.configuration.store import (
    QUARANTINE_FILE_NAME,
    ConfigStore,
    backup_config_file,
)
from ledfx.ids import IdKind
from tests.test_utilities.logged import logged
from tests.test_utilities.loop_in_thread import loop_running_in_another_thread
from tests.test_utilities.sentences import key_of


def _write(tmp_path: Path, data: object) -> Path:
    path = tmp_path / "config.json"
    path.write_text(
        data if isinstance(data, str) else json.dumps(data), encoding="utf-8"
    )
    return path


def _backups(tmp_path: Path, reason: str) -> list[str]:
    return sorted(p.name for p in tmp_path.iterdir() if f"backup_{reason}_" in p.name)


def test_missing_file_creates_defaults(tmp_path: Path) -> None:
    store = ConfigStore.load(str(tmp_path))
    assert store.data.port == 8888
    on_disk = json.loads((tmp_path / "config.json").read_text())
    assert on_disk["schema_version"] == CURRENT_SCHEMA_VERSION
    assert on_disk["configuration_version"] == "2.3.6"


def test_lights_go_dark_when_they_stop_on_a_new_installation(tmp_path: Path) -> None:
    assert ConfigStore.load(str(tmp_path)).data.flush_on_deactivate is True
    # And after a restart.
    assert ConfigStore.load(str(tmp_path)).data.flush_on_deactivate is True


def test_without_a_readable_config_ledfx_runs_as_a_new_installation(
    tmp_path: Path,
) -> None:
    _write(tmp_path, "{not json")
    assert ConfigStore.load(str(tmp_path)).data.flush_on_deactivate is True


def test_a_new_installation_finds_beats_with_beatnn(tmp_path: Path) -> None:
    assert ConfigStore.load(str(tmp_path)).data.audio.tempo_method == "beatnn"
    # And after a restart.
    assert ConfigStore.load(str(tmp_path)).data.audio.tempo_method == "beatnn"
    # And when config.json can't be read.
    _write(tmp_path, "{not json")
    assert ConfigStore.load(str(tmp_path)).data.audio.tempo_method == "beatnn"


def test_saved_file_keeps_legacy_version_marker_for_downgrades(tmp_path: Path) -> None:
    # Pre-overhaul builds must see configuration_version 2.3.6.
    _write(tmp_path, {"schema_version": CURRENT_SCHEMA_VERSION, "port": 1})
    store = ConfigStore.load(str(tmp_path))
    store.data.port = 2
    assert store.save_now()
    on_disk = json.loads((tmp_path / "config.json").read_text())
    assert on_disk["configuration_version"] == "2.3.6"
    assert on_disk["port"] == 2


def test_corrupt_json_enters_safe_mode_and_never_overwrites(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = _write(tmp_path, "{not json")
    store = ConfigStore.load(str(tmp_path))
    assert store.error is not None
    assert store.data.port == 8888
    assert _backups(tmp_path, "DECODE")
    caplog.clear()
    store.data.port = 9999
    assert store.save_now() is False
    assert store.save_now() is False
    assert path.read_text() == "{not json"
    assert len(logged(caplog, "ledfx.configuration.store", logging.ERROR)) == 1


@pytest.mark.parametrize(
    ("contents", "key", "values"),
    [
        (
            b'{\n"port": 1\n"secret": "hunter2"}',
            "settings_file_has_mistake",
            {"line": 3},
        ),
        (b"\n", "settings_file_empty", {}),
        (b'{"a": "\xff"}', "settings_file_damaged", {}),
        (
            b"[1, 2]",
            "settings_file_not_of_ledfx",
            {},
        ),
    ],
)
def test_people_read_what_is_wrong(
    tmp_path: Path, contents: bytes, key: str, values: dict[str, int]
) -> None:
    (tmp_path / "config.json").write_bytes(contents)
    store = ConfigStore.load(str(tmp_path))
    assert store.told is not None
    assert (store.told.key, store.told.values) == (key, values)


@pytest.mark.parametrize("is_written", [True, False])
async def test_safe_mode_ends_only_with_a_config_on_the_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, is_written: bool
) -> None:
    _write(tmp_path, "{not json")
    store = ConfigStore.load(str(tmp_path))
    error, told = store.error, store.told
    monkeypatch.setattr(store, "flush", AsyncMock(return_value=is_written))
    assert await store.replace(LedFxConfig()) is is_written
    assert (store.error, store.told) == ((None, None) if is_written else (error, told))


def test_top_level_non_object_is_corrupt(tmp_path: Path) -> None:
    _write(tmp_path, "[1, 2]")
    store = ConfigStore.load(str(tmp_path))
    assert key_of(store.told) == "settings_file_not_of_ledfx"
    assert _backups(tmp_path, "DECODE")


def test_legacy_file_is_migrated_backed_up_and_saved(tmp_path: Path) -> None:
    _write(tmp_path, {"configuration_version": "2.3.6", "port": 1234})
    store = ConfigStore.load(str(tmp_path))
    assert store.error is None
    assert store.data.port == 1234
    assert _backups(tmp_path, "VERSION")
    on_disk = json.loads((tmp_path / "config.json").read_text())
    assert on_disk["schema_version"] == CURRENT_SCHEMA_VERSION


def test_failed_migration_enters_safe_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path, {"configuration_version": "1.0.0", "devices": "broken"})

    def boom(
        raw: dict[str, object], from_version: int, report: MigrationReport
    ) -> dict[str, object]:
        raise RuntimeError("step failed")

    monkeypatch.setattr("ledfx.configuration.store.run_migrations", boom)
    store = ConfigStore.load(str(tmp_path))
    assert "RuntimeError" in str(store.error)
    assert "step failed" not in str(store.error)
    assert _backups(tmp_path, "VERSION")
    assert json.loads((tmp_path / "config.json").read_text())["devices"] == "broken"


def test_newer_schema_version_backs_up_and_loads(tmp_path: Path) -> None:
    _write(tmp_path, {"schema_version": CURRENT_SCHEMA_VERSION + 5, "port": 7})
    store = ConfigStore.load(str(tmp_path))
    assert store.error is None and store.data.port == 7
    assert _backups(tmp_path, "DOWNGRADE")


def test_invalid_top_level_key_is_quarantined_and_defaulted(tmp_path: Path) -> None:
    _write(tmp_path, {"schema_version": CURRENT_SCHEMA_VERSION, "port": "nope"})
    store = ConfigStore.load(str(tmp_path))
    assert store.data.port == 8888
    lines = (tmp_path / QUARANTINE_FILE_NAME).read_text().splitlines()
    record = json.loads(lines[-1])
    assert record["path"] == "port" and record["value"] == "nope"
    assert record["errors"]


def test_quarantined_key_is_saved_as_default_so_it_is_not_quarantined_again(
    tmp_path: Path,
) -> None:
    # The bad value falls back to its default *on disk* too; the
    # original lives only in the quarantine file.
    _write(tmp_path, {"schema_version": CURRENT_SCHEMA_VERSION, "port": "nope"})
    ConfigStore.load(str(tmp_path))
    assert json.loads((tmp_path / "config.json").read_text())["port"] == 8888
    quarantine_file = tmp_path / QUARANTINE_FILE_NAME
    first = quarantine_file.read_text()
    assert first.count("\n") == 1
    ConfigStore.load(str(tmp_path))
    assert quarantine_file.read_text() == first  # no new record on the next boot


def test_unwritable_quarantine_backs_up_before_repairing(tmp_path: Path) -> None:
    _write(tmp_path, {"schema_version": CURRENT_SCHEMA_VERSION, "port": "nope"})
    (tmp_path / QUARANTINE_FILE_NAME).mkdir()  # appending to it fails
    store = ConfigStore.load(str(tmp_path))
    assert store.quarantined == 0 and store.error is None
    (backup,) = _backups(tmp_path, "QUARANTINE")
    assert json.loads((tmp_path / backup).read_text())["port"] == "nope"
    assert json.loads((tmp_path / "config.json").read_text())["port"] == 8888


# What is left of an emoji when text is cut in the middle of it. JSON can hold
# it, as "\\ud83d", but UTF-8 can't.
HALF_AN_EMOJI = "\ud83d"


def test_a_quarantined_value_may_hold_half_an_emoji(tmp_path: Path) -> None:
    device = {"id": "no-type", "config": {"name": f"灯 {HALF_AN_EMOJI}"}}
    _write(tmp_path, {"schema_version": CURRENT_SCHEMA_VERSION, "devices": [device]})
    store = ConfigStore.load(str(tmp_path))
    assert store.error is None and store.quarantined == 1
    (line,) = (tmp_path / QUARANTINE_FILE_NAME).read_text(encoding="utf-8").splitlines()
    assert json.loads(line)["value"] == device
    assert "灯" in line


def test_half_an_emoji_in_a_name_stops_no_save(tmp_path: Path) -> None:
    store = ConfigStore.load(str(tmp_path))
    name = f'灯 \\{HALF_AN_EMOJI}"'
    store.data.scenes["party"] = Scene(name=name)
    store.data.port = 9999
    assert store.save_now()
    assert "灯" in (tmp_path / "config.json").read_text(encoding="utf-8")
    reloaded = ConfigStore.load(str(tmp_path)).data
    assert (reloaded.scenes["party"].name, reloaded.port) == (name, 9999)


@pytest.mark.parametrize(
    "holder",
    [
        {"audio": {"later": {HALF_AN_EMOJI: 1}}},
        {
            "devices": [
                {
                    "id": "d",
                    "type": "dummy",
                    "config": {"name": "D", "later": [{f"灯{HALF_AN_EMOJI}😀": "x"}]},
                }
            ]
        },
        {
            "integrations": [
                {
                    "id": "q",
                    "type": "mqtt",
                    "config": {"name": "Q"},
                    "data": [{HALF_AN_EMOJI: HALF_AN_EMOJI}],
                }
            ]
        },
        {
            "scenes": {
                "party": {
                    "name": f"Party {HALF_AN_EMOJI}",
                    "virtuals": {"v": {"config": {"later": {HALF_AN_EMOJI: 1}}}},
                }
            }
        },
    ],
    ids=["audio", "device", "integration", "scene"],
)
def test_half_an_emoji_in_a_key_stops_no_save(
    tmp_path: Path, holder: dict[str, object]
) -> None:
    """An unknown setting is kept as it is, whatever a client put in it."""
    _write(tmp_path, {"schema_version": CURRENT_SCHEMA_VERSION, **holder})
    store = ConfigStore.load(str(tmp_path))
    before = store.data.model_dump()

    store.data.port = 9999
    assert store.save_now()

    reloaded = ConfigStore.load(str(tmp_path)).data
    assert reloaded.model_dump() == {**before, "port": 9999}
    assert store.quarantined == 0


@pytest.mark.parametrize(
    ("holder", "path"),
    [
        ({"lifx_broadcast_address": HALF_AN_EMOJI}, "lifx_broadcast_address"),
        (
            {
                "venues": {
                    "hall": {
                        "name": "Hall",
                        "color_pads": {"pads": [{"color": HALF_AN_EMOJI}]},
                    }
                }
            },
            "venues.hall.color_pads.pads.0.color",
        ),
        (
            {
                "venues": {
                    "hall": {
                        "name": "Hall",
                        "color_pads": {"pads": [{"gradient": HALF_AN_EMOJI}]},
                    }
                }
            },
            "venues.hall.color_pads.pads.0.gradient",
        ),
    ],
    ids=["address", "color", "gradient"],
)
def test_a_refused_value_with_half_an_emoji_is_quarantined(
    tmp_path: Path, holder: dict[str, object], path: str
) -> None:
    """The validator's message quotes it, and pydantic can't pass that on."""
    _write(tmp_path, {"schema_version": CURRENT_SCHEMA_VERSION, **holder})
    store = ConfigStore.load(str(tmp_path))
    assert store.error is None
    [line] = (tmp_path / QUARANTINE_FILE_NAME).read_text(encoding="utf-8").splitlines()
    record = json.loads(line)
    assert (record["path"], record["value"]) == (path, HALF_AN_EMOJI)


def test_unwritable_quarantine_and_backup_never_overwrites(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path, {"schema_version": CURRENT_SCHEMA_VERSION, "port": "nope"})
    original = path.read_text()
    (tmp_path / QUARANTINE_FILE_NAME).mkdir()

    def no_backup(config_dir: str, reason: str, move: bool = False) -> None:
        return None

    monkeypatch.setattr("ledfx.configuration.store.backup_config_file", no_backup)
    store = ConfigStore.load(str(tmp_path))
    assert store.error is not None and store.data.port == 8888
    assert path.read_text() == original


def test_quarantine_backs_up_original_before_rewriting(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        {
            "schema_version": CURRENT_SCHEMA_VERSION,
            "devices": [
                {"id": "good", "type": "dummy", "config": {}},
                {"id": "no-type", "config": {}},
            ],
        },
    )
    before = path.read_bytes()
    store = ConfigStore.load(str(tmp_path))
    assert store.error is None and store.quarantined
    [backup] = _backups(tmp_path, "QUARANTINE")
    assert (tmp_path / backup).read_bytes() == before
    on_disk = json.loads(path.read_text())
    assert [d["id"] for d in on_disk["devices"]] == ["good"]


def test_quarantine_during_migration_takes_no_second_backup(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "configuration_version": "2.3.6",
            "devices": [{"id": "no-type", "config": {}}],
        },
    )
    store = ConfigStore.load(str(tmp_path))
    assert store.error is None and store.quarantined
    assert _backups(tmp_path, "VERSION")
    assert not _backups(tmp_path, "QUARANTINE")


def test_backup_names_never_collide(tmp_path: Path) -> None:
    names: set[str | None] = set()
    for port in (1, 2, 3):
        _write(tmp_path, {"port": port})
        names.add(backup_config_file(str(tmp_path), "IMPORT"))
    assert len(names) == 3


def test_a_backup_never_replaces_one_made_at_the_same_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An import and a reset make their backups in worker threads."""
    _write(tmp_path, {"port": 1})
    first = backup_config_file(str(tmp_path), "IMPORT")
    _write(tmp_path, {"port": 2})

    def before_the_first_was_made(path: str) -> bool:
        return path.endswith("config.json")

    with monkeypatch.context() as looked_too_early:
        looked_too_early.setattr(os.path, "exists", before_the_first_was_made)
        second = backup_config_file(str(tmp_path), "IMPORT")

    assert first is not None and second is not None
    ports = [json.loads(Path(backup).read_text())["port"] for backup in (first, second)]
    assert ports == [1, 2]


def test_a_config_that_cannot_be_loaded_is_backed_up_once(tmp_path: Path) -> None:
    """Each start finds the same file, until the user repairs it."""
    _write(tmp_path, "{not json")
    for _start in range(3):
        assert ConfigStore.load(str(tmp_path)).error is not None
    assert len(_backups(tmp_path, "DECODE")) == 1

    _write(tmp_path, "{still not json")
    ConfigStore.load(str(tmp_path))
    assert len(_backups(tmp_path, "DECODE")) == 2


def test_a_backup_is_skipped_only_when_the_newest_has_the_same_content(
    tmp_path: Path,
) -> None:
    _write(tmp_path, {"port": 1})
    first = backup_config_file(str(tmp_path), "IMPORT")
    assert first is not None
    assert backup_config_file(str(tmp_path), "IMPORT") == first

    # Another reason gets its own file, under the name the docs give.
    assert backup_config_file(str(tmp_path), "DELETE") != first
    assert len(_backups(tmp_path, "DELETE")) == 1

    _write(tmp_path, {"port": 2})
    backup_config_file(str(tmp_path), "IMPORT")
    _write(tmp_path, {"port": 1})
    backup_config_file(str(tmp_path), "IMPORT")
    assert len(_backups(tmp_path, "IMPORT")) == 3


def test_a_change_the_file_times_do_not_show_is_backed_up(tmp_path: Path) -> None:
    """Windows can give two quick writes the same time; the sizes match too."""
    config = tmp_path / "config.json"
    for port in (1, 2):
        _write(tmp_path, {"port": port})
        os.utime(config, (1_000_000_000, 1_000_000_000))
        # The second call compares config.json with the backup just made.
        for _ in range(2):
            backup = backup_config_file(str(tmp_path), "IMPORT")
            assert backup is not None
            os.utime(backup, (1_000_000_000, 1_000_000_000))
            assert Path(backup).read_bytes() == config.read_bytes()
    assert len(_backups(tmp_path, "IMPORT")) == 2


def test_a_damaged_newest_backup_is_not_counted(tmp_path: Path) -> None:
    _write(tmp_path, {"port": 1})
    (tmp_path / "config_backup_IMPORT_20990101-000000.json").mkdir()
    backup = backup_config_file(str(tmp_path), "IMPORT")
    assert backup is not None
    assert json.loads(Path(backup).read_text()) == {"port": 1}


def test_backup_move_removes_original(tmp_path: Path) -> None:
    _write(tmp_path, {"port": 1})
    backup_config_file(str(tmp_path), "DELETE", move=True)
    assert not (tmp_path / "config.json").exists()


def test_save_and_backup_make_their_renames_durable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path, {"schema_version": CURRENT_SCHEMA_VERSION, "port": 1})
    store = ConfigStore.load(str(tmp_path))
    synced_dirs: list[str] = []
    synced_files: list[int] = []
    monkeypatch.setattr("ledfx.configuration.store.fsync_directory", synced_dirs.append)
    real_fsync = os.fsync

    def fsync(fd: int) -> None:
        synced_files.append(os.fstat(fd).st_ino)
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", fsync)

    assert store.save_now()
    assert synced_dirs == [str(tmp_path)]

    backup = backup_config_file(str(tmp_path), "IMPORT")
    assert backup is not None
    assert os.stat(backup).st_ino in synced_files
    assert synced_dirs == [str(tmp_path)] * 2


def test_things_keep_their_order(tmp_path: Path) -> None:
    """The order that lists show: ids say nothing, so sorted by id is no order."""
    path = _write(tmp_path, {"schema_version": CURRENT_SCHEMA_VERSION})
    store = ConfigStore.load(str(tmp_path))
    for scene_id, name in (("scn_z", "Bright"), ("scn_a", "Calm"), ("scn_m", "Dark")):
        store.data.scenes[SceneId(scene_id)] = Scene(name=name)
    assert store.save_now()
    assert list(json.loads(path.read_text())["scenes"]) == ["scn_z", "scn_a", "scn_m"]
    again = ConfigStore.load(str(tmp_path))
    assert [scene.name for scene in again.data.scenes.values()] == [
        "Bright",
        "Calm",
        "Dark",
    ]


def test_failed_write_leaves_previous_file_intact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path, {"schema_version": CURRENT_SCHEMA_VERSION, "port": 1})
    store = ConfigStore.load(str(tmp_path))
    store.data.port = 2

    def fail(src: str, dst: str) -> None:
        raise PermissionError("locked by antivirus")

    monkeypatch.setattr(os, "replace", fail)
    assert store.save_now() is False
    assert json.loads((tmp_path / "config.json").read_text())["port"] == 1
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


@pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="needs POSIX permissions and a non-root user",
)
def test_unreadable_file_enters_safe_mode_without_crashing(tmp_path: Path) -> None:
    path = _write(tmp_path, {"port": 1})
    path.chmod(0)
    try:
        store = ConfigStore.load(str(tmp_path))
    finally:
        path.chmod(0o644)
    assert store.error is not None and store.data.port == 8888


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_save_keeps_existing_file_mode(tmp_path: Path) -> None:
    path = _write(tmp_path, {"schema_version": CURRENT_SCHEMA_VERSION, "port": 1})
    path.chmod(0o644)
    store = ConfigStore.load(str(tmp_path))
    store.data.port = 2
    assert store.save_now() is True
    assert path.stat().st_mode & 0o777 == 0o644


@pytest.mark.parametrize(
    ("raw", "key"),
    [
        (
            {"configuration_version": "2.3.6", "port": 1234},
            "settings_file_not_backed_up",
        ),
        (
            {"schema_version": CURRENT_SCHEMA_VERSION + 5, "port": 1234},
            "settings_file_not_backed_up",
        ),
        (
            {
                "schema_version": CURRENT_SCHEMA_VERSION,
                "port": 1234,
                "devices": [{"id": "no-type", "config": {}}],
            },
            "settings_file_not_backed_up_for_repair",
        ),
    ],
)
def test_failed_safety_backup_blocks_saves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw: dict[str, object], key: str
) -> None:
    path = _write(tmp_path, raw)
    before = path.read_bytes()

    def no_backup(config_dir: str, reason: str, move: bool = False) -> None:
        return None

    monkeypatch.setattr("ledfx.configuration.store.backup_config_file", no_backup)
    store = ConfigStore.load(str(tmp_path))
    assert key_of(store.told) == key
    assert store.data.port == 1234
    assert path.read_bytes() == before
    assert store.save_now() is False
    assert path.read_bytes() == before


def test_unserialisable_value_fails_save_without_raising(tmp_path: Path) -> None:
    store = ConfigStore.load(str(tmp_path))
    # Plugin config dicts are untyped, so a non-JSON value can reach them.
    store.data.devices = [DeviceEntry(id="d", type="x", config={"bad": object()})]
    assert store.save_now() is False


def test_entry_lookups(tmp_path: Path) -> None:
    (tmp_path / "config.json").write_text(
        json.dumps(
            {
                "schema_version": CURRENT_SCHEMA_VERSION,
                "devices": [{"id": "d", "type": "dummy", "config": {}}],
                "virtuals": [{"id": "v", "config": {"name": "V"}, "segments": []}],
            }
        )
    )
    store = ConfigStore.load(str(tmp_path))
    device, virtual = store.device_entry("d"), store.virtual_entry("v")
    assert device is not None and device.type == "dummy"
    assert virtual is not None and virtual.config.name == "V"
    assert store.virtual_entry("nope") is None
    assert store.device_entry("nope") is None


def test_quarantined_core_value_is_saved_as_its_default(tmp_path: Path) -> None:
    # The field falls back to its default on disk too, so the next boot
    # finds nothing to quarantine and the append-only jsonl does not grow.
    (tmp_path / "config.json").write_text(
        json.dumps({"schema_version": 2, "visualisation_fps": 999, "port": 9})
    )
    store = ConfigStore.load(str(tmp_path))
    assert store.data.visualisation_fps == 30 and store.data.port == 9
    on_disk = json.loads((tmp_path / "config.json").read_text())
    assert on_disk["visualisation_fps"] == 30 and on_disk["port"] == 9
    quarantine_file = tmp_path / QUARANTINE_FILE_NAME
    first = quarantine_file.read_text()
    record = json.loads(first.splitlines()[0])
    assert record["path"] == "visualisation_fps" and record["value"] == 999
    ConfigStore.load(str(tmp_path))
    assert quarantine_file.read_text() == first  # no new record on the second load


def test_runtime_keys_from_old_files_are_dropped_silently(tmp_path: Path) -> None:
    (tmp_path / "config.json").write_text(
        json.dumps({"configuration_version": "2.3.6", "hosts": ["10.0.0.2"], "port": 9})
    )
    store = ConfigStore.load(str(tmp_path))
    assert store.data.port == 9
    assert not (tmp_path / QUARANTINE_FILE_NAME).exists()
    assert "hosts" not in json.loads(store.serialise())


def test_runtime_keys_after_downgrade_round_trip_are_dropped_silently(
    tmp_path: Path,
) -> None:
    # An old build wrote hosts back but kept schema_version 2 (ALLOW_EXTRA)
    (tmp_path / "config.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "configuration_version": "2.3.6",
                "hosts": ["10.0.0.2"],
                "port": 9,
            }
        )
    )
    store = ConfigStore.load(str(tmp_path))
    assert store.data.port == 9
    assert not (tmp_path / QUARANTINE_FILE_NAME).exists()


def test_a_config_that_2_1_9_wrote_is_migrated_whatever_its_version(
    tmp_path: Path,
) -> None:
    """2.1.9 started on a config of this release. It keeps the schema_version
    and writes its own formats: a Spotify trigger in the scene, and the E1.31
    address "multicast"."""
    _write(
        tmp_path,
        {
            "schema_version": CURRENT_SCHEMA_VERSION,
            "configuration_version": "2.3.6",
            "hosts": ["192.0.2.2"],
            "devices": [
                {
                    "id": "strip",
                    "type": "e131",
                    "config": {"name": "Strip", "ip_address": "multicast"},
                }
            ],
            "scenes": {"s1": {"name": "S1", "virtuals": {}, "a-5": ["a", "A", 5]}},
            "integrations": [
                {
                    "id": "spotify",
                    "type": "spotify",
                    "data": {"s1": {"b-7": ["b", "B", 7]}},
                }
            ],
        },
    )
    store = ConfigStore.load(str(tmp_path))
    assert store.error is None
    assert not (tmp_path / QUARANTINE_FILE_NAME).exists()
    assert len(_backups(tmp_path, "VERSION")) == 1
    assert store.data.devices[0].config == {
        "name": "Strip",
        "transmission": "multicast",
    }
    scene_id = computed_id(IdKind.SCENE, "s1", set())
    assert store.data.integrations[0].data == {scene_id: {}}
    assert [
        (moment.scene_id, moment.song_id, moment.title, moment.position_ms)
        for moment in store.data.song_moments
    ] == [(scene_id, "b", "B", 7), (scene_id, "a", "A", 5)]
    # The file is this release's again, so the next start migrates nothing.
    ConfigStore.load(str(tmp_path))
    assert len(_backups(tmp_path, "VERSION")) == 1


def test_a_key_of_the_config_forges_no_line_of_the_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """An imported file can come from anyone."""
    (tmp_path / "config.json").write_text(
        json.dumps(
            {
                "schema_version": CURRENT_SCHEMA_VERSION,
                "playlists": {"a\n[ERROR] forged": 5, "né": 5},
            }
        )
    )

    ConfigStore.load(str(tmp_path))

    assert "playlists.a\\n[ERROR] forged" in caplog.text
    assert "playlists.né" in caplog.text
    assert "\n[ERROR]" not in caplog.text


def test_legacy_spotify_triggers_load_without_quarantine(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "configuration_version": "2.3.6",
            "scenes": {"s1": {"name": "S1", "virtuals": {}, "a-5": ["a", "A", 5]}},
            "integrations": [
                {"id": "spotify", "type": "spotify", "data": {"s1": {"name": "S1"}}}
            ],
        },
    )
    store = ConfigStore.load(str(tmp_path))
    assert store.error is None
    assert not (tmp_path / QUARANTINE_FILE_NAME).exists()
    scene_id = computed_id(IdKind.SCENE, "s1", set())
    assert store.data.integrations[0].data == {scene_id: {}}
    [moment] = store.data.song_moments
    assert (moment.scene_id, moment.song_id, moment.position_ms) == (scene_id, "a", 5)
    assert store.data.scenes[scene_id].name == "S1"


def test_old_config_with_a_retired_pitch_method_loads(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "configuration_version": "2.3.6",
            "audio": {"pitch_method": "schmitt", "pitch_tolerance": 0.8},
        },
    )
    store = ConfigStore.load(str(tmp_path))
    assert store.error is None
    assert not (tmp_path / QUARANTINE_FILE_NAME).exists()
    assert store.data.audio.pitch_method == "yinfft"
    assert store.data.audio.pitch_tolerance == 0.8
    assert json.loads(store.serialise())["audio"]["pitch_method"] == "yinfft"


@pytest.mark.parametrize("on", [True, False])
def test_a_config_keeps_scan_on_startup_for_an_older_ledfx(
    tmp_path: Path, on: bool
) -> None:
    _write(tmp_path, {"configuration_version": "2.3.6", "scan_on_startup": on})
    store = ConfigStore.load(str(tmp_path))
    assert store.error is None
    assert not (tmp_path / QUARANTINE_FILE_NAME).exists()
    assert json.loads(store.serialise())["scan_on_startup"] is on


def test_a_saved_pitch_method_is_kept(tmp_path: Path) -> None:
    """yinfft was the default before pyinfft; a config that saved it keeps it."""
    _write(
        tmp_path,
        {"configuration_version": "2.3.6", "audio": {"pitch_method": "yinfft"}},
    )
    store = ConfigStore.load(str(tmp_path))
    assert store.data.audio.pitch_method == "yinfft"
    assert json.loads(store.serialise())["audio"]["pitch_method"] == "yinfft"


def test_a_config_without_a_pitch_method_gets_pyinfft(tmp_path: Path) -> None:
    _write(tmp_path, {"configuration_version": "2.3.6", "audio": {}})
    store = ConfigStore.load(str(tmp_path))
    assert store.data.audio.pitch_method == "pyinfft"
    assert json.loads(store.serialise())["audio"]["pitch_method"] == "pyinfft"


def test_non_trigger_scene_list_is_quarantined_not_moved(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "configuration_version": "2.3.6",
            "virtuals": [{"id": "v", "config": {"name": "V"}}],
            "scenes": {"s1": {"name": "S1", "virtuals": {"v": {}}, "x": [1]}},
            "integrations": [{"id": "spotify", "type": "spotify"}],
        },
    )
    store = ConfigStore.load(str(tmp_path))
    assert store.data.integrations[0].data == {}
    scene_id = computed_id(IdKind.SCENE, "s1", set())
    assert "x" not in store.data.scenes[scene_id].model_dump()
    records = (tmp_path / QUARANTINE_FILE_NAME).read_text().splitlines()
    assert [(r["path"], r["value"]) for r in map(json.loads, records)] == [
        (f"scenes.{scene_id}.x", [1])
    ]


def test_repeated_save_failures_log_one_error_until_a_save_succeeds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    store = ConfigStore.load(str(tmp_path))
    caplog.set_level(logging.DEBUG, logger="ledfx.configuration.store")
    real_mkstemp = tempfile.mkstemp

    def read_only_dir(**kwargs: str) -> tuple[int, str]:
        raise PermissionError("read-only config dir")

    def levels() -> list[int]:
        return [r.levelno for r in caplog.records]

    monkeypatch.setattr(tempfile, "mkstemp", read_only_dir)
    for _ in range(3):
        assert store.save_now() is False
    assert levels() == [logging.ERROR, logging.DEBUG, logging.DEBUG]

    monkeypatch.setattr(tempfile, "mkstemp", real_mkstemp)
    assert store.save_now() is True
    monkeypatch.setattr(tempfile, "mkstemp", read_only_dir)
    assert store.save_now() is False
    assert levels()[-1] == logging.ERROR


# ---- transaction ---------------------------------------------------------


def _store_with_virtuals(tmp_path: Path) -> ConfigStore:
    """A store holding virtuals "a" (with a stored effect) and "b", and the
    device "lamp"."""
    _write(
        tmp_path,
        {
            "schema_version": CURRENT_SCHEMA_VERSION,
            "devices": [{"id": "lamp", "type": "lifx", "config": {"name": "Lamp"}}],
            "virtuals": [
                {
                    "id": "a",
                    "config": {"name": "A"},
                    "segments": [],
                    "effect": {"type": "rainbow", "config": {"speed": 1}},
                    "effects": {"rainbow": {"type": "rainbow", "config": {"speed": 1}}},
                    "last_effect": "rainbow",
                },
                {"id": "b", "config": {"name": "B"}, "segments": []},
            ],
        },
    )
    return ConfigStore.load(str(tmp_path))


def _virtual(store: ConfigStore, virtual_id: str) -> VirtualEntry:
    entry = store.virtual_entry(virtual_id)
    assert entry is not None
    return entry


def _record_writes(store: ConfigStore, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the text of every write of config.json from now on."""
    written: list[str] = []
    real_write = store._write

    def recording_write(seq: int, text: str) -> None:
        written.append(text)
        real_write(seq, text)

    monkeypatch.setattr(store, "_write", recording_write)
    return written


class _Refused(Exception):
    pass


def test_a_failed_transaction_puts_the_entry_back_in_place(tmp_path: Path) -> None:
    store = _store_with_virtuals(tmp_path)
    entry_a = _virtual(store, "a")
    before = entry_a.model_dump()
    fields_set_before = set(entry_a.model_fields_set)
    assert "active" not in fields_set_before
    with pytest.raises(_Refused), store.transaction(virtuals=["a"]):
        entry_a.last_effect = "single_color"
        entry_a.effects["single_color"] = EffectEntry(type="single_color")
        entry_a.effects["rainbow"].config["speed"] = 9
        entry_a.effect = None
        entry_a.active = False
        entry_a.config = VirtualConfig(name="Renamed")
        raise _Refused
    assert _virtual(store, "a") is entry_a  # the same object, still listed
    assert entry_a.model_dump() == before
    assert entry_a.model_fields_set == fields_set_before


def test_a_failed_transaction_keeps_the_fields_it_left_alone(tmp_path: Path) -> None:
    store = _store_with_virtuals(tmp_path)
    entry_a = _virtual(store, "a")
    config = entry_a.config  # a Virtual shares this object with its entry
    with pytest.raises(_Refused), store.transaction(virtuals=["a"]):
        entry_a.last_effect = None
        raise _Refused
    assert entry_a.last_effect == "rainbow"
    assert entry_a.config is config


def test_changes_from_other_writers_survive_a_failed_transaction(
    tmp_path: Path,
) -> None:
    # A device saves values it discovered from its own thread while the
    # block runs, and another virtual changes: neither is rolled back.
    store = _store_with_virtuals(tmp_path)
    entry_a = _virtual(store, "a")
    entry_b = _virtual(store, "b")
    lamp = store.device_entry("lamp")
    assert lamp is not None

    def other_writer() -> None:
        entry_b.last_effect = "rainbow"
        lamp.config = {"name": "Lamp", "pixel_count": 82}

    with pytest.raises(_Refused), store.transaction(virtuals=["a"]):
        entry_a.last_effect = "single_color"
        thread = threading.Thread(target=other_writer)
        thread.start()
        thread.join()
        raise _Refused
    assert _virtual(store, "a").last_effect == "rainbow"
    assert _virtual(store, "b").last_effect == "rainbow"
    lamp_after = store.device_entry("lamp")
    assert lamp_after is not None
    assert lamp_after.config == {"name": "Lamp", "pixel_count": 82}


def test_a_failed_transaction_undoes_only_the_named_entries(tmp_path: Path) -> None:
    store = _store_with_virtuals(tmp_path)
    with pytest.raises(_Refused), store.transaction(virtuals=["a", "missing"]):
        _virtual(store, "a").last_effect = None
        _virtual(store, "b").last_effect = "rainbow"
        store.data.virtuals.append(VirtualEntry(id="c", config=VirtualConfig(name="C")))
        store.data.port = 1
        raise _Refused
    assert _virtual(store, "a").last_effect == "rainbow"
    assert _virtual(store, "b").last_effect == "rainbow"
    assert [entry.id for entry in store.data.virtuals] == ["a", "b", "c"]
    assert store.data.port == 1


def test_any_base_exception_undoes_a_transaction(tmp_path: Path) -> None:
    store = _store_with_virtuals(tmp_path)
    with pytest.raises(KeyboardInterrupt), store.transaction(virtuals=["a"]):
        _virtual(store, "a").last_effect = None
        raise KeyboardInterrupt
    assert _virtual(store, "a").last_effect == "rainbow"


def test_a_failed_transaction_saves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store_with_virtuals(tmp_path)
    on_disk = (tmp_path / "config.json").read_text()
    written = _record_writes(store, monkeypatch)
    with pytest.raises(_Refused), store.transaction(virtuals=["a"]):
        _virtual(store, "a").last_effect = None
        store.request_save()  # no loop runs: this would write at once
        raise _Refused
    assert written == []
    assert (tmp_path / "config.json").read_text() == on_disk


async def test_a_failed_transaction_schedules_no_save_on_the_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store_with_virtuals(tmp_path)
    store.attach_loop(asyncio.get_running_loop())
    written = _record_writes(store, monkeypatch)
    with pytest.raises(_Refused), store.transaction(virtuals=["a"]):
        _virtual(store, "a").last_effect = None
        store.request_save()
        raise _Refused
    assert store._save_handle is None
    assert written == []


def test_a_transaction_saves_once_at_its_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store_with_virtuals(tmp_path)
    written = _record_writes(store, monkeypatch)
    with store.transaction(virtuals=["a"]):
        _virtual(store, "a").last_effect = None
        store.request_save()  # deferred: nothing is written half done
        assert written == []
        _virtual(store, "a").active = False
        store.request_save()
    assert len(written) == 1
    on_disk = json.loads((tmp_path / "config.json").read_text())
    stored_a = on_disk["virtuals"][0]
    assert stored_a["active"] is False and "last_effect" not in stored_a


def test_a_transaction_saves_even_without_a_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store_with_virtuals(tmp_path)
    written = _record_writes(store, monkeypatch)
    with store.transaction(virtuals=["a"]):
        _virtual(store, "a").active = False
    assert len(written) == 1


async def test_a_transaction_on_the_loop_schedules_one_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store_with_virtuals(tmp_path)
    store.attach_loop(asyncio.get_running_loop())
    written = _record_writes(store, monkeypatch)
    with store.transaction(virtuals=["a"]):
        _virtual(store, "a").active = False
        store.request_save()
        assert store._save_handle is None
    assert store._save_handle is not None
    assert await store.flush() is True
    assert len(written) == 1


def test_a_nested_transaction_joins_the_outer_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store_with_virtuals(tmp_path)
    written = _record_writes(store, monkeypatch)
    with pytest.raises(_Refused), store.transaction(virtuals=["a"]):
        _virtual(store, "a").active = False
        with store.transaction(virtuals=["a"]):
            _virtual(store, "a").last_effect = None
        assert written == []  # the inner one does not save
        raise _Refused
    # The outer failure undoes the inner block's change too.
    assert _virtual(store, "a").active is None
    assert _virtual(store, "a").last_effect == "rainbow"
    assert written == []


def test_an_inner_transaction_adds_the_entries_it_names(tmp_path: Path) -> None:
    store = _store_with_virtuals(tmp_path)
    with pytest.raises(_Refused), store.transaction(virtuals=["a"]):
        _virtual(store, "a").active = False
        with store.transaction(virtuals=["b"]):
            _virtual(store, "b").last_effect = "rainbow"
        # Joined: b is not restored when the inner block ends normally.
        assert _virtual(store, "b").last_effect == "rainbow"
        raise _Refused
    assert _virtual(store, "a").active is None
    assert _virtual(store, "b").last_effect is None


def test_a_failed_inner_transaction_is_undone_with_the_outer_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store_with_virtuals(tmp_path)
    written = _record_writes(store, monkeypatch)
    with store.transaction(virtuals=["a"]):
        _virtual(store, "a").active = False
        with pytest.raises(_Refused), store.transaction(virtuals=["a"]):
            _virtual(store, "a").last_effect = None
            raise _Refused
        # Only the outermost transaction restores: the inner change stays.
        assert _virtual(store, "a").last_effect is None
    assert _virtual(store, "a").active is False
    assert _virtual(store, "a").last_effect is None
    assert len(written) == 1


def test_a_transaction_on_another_thread_cannot_join(tmp_path: Path) -> None:
    store = _store_with_virtuals(tmp_path)
    refused: list[BaseException] = []

    def open_on_another_thread() -> None:
        try:
            with store.transaction(virtuals=["b"]):
                pass
        except RuntimeError as err:
            refused.append(err)

    with store.transaction(virtuals=["a"]):
        thread = threading.Thread(target=open_on_another_thread)
        thread.start()
        thread.join()
    assert len(refused) == 1


def test_a_transaction_off_the_running_loop_raises(tmp_path: Path) -> None:
    # Loop only: while the store's loop runs, another thread is refused
    # before the block runs, so nothing is changed or left open.
    store = _store_with_virtuals(tmp_path)
    block_ran = False
    with loop_running_in_another_thread() as running:
        store.attach_loop(running.loop)
        with (
            pytest.raises(RuntimeError),
            store.transaction(virtuals=["a"]),
        ):
            block_ran = True
    assert block_ran is False
    assert store._open_transaction is None


def test_a_transaction_on_the_running_loop_is_allowed(tmp_path: Path) -> None:
    store = _store_with_virtuals(tmp_path)

    async def deactivate_a() -> None:
        with store.transaction(virtuals=["a"]):
            _virtual(store, "a").active = False

    with loop_running_in_another_thread() as running:
        store.attach_loop(running.loop)
        asyncio.run_coroutine_threadsafe(deactivate_a(), running.loop).result(5)
    assert _virtual(store, "a").active is False


def test_save_requests_from_another_thread_are_not_deferred(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No loop runs, so another thread's request writes at once, as before.
    store = _store_with_virtuals(tmp_path)
    written = _record_writes(store, monkeypatch)
    with store.transaction(virtuals=["a"]):
        thread = threading.Thread(target=store.request_save)
        thread.start()
        thread.join()
        assert len(written) == 1
    assert len(written) == 2


# ---- adding entries ------------------------------------------------------


def test_an_added_device_is_stored_and_saved(tmp_path: Path) -> None:
    store = _store_with_virtuals(tmp_path)
    store.add_device(DeviceEntry(id="strip", type="dummy", config={"name": "Strip"}))
    entry = store.device_entry("strip")
    assert entry is not None and entry.config["name"] == "Strip"
    # With no loop running, the save is written at once.
    reloaded = ConfigStore.load(str(tmp_path))
    assert reloaded.device_entry("strip") is not None


def test_an_added_virtual_is_stored_and_saved(tmp_path: Path) -> None:
    store = _store_with_virtuals(tmp_path)
    store.add_virtual(VirtualEntry(id="c", config=VirtualConfig(name="C")))
    assert _virtual(store, "c").config.name == "C"
    reloaded = ConfigStore.load(str(tmp_path))
    assert reloaded.virtual_entry("c") is not None


def test_entries_are_added_on_the_loop_only(tmp_path: Path) -> None:
    store = _store_with_virtuals(tmp_path)
    with loop_running_in_another_thread() as running:
        store.attach_loop(running.loop)
        with pytest.raises(RuntimeError):
            store.add_device(
                DeviceEntry(id="strip", type="dummy", config={"name": "Strip"})
            )
        with pytest.raises(RuntimeError):
            store.add_virtual(VirtualEntry(id="c", config=VirtualConfig(name="C")))
    assert store.device_entry("strip") is None
    assert store.virtual_entry("c") is None
