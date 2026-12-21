import logging
from json import JSONDecodeError
from typing import ClassVar

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.power import (
    MAX_STOP_DELAY_S,
    RESTART_EXIT_CODE,
    SHUTDOWN_EXIT_CODE,
    stop_later,
)

_LOGGER = logging.getLogger(__name__)


class InfoEndpoint(RestEndpoint):
    ENDPOINT_PATH = "/api/power"

    exit_codes: ClassVar[dict[str, int]] = {
        "shutdown": SHUTDOWN_EXIT_CODE,
        "restart": RESTART_EXIT_CODE,
    }

    async def post(self, request: web.Request) -> web.Response:
        """
        Handle POST requests to control LedFx shutdown/restart actions.

        Args:
            request (web.Request): The incoming request object optionally containing `action` and `timeout`.

        Returns:
            web.Response: The response object.
        """
        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()

        action = data.get("action")
        timeout = data.get("timeout")

        if action is None:
            action = "shutdown"
        if timeout is None:
            timeout = 0

        if action not in self.exit_codes:
            return await self.invalid_request(
                f"Action {action} not in {list(self.exit_codes.keys())}"
            )

        # bool is an int subclass, so rule it out first.
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, int)
            or not 0 <= timeout <= MAX_STOP_DELAY_S
        ):
            return await self.invalid_request(
                f"Timeout must be a whole number of seconds from 0 to {MAX_STOP_DELAY_S}"
            )

        stop_later(self._ledfx, self.exit_codes[action], timeout)
        return await self.request_success()
