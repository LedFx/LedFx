"""API endpoint for generating asset thumbnails."""

import asyncio
import logging

from aiohttp import web
from PIL import UnidentifiedImageError

from ledfx import assets, images
from ledfx.api import RestEndpoint
from ledfx.api.assets_download import picture_path
from ledfx.errors import Invalid
from ledfx.images import (
    DEFAULT_THUMBNAIL_SIZE,
    MAX_THUMBNAIL_SIZE,
    MIN_THUMBNAIL_SIZE,
)
from ledfx.utilities.security_utils import (
    TooManyScans,
    error_for_log,
    url_for_log,
)
from ledfx.utils import get_image_cache

_LOGGER = logging.getLogger(__name__)


def _picture_response(thumbnail: images.PictureFile) -> web.Response:
    return web.Response(
        body=thumbnail.data, headers={"Content-Type": thumbnail.content_type}
    )


class AssetsThumbnailEndpoint(RestEndpoint):
    """
    REST API endpoint for generating asset thumbnails on-demand.

    Generates thumbnails with configurable size, maintaining aspect ratio.
    - Static images: PNG format
    - Animated images: WebP format (preserves animation)

    Supports user-uploaded assets, built-in assets, and remote URLs:
    - User assets: "icons/led.png" (no prefix)
    - Built-in assets: "builtin://flame.webp" (builtin:// prefix)
    - Remote URLs: "https://example.com/image.gif" (automatically fetched and cached)

    Supports both GET and POST methods:
    - GET: /api/assets/thumbnail?path=icons/led.png&size=128 (browser-friendly)
    - POST: JSON body with parameters (programmatic use)

    Remote URLs are validated (SSRF protection, size limits, content validation),
    fetched if not cached, and cached for future requests.
    """

    ENDPOINT_PATH = "/api/assets/thumbnail"

    async def get(self, request: web.Request) -> web.Response:
        """
        Generate and return a thumbnail of an asset via GET request.

        Query Parameters:
            path (required): Asset identifier
                - User assets: "icons/led.png" (no prefix)
                - Built-in assets: "builtin://flame.webp" (builtin:// prefix)
                - Cached URLs: "https://example.com/image.gif" (http:// or https://)
            size (optional): Dimension size in pixels (default 128, range 16-512)
            dimension (optional): Which dimension to apply size to (default "max")
                - "max": Apply to longest axis (default)
                - "width": Apply to width, scale height proportionally
                - "height": Apply to height, scale width proportionally
            animated (optional): For multi-frame images, preserve animation (default true)
                - "true": Return animated WebP for animated images
                - "false": Return static PNG of first frame
            force_refresh (optional): Force regeneration bypassing cache (default false)
                - "true": Clear cache and regenerate thumbnail
                - "false": Use cached thumbnail if available

        Returns:
            PNG or WebP image data with appropriate Content-Type header.
            - Static images: image/png
            - Animated images (when animated=true): image/webp
            - Animated images (when animated=false): image/png (first frame only)
        """
        asset_path = request.query.get("path")

        if not asset_path:
            return await self.invalid_request(
                message='Required query parameter "path" was not provided',
                type="error",
            )

        # Get and validate size parameter
        size = request.query.get("size", str(DEFAULT_THUMBNAIL_SIZE))
        try:
            size = int(size)
            if size < MIN_THUMBNAIL_SIZE or size > MAX_THUMBNAIL_SIZE:
                return await self.invalid_request(
                    message=f"Size must be between {MIN_THUMBNAIL_SIZE} and {MAX_THUMBNAIL_SIZE} pixels",
                    type="error",
                )
        except (ValueError, TypeError, OverflowError):
            return await self.invalid_request(
                message="Size must be an integer",
                type="error",
            )

        # Get and validate dimension parameter
        dimension = request.query.get("dimension", "max")
        if dimension not in ("max", "width", "height"):
            return await self.invalid_request(
                message='Dimension must be "max", "width", or "height"',
                type="error",
            )

        # Get and validate animated parameter (query params are strings - accept "true"/"false")
        animated = request.query.get("animated", "true").lower() == "true"

        # Get and validate force_refresh parameter (query params are strings - accept "true"/"false")
        force_refresh = request.query.get("force_refresh", "false").lower() == "true"

        return await self._generate_thumbnail(
            request, asset_path, size, dimension, animated, force_refresh
        )

    async def post(self, request: web.Request) -> web.Response:
        """
        Generate and return a thumbnail of an asset.

        Request Body (JSON):
            path (required): Asset identifier
                - User assets: "icons/led.png" (no prefix)
                - Built-in assets: "builtin://flame.webp" (builtin:// prefix)
                - Cached URLs: "https://example.com/image.gif" (http:// or https://)
            size (optional): Dimension size in pixels (default 128, range 16-512)
            dimension (optional): Which dimension to apply size to (default "max")
                - "max": Apply to longest axis (default)
                - "width": Apply to width, scale height proportionally
                - "height": Apply to height, scale width proportionally
            animated (optional): For multi-frame images, preserve animation (default true)
                - true: Return animated WebP for animated images
                - false: Return static PNG of first frame
            force_refresh (optional): Force regeneration bypassing cache (default false)
                - true: Clear cache and regenerate thumbnail
                - false: Use cached thumbnail if available

        Returns:
            PNG or WebP image data with appropriate Content-Type header.
            - Static images: image/png
            - Animated images (when animated=true): image/webp
            - Animated images (when animated=false): image/png (first frame only)
        """
        try:
            data = await request.json()
        except Exception:  # noqa: BLE001
            return await self.json_decode_error()

        asset_path = data.get("path")
        if not asset_path:
            return await self.invalid_request(
                message='Required attribute "path" was not provided',
                type="error",
            )

        # Get and validate size parameter
        size = data.get("size", DEFAULT_THUMBNAIL_SIZE)
        try:
            size = int(size)
            if size < MIN_THUMBNAIL_SIZE or size > MAX_THUMBNAIL_SIZE:
                return await self.invalid_request(
                    message=f"Size must be between {MIN_THUMBNAIL_SIZE} and {MAX_THUMBNAIL_SIZE} pixels",
                    type="error",
                )
        except (ValueError, TypeError, OverflowError):
            return await self.invalid_request(
                message="Size must be an integer",
                type="error",
            )

        # Get and validate dimension parameter
        dimension = data.get("dimension", "max")
        if dimension not in ("max", "width", "height"):
            return await self.invalid_request(
                message='Dimension must be "max", "width", or "height"',
                type="error",
            )

        # Get and validate animated parameter
        animated = data.get("animated", True)
        if not isinstance(animated, bool):
            return await self.invalid_request(
                message=f"Invalid animated value type: {type(animated).__name__}. Must be boolean (true/false)",
                type="error",
            )

        # Get and validate force_refresh parameter
        force_refresh = data.get("force_refresh", False)
        if not isinstance(force_refresh, bool):
            return await self.invalid_request(
                message=f"Invalid force_refresh value type: {type(force_refresh).__name__}. Must be boolean (true/false)",
                type="error",
            )

        return await self._generate_thumbnail(
            request, asset_path, size, dimension, animated, force_refresh
        )

    async def _generate_thumbnail(
        self,
        request: web.Request,
        asset_path: str,
        size: int,
        dimension: str,
        animated: bool,
        force_refresh: bool,
    ) -> web.Response:
        """
        Internal helper to generate a thumbnail for an asset.

        Args:
            request: The aiohttp request object
            asset_path: Asset identifier (may include builtin:// prefix or HTTP/HTTPS URL)
            size: Thumbnail size in pixels (16-512)
            dimension: Which dimension to apply size to ("max", "width", or "height")
            animated: Whether to preserve animation for multi-frame images
            force_refresh: Whether to bypass cache and regenerate

        Returns:
            Binary image response (PNG or WebP) or JSON error response
        """
        # The thumbnails of a picture from the web are kept under its URL.
        cache_url = (
            asset_path
            if images.is_url(asset_path)
            else assets.thumbnail_key(asset_path)
        )
        options = images.ThumbnailOptions(size, dimension, animated)

        # Check cache first (unless force_refresh is requested)
        cache = get_image_cache()
        if cache and not force_refresh:
            cached = await asyncio.to_thread(
                images.read_cached_thumbnail, cache, cache_url, options
            )
            if cached:
                return _picture_response(cached)

        try:
            abs_path = await picture_path(self._ledfx.config_dir, asset_path)
        except Invalid as e:
            return await self.invalid_request(message=e.detail, type="error")
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Failed to process thumbnail request: %s", e)
            return await self.internal_error(message=f"Failed to process request: {e}")

        try:
            thumbnail = await self._ledfx.asset_work.decode(
                images.make_and_cache_thumbnail,
                abs_path,
                options,
                cache,
                cache_url,
                replace=force_refresh,
            )
        except FileNotFoundError:  # deleted since it was looked up
            return await self.invalid_request(
                message=f"Asset not found: {asset_path}", type="error"
            )
        except UnidentifiedImageError:  # its text names the bytes in memory
            reason = f"cannot identify image file {asset_path!r}"
            _LOGGER.warning(
                "Failed to generate thumbnail for %s: no picture",
                url_for_log(asset_path),
            )
            return await self.internal_error(
                message=f"Failed to generate thumbnail: {reason}"
            )
        except TooManyScans as e:
            return await self.invalid_request(message=str(e), type="error")
        except images.AnimationTooLarge:
            return await self.invalid_request(
                message="Animation exceeds frame or size limits",
                type="error",
            )
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning(
                "Failed to generate thumbnail for %s: %s",
                url_for_log(asset_path),
                error_for_log(e),
            )
            return await self.internal_error(
                message=f"Failed to generate thumbnail: {e}"
            )
        return _picture_response(thumbnail)
