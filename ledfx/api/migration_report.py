import logging

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.configuration.migrations.report import Removed

_LOGGER = logging.getLogger(__name__)


def _as_v1(entry: Removed) -> dict[str, object]:
    """What v1 shows of an entry: the rest came with v2."""
    return {key: entry[key] for key in ("path", "reason", "value") if key in entry}


class MigrationReportEndpoint(RestEndpoint):
    ENDPOINT_PATH = "/api/migration_report"

    async def get(self) -> web.Response:
        """
        Get what the last upgrade of the config changed: the new id of each
        thing by its old one, the names it changed, and the references that it
        removed or kept although they name nothing.

        A client that stores ids, such as a browser with its own order of the
        virtuals, gives them the new ones once. "created" tells the reports
        apart.

        Returns:
            web.Response: The response containing the report, or a failure when there is none.
        """
        report_file = self._ledfx.migration_reports.newest()
        if report_file is None:
            return await self.invalid_request("There is no migration report")
        try:
            report = await self._ledfx.migration_reports.read(report_file)
        except (OSError, ValueError) as err:
            _LOGGER.warning("Could not read the migration report: %s", err)
            return await self.invalid_request(
                f"The migration report {report_file.file} can't be read"
            )
        return await self.bare_request_success(
            {
                "status": "success",
                "migration_report": {
                    **report,
                    "removed": [_as_v1(entry) for entry in report["removed"]],
                    "kept": [_as_v1(entry) for entry in report["kept"]],
                    "acknowledged": report_file.acknowledged,
                },
            }
        )
