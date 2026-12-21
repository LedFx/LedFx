import logging
from json import JSONDecodeError
from typing import TYPE_CHECKING

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.api.v1_compat import v1_color
from ledfx.color import validate_gradient

if TYPE_CHECKING:
    from ledfx.palette import Colors, Gradients, Palette

_LOGGER = logging.getLogger(__name__)


def deletion_error(palette: "Palette", key: str) -> str | None:
    """Why a color or gradient cannot be deleted, or None if it can."""
    sections = (palette.colors, palette.gradients)
    own = [entries for entries in sections if entries.is_users_own(key)]
    if own:
        reasons = [entries.in_use_by_name(key) for entries in own]
        return next((reason for reason in reasons if reason is not None), None)
    if any(key in entries.built_in for entries in sections):
        return f"Cannot delete built-in color or gradient: {key}"
    return f"Color or gradient {key} not found"


class ColorEndpoint(RestEndpoint):
    # DELETE takes a list of color names.
    OBJECT_BODY_METHODS = ("PUT", "POST")
    ENDPOINT_PATH = "/api/colors"

    async def get(self) -> web.Response:
        """
        Get LedFx colors and gradients

        Returns:
            web.Response: The response containing the colors and gradients.
        """
        palette = self._ledfx.palette
        response = {
            "colors": {
                "builtin": palette.colors.built_in,
                "user": palette.colors.own,
            },
            "gradients": {
                "builtin": palette.gradients.built_in,
                "user": palette.gradients.own,
            },
        }
        return await self.bare_request_success(response)

    async def delete(self, request: web.Request) -> web.Response:
        """
        Deletes a user defined color or gradient
        Request body is a string of the color key to delete
        eg. ["my_red_color"]

        Parameters:
        - request (web.Request): The HTTP request object

        Returns:
        - web.Response: The HTTP response object
        """

        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()
        if not isinstance(data, list) or not all(isinstance(k, str) for k in data):
            return await self.invalid_request(
                "Request body must be a JSON list of color names"
            )

        palette = self._ledfx.palette
        for key in data:
            if reason := deletion_error(palette, key):
                return await self.invalid_request(reason)
        for key in data:
            for entries in (palette.colors, palette.gradients):
                if entries.is_users_own(key):
                    entries.delete_by_name(key)

        keys_str = ", ".join(data)
        return await self.request_success("success", f"Deleted {keys_str}")

    async def post(self, request: web.Request) -> web.Response:
        """
        Creates or updates existing colors or gradients.

        Parameters:
        - request (web.Request): The request containing the color or gradient to create or update.

        Returns:
        - web.Response: The HTTP response object.

        Example:
        ```
        {
            "my_red_color": "#ffffff"
        }
        ```
        or
        ```
        {
            "my_cool_gradient": "lin..."
        }
        """
        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()
        if data is None:
            return await self.invalid_request("Required attribute was not provided")

        # Check every entry first, so a rejected request saves nothing.
        palette = self._ledfx.palette
        staged: list[tuple[Colors | Gradients, str, str]] = []
        for key, val in data.items():
            entries: Colors | Gradients
            try:
                # v1-compat: a colour may be an [r, g, b] list.
                value = v1_color(val)
                entries = palette.colors
            except ValueError:
                try:
                    value = validate_gradient(val)
                except ValueError:
                    return await self.invalid_request(
                        f"{key} is not a valid color or gradient"
                    )
                entries = palette.gradients
            entries.ensure_not_built_in(key)
            staged.append((entries, key, value))
        for entries, key, value in staged:
            entries.save_by_name(key, value)

        keys_str = ", ".join(data)
        return await self.request_success("success", f"Saved {keys_str}")
