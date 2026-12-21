"""API endpoint for updating and deleting an individual Sendspin server configuration."""

import logging
from json import JSONDecodeError

from aiohttp import web
from pydantic import ValidationError

from ledfx.api import RestEndpoint
from ledfx.errors import Invalid, NotFound

_LOGGER = logging.getLogger(__name__)


def _sendspin_available():
    from ledfx.sendspin import SENDSPIN_AVAILABLE

    return SENDSPIN_AVAILABLE


class SendspinServerEndpoint(RestEndpoint):
    """REST endpoint for updating and deleting an individual Sendspin server."""

    ENDPOINT_PATH = "/api/sendspin/servers/{server_id}"

    async def put(self, server_id: str, request: web.Request) -> web.Response:
        """Update an existing Sendspin server configuration."""
        if not _sendspin_available():
            return await self.invalid_request(
                "Sendspin is not available. Requires Python 3.12+ and aiosendspin package."
            )

        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()

        # v1-compat: other keys are ignored.
        changes = {k: data[k] for k in ("server_url", "client_name") if k in data}
        try:
            self._ledfx.sendspin_servers.update(server_id, changes)
        except NotFound:
            return await self.invalid_request(f"Server '{server_id}' not found.")
        except Invalid as err:
            _LOGGER.warning(
                "PUT /api/sendspin/servers/%s: invalid server_url: %s",
                server_id,
                err.detail,
            )
            return await self.invalid_request(err.detail)
        except ValidationError as err:
            return await self.validation_error(err)

        return await self.request_success(
            type="success",
            message=f"Sendspin server '{server_id}' updated.",
        )

    async def delete(self, server_id: str, request: web.Request) -> web.Response:
        """Remove a Sendspin server configuration."""
        if not _sendspin_available():
            return await self.invalid_request(
                "Sendspin is not available. Requires Python 3.12+ and aiosendspin package."
            )

        try:
            self._ledfx.sendspin_servers.remove(server_id)
        except NotFound:
            return await self.invalid_request(f"Server '{server_id}' not found.")

        return await self.request_success(
            type="success",
            message=f"Sendspin server '{server_id}' removed.",
        )
