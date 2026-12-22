import asyncio

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.updates import check_for_update


class CheckLedFxUpdatesEndPoint(RestEndpoint):
    ENDPOINT_PATH = "/api/check_for_updates"

    async def get(self) -> web.Response:
        """
        Handle GET request for update check.

        Returns:
            web.Response: The response containing update information.
        """
        status, latest = await asyncio.to_thread(
            check_for_update,
            offline=self._ledfx.offline_mode,
            turned_on=self._ledfx.settings.stored.check_for_updates,
        )
        if status == "offline":
            return await self.request_success(
                type="info",
                message="LedFx runs with --offline: it doesn't check for updates",
            )
        if status == "turned_off":
            return await self.request_success(
                type="info",
                message="LedFx doesn't check for updates: it is turned off in the settings",
            )
        if status == "not_a_release":
            return await self.request_success(
                type="info",
                message="This instance of LedFx is not an official release - happy developing!",
            )
        if latest is None:
            return await self.request_success(
                type="info", message="Unable to check for updates"
            )
        if status == "up_to_date":
            return await self.request_success(
                type="success", message="LedFx is up to date"
            )
        return await self.request_success(
            type="warning",
            message="New LedFx version is available",
            data={
                "latest_version": latest.version,
                "release_age": latest.age_days,
                "release_url": latest.url,
            },
        )
