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
from typing import TYPE_CHECKING, TypedDict

from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.migrations.report import (
    ChangedIds,
    Kept,
    MigrationReport,
    Removed,
    Renamed,
)
from ledfx.configuration.models import MigrationReportFile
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

    def acknowledge(self, report_file: MigrationReportFile) -> None:
        """Remember that the user has seen it, and save."""
        if not report_file.acknowledged:
            ensure_writable(self._ledfx)
            report_file.acknowledged = True
            self._ledfx.config_store.request_save()
            self._ledfx.events.fire_event(
                ResourceChangedEvent(Resource.MIGRATION_REPORT, None)
            )
