import logging
import os
import sys

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.configuration.models import MigrationReportFile
from ledfx.consts import PROJECT_VERSION
from ledfx.effects.audio import SENDSPIN_ONLY
from ledfx.sendspin import SENDSPIN_AVAILABLE
from ledfx.snapcast.stream import FLAC_AVAILABLE

# Platforms whose media players LedFx can read. Elsewhere the switch would be
# an offer LedFx cannot keep, so clients can hide it instead.
_NOW_PLAYING_PLATFORMS = ("win32", "linux")

_LOGGER = logging.getLogger(__name__)


def _about(report: MigrationReportFile | None) -> dict[str, object] | None:
    """What the UI needs to tell the user that an update changed the ids. The
    ids themselves are in GET /api/migration_report."""
    if report is None:
        return None
    return {
        "file": report.file,
        "from": report.from_version,
        "to": report.to_version,
        "created": report.created,
        "acknowledged": report.acknowledged,
    }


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
            "migration_report": _about(self._ledfx.migration_reports.newest()),
            "features": {
                "sendspin": SENDSPIN_AVAILABLE,
                "snapcast": True,
                "snapcast_flac": FLAC_AVAILABLE,
                # Supported here, and opted into. Both matter: the switch is
                # only worth showing on a platform that has a provider, and
                # clients must not assume the feature is running.
                "now_playing": sys.platform in _NOW_PLAYING_PLATFORMS
                and not SENDSPIN_ONLY,
                "now_playing_enabled": self._ledfx.settings.stored.now_playing_enabled,
            },
            "silence_scene": silence_scene.status()
            if silence_scene is not None
            else None,
        }
        return await self.bare_request_success(response)
