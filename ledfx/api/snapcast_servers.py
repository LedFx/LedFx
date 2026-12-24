"""API endpoint for listing and adding Snapcast server configurations."""

import logging
from json import JSONDecodeError

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.errors import Conflict, Invalid
from ledfx.flac import FLAC_AVAILABLE
from ledfx.network_audio_servers import server_id_of

_LOGGER = logging.getLogger(__name__)


class SnapcastServersEndpoint(RestEndpoint):
    """REST endpoint for listing and adding Snapcast servers."""

    ENDPOINT_PATH = "/api/snapcast/servers"

    async def get(self, request: web.Request) -> web.Response:
        """Return all configured Snapcast servers."""
        servers = {
            server_id: server.model_dump(exclude={"server_name"})
            for server_id, server in self._ledfx.snapcast_servers.all().items()
        }
        return await self.bare_request_success({"servers": servers})

    async def post(self, request: web.Request) -> web.Response:
        """Add a new Snapcast server configuration."""
        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()

        if not isinstance(data.get("id"), str):
            return await self.invalid_request("Required key not provided: 'id'")

        # v1-compat: a blank id is "default".
        server_id = server_id_of(data["id"])
        try:
            self._ledfx.snapcast_servers.add_unnamed(server_id, data)
        except Invalid as err:
            _LOGGER.warning("POST /api/snapcast/servers: %s", err.detail)
            return await self.invalid_request(err.detail)
        except Conflict as err:
            return await self.invalid_request(f"{err}. Use PUT to update.")

        if not FLAC_AVAILABLE:
            return await self.request_success(
                type="warning",
                message=(
                    f"Snapcast server '{server_id}' added. LedFx can't decode "
                    "FLAC on this system, so the server's stream must use the "
                    "pcm codec."
                ),
            )
        return await self.request_success(
            type="success",
            message=f"Snapcast server '{server_id}' added.",
        )
