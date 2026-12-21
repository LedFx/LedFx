from aiohttp import web

from ledfx.api import RestEndpoint


class MigrationReportAckEndpoint(RestEndpoint):
    ENDPOINT_PATH = "/api/migration_report/ack"

    async def post(self) -> web.Response:
        """
        Remember that the user has seen the migration report, so that no
        client shows its message again. The report itself stays: every browser
        needs it for the ids it stores.

        Returns:
            web.Response: A success, also when it was acknowledged already, or a failure when there is no report.
        """
        report_file = self._ledfx.migration_reports.newest()
        if report_file is None:
            return await self.invalid_request("There is no migration report")
        self._ledfx.migration_reports.acknowledge(report_file)
        return await self.request_success()
