import logging

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.devices import serial_ports

_LOGGER = logging.getLogger(__name__)


class InfoEndpoint(RestEndpoint):
    ENDPOINT_PATH = "/api/comports"

    async def get(self) -> web.Response:
        """
        Get the list of available COM ports.

        Returns:
            web.Response: The response containing the list of available COM ports.
        """
        return await self.bare_request_success(serial_ports())
