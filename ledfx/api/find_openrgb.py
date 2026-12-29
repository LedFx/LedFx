import asyncio
import logging
from json import JSONDecodeError

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.devices.openrgb import OPENRGB_PORT
from ledfx.openrgb_discovery import devices_of_server

_LOGGER = logging.getLogger(__name__)


def _describe_devices(server: str, port: int) -> list[dict[str, str | int]]:
    """The entries for a server's devices in the answer. Blocking."""
    return [
        {
            "name": device.name,
            "type": device.type,
            "id": device.id,
            "leds": len(device.leds),
        }
        for device in devices_of_server(server, port)
    ]


class FindOpenRGBDevicesEndpoint(RestEndpoint):
    """
    REST end-point for detecting and reporting OpenRGB devices.
    """

    ENDPOINT_PATH = "/api/find_openrgb"

    async def get(self) -> web.Response:
        """
        Check for an OpenRGB server at localhost on the default port and report devices if found.

        Returns:
            web.Response: The HTTP response object containing either an error, or a dict of OpenRGB devices at localhost:6742.
        """
        return await self._find("127.0.0.1", OPENRGB_PORT)

    async def post(self, request: web.Request) -> web.Response:
        """
        Check for an OpenRGB server at and report devices if found.

        Args:
            request (web.Request): The incoming request object that contains the `server` (str) and `port` (str or int). Defaults to 127.0.0.1 and 6742 if not provided.

        Returns:
            web.Response: The HTTP response object containing either an error, or a dict of OpenRGB devices on the given server.
        """
        try:
            data = await request.json()
        except JSONDecodeError:
            _LOGGER.warning(
                "Unable to decode JSON from OpenRGB request, using default localhost:6742."
            )
            data = {}

        server = data.get("server", "127.0.0.1")
        port = data.get("port", OPENRGB_PORT)

        try:
            port = int(port)
        except (TypeError, ValueError, OverflowError):
            error_message = f"Unable to convert {port} to int."
            _LOGGER.warning("%s", error_message)
            return await self.invalid_request(error_message)

        return await self._find(server, port)

    async def _find(self, server: str, port: int) -> web.Response:
        try:
            devices = await asyncio.to_thread(_describe_devices, server, port)
        except Exception as e:  # noqa: BLE001
            error_message = (
                f"Unable to connect to OpenRGB server at {server}:{port}, {e}."
            )
            _LOGGER.warning("%s", error_message)
            return await self.request_success(
                "warning",
                error_message,
            )
        response = {"status": "success", "devices": devices}
        return await self.bare_request_success(response)
