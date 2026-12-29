"""API endpoint for downloading individual assets."""

import asyncio
import logging

from aiohttp import web

from ledfx import assets, images
from ledfx.api import RestEndpoint
from ledfx.errors import Invalid, LedFxError, Unavailable
from ledfx.utilities.security_utils import error_for_log, url_for_log

_LOGGER = logging.getLogger(__name__)


class AssetsDownloadEndpoint(RestEndpoint):
    """
    REST API endpoint for downloading individual assets.

    Supports user-uploaded assets, built-in assets, and remote URLs:
    - User assets: "icons/led.png" (no prefix)
    - Built-in assets: "builtin://flame.webp" (builtin:// prefix)
    - Remote URLs: "https://example.com/image.gif" (automatically fetched and cached)

    Supports both GET and POST methods:
    - GET: /api/assets/download?path=icons/led.png (browser-friendly)
    - POST: JSON body with {"path": "icons/led.png"} (programmatic use)

    Remote URLs are validated (SSRF protection, size limits, content validation),
    fetched if not cached, and cached for future requests.
    """

    ENDPOINT_PATH = "/api/assets/download"

    async def get(self, request: web.Request) -> web.Response:
        """
        Download a specific asset file via GET request.

        Query Parameters:
            path (required): Asset identifier
                - User assets: "icons/led.png" (no prefix)
                - Built-in assets: "builtin://flame.webp" (builtin:// prefix)
                - Cached URLs: "https://example.com/image.gif" (http:// or https://)

        Returns:
            Binary image file with appropriate Content-Type header,
            or error response if path is invalid or asset not found.
        """
        asset_path = request.query.get("path")

        if not asset_path:
            return await self.invalid_request(
                message='Required query parameter "path" was not provided',
                type="error",
            )

        return await self._download(request, asset_path)

    async def post(self, request: web.Request) -> web.Response:
        """
        Download a specific asset file via POST request.

        Request Body (JSON):
            path (required): Asset identifier
                - User assets: "icons/led.png" (no prefix)
                - Built-in assets: "builtin://flame.webp" (builtin:// prefix)
                - Cached URLs: "https://example.com/image.gif" (http:// or https://)

        Returns:
            Binary image file with appropriate Content-Type header,
            or error response if path is invalid or asset not found.
        """
        try:
            data = await request.json()
        except Exception:  # noqa: BLE001
            return await self.json_decode_error()

        asset_path = data.get("path")

        if not asset_path or not isinstance(asset_path, str):
            return await self.invalid_request(
                message='Required string attribute "path" was not provided',
                type="error",
            )

        return await self._download(request, asset_path)

    async def _download(self, request: web.Request, asset_path: str) -> web.Response:
        """
        Internal helper to download an asset given its path.

        Args:
            request: The aiohttp request object
            asset_path: Relative path to the asset (may include builtin:// prefix or HTTP/HTTPS URL)

        Returns:
            Binary file response or JSON error response
        """
        try:
            abs_path = await picture_path(self._ledfx.config_dir, asset_path)
        except Invalid as e:
            return await self.invalid_request(message=e.detail, type="error")
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning(
                "Failed to retrieve asset %s: %s",
                url_for_log(asset_path),
                error_for_log(e),
            )
            return await self.internal_error(message=f"Failed to retrieve asset: {e}")

        # Stream the file
        return web.FileResponse(
            path=abs_path,
            headers={"Content-Type": images.picture_content_type(abs_path)},
        )


async def picture_path(config_dir: str, asset_path: str) -> str:
    """images.find_or_download_picture(), off the loop. Raises Invalid with v1's answer."""
    try:
        return await asyncio.to_thread(
            images.find_or_download_picture, config_dir, asset_path
        )
    except Unavailable:
        raise Invalid("Image cache not initialized") from None
    except Exception as e:
        if images.is_url(asset_path):
            _LOGGER.warning(
                "Failed to download %s: %s", url_for_log(asset_path), error_for_log(e)
            )
            raise Invalid(f"Failed to download or validate URL: {asset_path}") from e
        if isinstance(e, LedFxError):
            raise Invalid(assets.v1_text(e)) from e
        raise
