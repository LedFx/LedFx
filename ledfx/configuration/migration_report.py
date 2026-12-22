"""The report of a migration, as a file beside config.json.

config.json names its report (LedFxConfig.migration_report), so the two can't
get out of step. The API shows it: a browser keeps its own list of virtuals
and MIDI mappings, and needs the new ids for them.
"""

import asyncio
import datetime
import json
import os
import re
from typing import TYPE_CHECKING, NamedTuple, TypedDict

from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.migrations.report import (
    ChangedIds,
    Kept,
    MigrationReport,
    Removed,
    Renamed,
    ThingKind,
)
from ledfx.configuration.models import LedFxConfig, MigrationReportFile
from ledfx.errors import ensure_writable
from ledfx.events import Resource, ResourceChangedEvent
from ledfx.fsutil import write_atomically

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_FILE_NAME = re.compile(r"config_migration_\d+_\d+_\d{8}-\d{6}(_\d+)?\.json")

# "from" is a keyword, so this one can't be a class.
StoredReport = TypedDict(
    "StoredReport",
    {
        "from": int,
        "to": int,
        "created": str,
        "backup": str | None,
        "ids": ChangedIds,
        "renamed": list[Renamed],
        "removed": list[Removed],
        "kept": list[Kept],
    },
)


def write_report(
    config_dir: str, report: MigrationReport, from_version: int, backup: str | None
) -> MigrationReportFile:
    """Store report, and return what config.json keeps about it. backup is the
    path of the config.json that was there before.

    Raises OSError, or ValueError for a name that a file can't hold. Nothing
    is written then."""
    now = datetime.datetime.now().astimezone()
    stored: StoredReport = {
        "from": from_version,
        "to": CURRENT_SCHEMA_VERSION,
        "created": now.isoformat(timespec="seconds"),
        "backup": None if backup is None else os.path.basename(backup),
        "ids": report.ids,
        "renamed": report.renamed,
        "removed": report.removed,
        "kept": report.kept,
    }
    name = (
        f"config_migration_{from_version}_{CURRENT_SCHEMA_VERSION}_{now:%Y%m%d-%H%M%S}"
    )
    path = os.path.join(config_dir, f"{name}.json")
    suffix = 1
    while os.path.exists(path):
        path = os.path.join(config_dir, f"{name}_{suffix}.json")
        suffix += 1
    write_atomically(path, json.dumps(stored, ensure_ascii=False, indent=4))
    return MigrationReportFile(
        file=os.path.basename(path),
        from_version=from_version,
        to_version=CURRENT_SCHEMA_VERSION,
        created=stored["created"],
    )


def read_report(config_dir: str, report_file: MigrationReportFile) -> StoredReport:
    """The report that config.json names. Raises OSError or ValueError when it
    can't be read; a name that isn't a report's is never opened."""
    if _FILE_NAME.fullmatch(report_file.file) is None:
        raise ValueError(f"{report_file.file!r} is not the name of a report")
    with open(os.path.join(config_dir, report_file.file), encoding="utf-8") as file:
        stored: StoredReport = json.load(file)
    if not isinstance(stored, dict) or not StoredReport.__required_keys__ <= set(
        stored
    ):
        raise ValueError(f"{report_file.file} holds no report")
    return stored


class CurrentThing(NamedTuple):
    id: str
    name: str | None


def _current_id(
    ids: ChangedIds, kind: ThingKind, reported_id: str, effect_type: str | None
) -> str:
    """The id of a thing after every step: a step before the one that gave new
    ids reported it by its old one."""
    changed: dict[str, str]
    match kind:
        case "device":
            changed = ids["devices"]
        case "virtual":
            changed = ids["virtuals"]
        case "scene":
            changed = ids["scenes"]
        case "playlist":
            changed = ids["playlists"]
        case "integration":
            changed = ids["integrations"]
        case "venue":
            changed = ids["venues"]
        case "user_preset":
            changed = ids["user_presets"].get(effect_type or "", {})
        case "gradient":
            # The palette step gives these their ids, and reports the new ones.
            changed = {}
    return changed.get(reported_id, reported_id)


def _names_of(
    config: LedFxConfig, kind: ThingKind, effect_type: str | None
) -> dict[str, object]:
    """The name of everything of this kind that there is now, by its id. For
    user presets, those of effect_type."""
    match kind:
        case "device":
            return {entry.id: entry.config.get("name") for entry in config.devices}
        case "virtual":
            return {entry.id: entry.config.name for entry in config.virtuals}
        case "integration":
            return {entry.id: entry.config.get("name") for entry in config.integrations}
        case "scene":
            return {key: scene.name for key, scene in config.scenes.items()}
        case "playlist":
            return {key: playlist.name for key, playlist in config.playlists.items()}
        case "venue":
            return {key: venue.name for key, venue in config.venues.items()}
        case "gradient":
            return {key: saved.name for key, saved in config.user_gradients.items()}
        case "user_preset":
            presets = config.user_presets.get(effect_type or "", {})
            return {key: preset.name for key, preset in presets.items()}


class MigrationReports:
    """The report that config.json names, for the API."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx

    def newest(self) -> MigrationReportFile | None:
        """What config.json keeps about the report of the last migration that
        changed something a user or a client can see."""
        return self._ledfx.config.migration_report

    async def read(self, report_file: MigrationReportFile) -> StoredReport:
        """The report itself. Raises OSError or ValueError when it can't be
        read."""
        return await asyncio.to_thread(read_report, self._ledfx.config_dir, report_file)

    def current(
        self,
        ids: ChangedIds,
        kind: ThingKind,
        reported_id: str,
        effect_type: str | None,
    ) -> CurrentThing | None:
        """What a report with these ids calls reported_id, as it is now. None
        when it is gone."""
        names = _names_of(self._ledfx.config, kind, effect_type)
        thing_id = _current_id(ids, kind, reported_id, effect_type)
        if thing_id not in names:
            return None
        name = names[thing_id]
        return CurrentThing(thing_id, name if isinstance(name, str) else None)

    def acknowledge(self, report_file: MigrationReportFile) -> None:
        """Remember that the user has seen it, and save."""
        if not report_file.acknowledged:
            ensure_writable(self._ledfx)
            report_file.acknowledged = True
            self._ledfx.config_store.request_save()
            self._ledfx.events.fire_event(
                ResourceChangedEvent(Resource.MIGRATION_REPORT, None)
            )
