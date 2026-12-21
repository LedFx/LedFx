"""API endpoint for updating and deleting an individual Snapcast server configuration."""

import logging
from json import JSONDecodeError

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.errors import Invalid, NotFound

_LOGGER = logging.getLogger(__name__)


class SnapcastServerEndpoint(RestEndpoint):
    """REST endpoint for updating and deleting an individual Snapcast server."""

    ENDPOINT_PATH = "/api/snapcast/servers/{server_id}"

    async def put(self, server_id: str, request: web.Request) -> web.Response:
        """Update an existing Snapcast server configuration."""
        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()

        try:
            self._ledfx.snapcast_servers.update(server_id, data)
        except NotFound:
            return await self.invalid_request(f"Server '{server_id}' not found.")
        except Invalid as err:
            _LOGGER.warning("PUT /api/snapcast/servers/%s: %s", server_id, err.detail)
            return await self.invalid_request(err.detail)

        return await self.request_success(
            type="success",
            message=f"Snapcast server '{server_id}' updated.",
        )

    async def delete(self, server_id: str, request: web.Request) -> web.Response:
        """Remove a Snapcast server configuration."""
        try:
            self._ledfx.snapcast_servers.remove(server_id)
        except NotFound:
            return await self.invalid_request(f"Server '{server_id}' not found.")

        return await self.request_success(
            type="success",
            message=f"Snapcast server '{server_id}' removed.",
        )
