"""API endpoint for discovering Sendspin servers on the local network via mDNS."""

from typing import TypedDict

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.errors import Unavailable
from ledfx.sendspin.discovery import (
    SENDSPIN_SEARCH_S,
    FoundSendspinServer,
    find_sendspin_servers,
)

_MAX_TIMEOUT = 30.0
_MIN_TIMEOUT = 0.1


class DiscoveredServer(TypedDict):
    """Sendspin server information returned by mDNS discovery."""

    name: str
    server_url: str
    host: str
    port: int
    already_configured: bool


def _sendspin_available():
    from ledfx.sendspin import SENDSPIN_AVAILABLE

    return SENDSPIN_AVAILABLE


class SendspinDiscoverEndpoint(RestEndpoint):
    """REST endpoint for discovering Sendspin servers on the local network."""

    ENDPOINT_PATH = "/api/sendspin/discover"

    async def get(self, request: web.Request) -> web.Response:
        """
        Scan the local network for Sendspin servers via mDNS.

        Query Parameters:
            timeout (float): Scan duration in seconds. Default 3.0, max 30.0.
        """
        if not _sendspin_available():
            return await self.invalid_request(
                "Sendspin is not available. Requires Python 3.12+ and aiosendspin package."
            )

        try:
            timeout = float(request.rel_url.query.get("timeout", SENDSPIN_SEARCH_S))
        except (ValueError, TypeError):
            return await self.invalid_request("timeout must be a number")

        if not (_MIN_TIMEOUT <= timeout <= _MAX_TIMEOUT):
            return await self.invalid_request(
                f"timeout must be between {_MIN_TIMEOUT} and {_MAX_TIMEOUT} seconds"
            )

        found: list[FoundSendspinServer] = []
        servers = self._ledfx.sendspin_servers
        try:
            await find_sendspin_servers(self._ledfx.mdns, servers, found, timeout)
        except Unavailable as error:
            # v1 answers with the network's own error.
            raise error.__cause__ or error

        # As v1 always did: a stored url with a login is another one.
        configured_urls = {server.server_url for server in servers.all().values()}
        discovered = [
            DiscoveredServer(
                name=server.name,
                server_url=server.server_url,
                host=server.address,
                port=server.port,
                # Asked now: it may have been added during the search.
                already_configured=server.server_url in configured_urls,
            )
            for server in found
        ]

        count = len(discovered)
        if count:
            reason = f"Discovery complete. {count} server(s) found."
        else:
            reason = (
                "Discovery complete. No Sendspin servers found on the local network."
            )

        return await self.request_success(
            type="info",
            message=reason,
            data={"servers": discovered},
        )
