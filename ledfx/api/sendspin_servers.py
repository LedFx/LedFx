"""API endpoint for listing and adding Sendspin server configurations."""

import logging
from json import JSONDecodeError

from aiohttp import web
from pydantic import ValidationError

from ledfx.api import RestEndpoint
from ledfx.errors import Conflict, Invalid
from ledfx.network_audio_servers import server_id_of
from ledfx.sendspin.config import DEFAULT_CLIENT_NAME

_LOGGER = logging.getLogger(__name__)


def _sendspin_available():
    from ledfx.sendspin import SENDSPIN_AVAILABLE

    return SENDSPIN_AVAILABLE


class SendspinServersEndpoint(RestEndpoint):
    """REST endpoint for listing and adding Sendspin servers."""

    ENDPOINT_PATH = "/api/sendspin/servers"

    async def get(self, request: web.Request) -> web.Response:
        """Return all configured Sendspin servers."""
        if not _sendspin_available():
            return await self.invalid_request(
                "Sendspin is not available. Requires Python 3.12+ and aiosendspin package."
            )

        servers = {
            server_id: server.model_dump(exclude={"server_name"})
            for server_id, server in self._ledfx.sendspin_servers.all().items()
        }
        return await self.bare_request_success({"servers": servers})

    async def post(self, request: web.Request) -> web.Response:
        """Add a new Sendspin server configuration."""
        if not _sendspin_available():
            return await self.invalid_request(
                "Sendspin is not available. Requires Python 3.12+ and aiosendspin package."
            )

        try:
            data = await request.json()
        except JSONDecodeError:
            _LOGGER.warning("POST /api/sendspin/servers: invalid JSON body")
            return await self.json_decode_error()

        if not isinstance(data.get("id"), str):
            _LOGGER.warning("POST /api/sendspin/servers: missing required field 'id'")
            return await self.invalid_request("Required key not provided: 'id'")

        if "server_url" not in data:
            _LOGGER.warning(
                "POST /api/sendspin/servers: missing required field 'server_url'"
            )
            return await self.invalid_request("Required key not provided: 'server_url'")

        # v1-compat: a blank id is "default".
        server_id = server_id_of(data["id"])
        try:
            self._ledfx.sendspin_servers.add_unnamed(
                server_id,
                data["server_url"],
                data.get("client_name", DEFAULT_CLIENT_NAME),
            )
        except Invalid as err:
            _LOGGER.warning(
                "POST /api/sendspin/servers: invalid server_url: %s", err.detail
            )
            return await self.invalid_request(err.detail)
        except Conflict:
            _LOGGER.warning(
                "POST /api/sendspin/servers: server '%s' already exists",
                server_id,
            )
            return await self.invalid_request(
                f"Server '{server_id}' already exists. Use PUT to update."
            )
        except ValidationError as err:
            return await self.validation_error(err)

        return await self.request_success(
            type="success",
            message=f"Sendspin server '{server_id}' added.",
        )
