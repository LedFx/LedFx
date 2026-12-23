"""v2: what the last update of LedFx changed in the config."""

import logging

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.migration_report import (
    MigrationReport,
    MigrationReportUpdate,
)
from ledfx.configuration.models import MigrationReportFile
from ledfx.core import LedFxCore
from ledfx.errors import Conflict, Unavailable, ensure_writable
from ledfx.messages import Message

_LOGGER = logging.getLogger(__name__)

router = Router(tag="system")


async def _read(ledfx: LedFxCore, report_file: MigrationReportFile) -> MigrationReport:
    try:
        stored = await ledfx.migration_reports.read(report_file)
        return MigrationReport.of(
            stored, ledfx.migration_reports, acknowledged=report_file.acknowledged
        )
    except (OSError, ValueError) as err:
        _LOGGER.warning("Could not read the migration report: %s", err)
        raise Unavailable(
            "The migration report",
            told=Message(
                "migration_report_not_readable",
                "LedFx can't read the migration report. The log has the details.",
            ),
        ) from err


@router.get("/system/migration-report", errors=(Unavailable,))
async def get_migration_report(ledfx: LedFxDep) -> MigrationReport | None:
    """Get what the last update of LedFx changed in the config, or null.

    It has the new id of each thing by its old one, the names that changed,
    and the references that were removed, or kept although they name nothing,
    each with the thing that has it by its id and name of today.
    A client that stores ids, such as a browser with its own order of the
    virtuals, changes them to the new ones once per report.
    """
    report_file = ledfx.migration_reports.newest()
    if report_file is None:
        return None
    return await _read(ledfx, report_file)


@router.patch("/system/migration-report", errors=(Unavailable,))
async def update_migration_report(
    body: MigrationReportUpdate, ledfx: LedFxDep
) -> MigrationReport:
    """Remember that the user has seen the report.

    Clients then show no message about it. The report itself stays, because
    every browser needs it for the ids it stores. Without a report this is a
    409.
    """
    ensure_writable(ledfx)
    report_file = ledfx.migration_reports.newest()
    if report_file is None:
        raise Conflict(
            Message(
                "migration_report_missing",
                "There is no migration report",
            )
        )
    report = await _read(ledfx, report_file)
    ledfx.migration_reports.acknowledge(report_file)
    return report.model_copy(update={"acknowledged": body.acknowledged})
