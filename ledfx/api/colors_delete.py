import logging

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.errors import Conflict

_LOGGER = logging.getLogger(__name__)


class ColorDeleteEndpoint(RestEndpoint):
    """REST end-point for deleting user colors or gradients"""

    ENDPOINT_PATH = "/api/colors/{color_id}"

    async def delete(self, color_id: str) -> web.Response:
        """Delete a user color or gradient.

        Args:
            color_id (str): The name of the color or gradient to delete. A
                color with this name, built-in or not, comes before a gradient.

        Returns:
            web.Response: The HTTP response object.
        """
        palette = self._ledfx.palette
        for entries in (palette.colors, palette.gradients):
            if color_id not in entries:
                continue
            try:
                entries.delete_by_name(color_id)
            except Conflict as err:
                error_message = f"Failed to delete {entries.kind} {color_id}: {err}"
                _LOGGER.warning("%s", error_message)
                return await self.invalid_request(error_message)
            return await self.request_success(
                "success", f"Deleted {entries.kind} {color_id}"
            )

        error_message = f"Color or gradient {color_id} not found"
        _LOGGER.warning("%s", error_message)
        return await self.invalid_request(error_message)
