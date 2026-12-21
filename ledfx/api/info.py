import logging
import os

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.consts import PROJECT_VERSION
from ledfx.sendspin import SENDSPIN_AVAILABLE

_LOGGER = logging.getLogger(__name__)


class InfoEndpoint(RestEndpoint):
    ENDPOINT_PATH = "/api/info"

    async def get(self) -> web.Response:
        """
        Get information about the LedFx Controller.

        Returns:
            web.Response: The response containing the controller information.
        """
        silence_scene = getattr(self._ledfx, "silence_scene", None)
        response = {
            "url": self._ledfx.http.base_url,
            "name": "LedFx Controller",
            "version": PROJECT_VERSION,
            "github_sha": os.getenv("GITHUB_SHA", "unknown"),
            "is_release": os.getenv("IS_RELEASE", "false").lower(),
            "developer_mode": self._ledfx.config.dev_mode,
            "config_error": self._ledfx.config_store.error,
            # Which ids the last update changed. None has changed any yet.
            "migration_report": None,
            "features": {
                "sendspin": SENDSPIN_AVAILABLE,
            },
            "silence_scene": silence_scene.status()
            if silence_scene is not None
            else None,
        }
        return await self.bare_request_success(response)
