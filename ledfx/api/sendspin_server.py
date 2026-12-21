"""API endpoint for updating and deleting an individual Sendspin server configuration."""

import logging
from json import JSONDecodeError

from aiohttp import web
from pydantic import ValidationError

from ledfx.api import RestEndpoint
from ledfx.configuration.models import SendspinServerConfig
from ledfx.sendspin.config import validate_sendspin_server_url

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

        servers = self._ledfx.config.sendspin_servers
        if server_id not in servers:
            return await self.invalid_request(f"Server '{server_id}' not found.")

        update = {}
        if "server_url" in data:
            server_url = data["server_url"]
            if isinstance(server_url, str):
                server_url = server_url.strip()
            valid, reason = validate_sendspin_server_url(server_url)
            # One that an older LedFx stored can stay.
            if not valid and server_url != servers[server_id].server_url:
                _LOGGER.warning(
                    "PUT /api/sendspin/servers/%s: invalid server_url: %s",
                    server_id,
                    reason,
                )
                return await self.invalid_request(reason)
            update["server_url"] = server_url

        if "client_name" in data:
            update["client_name"] = data["client_name"]

        old = servers[server_id]
        try:
            new = SendspinServerConfig.model_validate({**old.model_dump(), **update})
        except ValidationError as err:
            return await self.validation_error(err)
        servers[server_id] = new

        self._ledfx.config_store.request_save()
        self._ledfx.load_sendspin_servers()
        if new != old:
            # The stream reads its server's settings when it opens.
            self._ledfx.audio_service.restart_sendspin_stream(server_id)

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

        servers = self._ledfx.config.sendspin_servers
        if server_id not in servers:
            return await self.invalid_request(f"Server '{server_id}' not found.")

        del servers[server_id]

        self._ledfx.config_store.request_save()
        self._ledfx.load_sendspin_servers()
        self._ledfx.audio_service.close_sendspin_stream(server_id)

        return await self.request_success(
            type="success",
            message=f"Sendspin server '{server_id}' removed.",
        )
