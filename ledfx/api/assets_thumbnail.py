import asyncio

"""API endpoint for generating asset thumbnails."""

import io
import logging
import os
from typing import NamedTuple

from aiohttp import web
from PIL import Image, UnidentifiedImageError

from ledfx import assets
from ledfx.api import RestEndpoint
from ledfx.libraries.cache import ImageCache
from ledfx.utilities.security_utils import (
    error_for_log,
    url_for_log,
    validate_pil_image,
)
from ledfx.utils import get_image_cache

_LOGGER = logging.getLogger(__name__)

# Default and limits for thumbnail size
DEFAULT_THUMBNAIL_SIZE = 128
MIN_THUMBNAIL_SIZE = 16
MAX_THUMBNAIL_SIZE = 512


def _calculate_thumbnail_dimensions(width, height, size, dimension):
    """
    Calculate thumbnail dimensions based on the requested size and dimension mode.

    Args:
        width: Original image width in pixels
        height: Original image height in pixels
        size: Target size in pixels
        dimension: Dimension mode - "max", "width", or "height"

    Returns:
        tuple: (new_width, new_height) for the thumbnail

    Raises:
        ValueError: If width or height are not positive non-zero integers
    """
    if width <= 0 or height <= 0:
        raise ValueError(
            f"Width and height must be positive non-zero integers, got width={width}, height={height}"
        )

    if dimension == "width":
        new_width = size
        new_height = max(1, int(height * (size / width)))
    elif dimension == "height":
        new_height = size
        new_width = max(1, int(width * (size / height)))
    else:  # dimension == "max"
        # Apply size to longest axis, maintaining aspect ratio
        if width > height:
            new_width = size
            new_height = max(1, int(height * (size / width)))
        else:
            new_height = size
            new_width = max(1, int(width * (size / height)))

    return new_width, new_height


class Thumbnail(NamedTuple):
    """A thumbnail as it is sent and cached."""

    data: bytes
    content_type: str

    def response(self) -> web.Response:
        return web.Response(body=self.data, headers={"Content-Type": self.content_type})


class ThumbnailOptions(NamedTuple):
    """How a thumbnail is made: with the picture's URL, its key in the cache."""

    size: int
    dimension: str
    animated: bool


class AnimationTooLarge(Exception):
    """The picture has more frames, or larger ones, than LedFx decodes."""


# These run in the executor: they read files and decode pictures.


def _read_cached_thumbnail(
    cache: ImageCache, cache_url: str, options: ThumbnailOptions
) -> Thumbnail | None:
    """The cached thumbnail, or None when it has to be made."""
    cached_path = cache.get(cache_url, options._asdict())
    if not cached_path:
        return None
    try:
        with open(cached_path, "rb") as f:
            data = f.read()
    except OSError as e:
        _LOGGER.warning("Failed to read cached thumbnail, regenerating: %s", e)
        cache.delete(cache_url, options._asdict())
        return None
    _LOGGER.debug(
        "Returning cached thumbnail for %s (%s)", url_for_log(cache_url), options
    )
    return Thumbnail(
        data, "image/webp" if cached_path.endswith(".webp") else "image/png"
    )


def _make_and_cache_thumbnail(
    path: str,
    options: ThumbnailOptions,
    cache: ImageCache | None,
    cache_url: str,
    *,
    replace: bool,
) -> Thumbnail:
    """Make a thumbnail and store it, with replace in place of a cached one.
    A failure to store it is logged: the thumbnail is still sent."""
    made_from = _file_version(path)
    thumbnail = _make_thumbnail(assets.read_picture(path), options)
    if cache is None:
        return thumbnail

    # An upload replaces the picture under this lock, and then drops its cached
    # thumbnails. So either this one is not stored, or it is dropped.
    with assets.asset_files_lock:
        if _file_version(path) != made_from:
            return thumbnail
        if replace:
            cache.delete(cache_url, options._asdict())
        try:
            cache.put(
                cache_url,
                thumbnail.data,
                thumbnail.content_type,
                params=options._asdict(),
            )
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Failed to cache thumbnail: %s", e)
    return thumbnail


def _file_version(path: str) -> tuple[int, int, int] | None:
    """Changes when the file is replaced; None when it is gone."""
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size, stat.st_ino


def _make_thumbnail(picture: io.BytesIO, options: ThumbnailOptions) -> Thumbnail:
    """An animated WebP of an animated picture, unless animated is False, and
    a PNG of the (first) frame otherwise. Raises AnimationTooLarge."""
    with Image.open(picture) as img:
        n_frames = getattr(img, "n_frames", 1)
        if getattr(img, "is_animated", False) and n_frames > 1:
            if options.animated:
                return _make_animated_thumbnail(img, n_frames, options)
            img.seek(0)  # Get first frame

        # Convert to RGB if necessary (handles RGBA, P, etc.)
        frame = img if img.mode in ("RGB", "L") else img.convert("RGB")
        buffer = io.BytesIO()
        _shrink(frame, options).save(buffer, format="PNG", optimize=True)
        return Thumbnail(buffer.getvalue(), "image/png")


def _make_animated_thumbnail(
    img: Image.Image, n_frames: int, options: ThumbnailOptions
) -> Thumbnail:
    # Assets on disk may predate the upload-time frame caps, so check before
    # decoding every frame.
    if not validate_pil_image(img):
        raise AnimationTooLarge

    frames = []
    durations = []
    for frame_idx in range(n_frames):
        img.seek(frame_idx)
        # RGBA handles palette and grayscale frames properly.
        frames.append(_shrink(img.convert("RGBA"), options))
        # Frame duration (default 100ms if not available)
        durations.append(img.info.get("duration", 100))

    buffer = io.BytesIO()
    frames[0].save(
        buffer,
        format="WEBP",
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
        optimize=True,
    )
    return Thumbnail(buffer.getvalue(), "image/webp")


def _shrink(img: Image.Image, options: ThumbnailOptions) -> Image.Image:
    width, height = img.size
    return img.resize(
        _calculate_thumbnail_dimensions(width, height, options.size, options.dimension),
        Image.Resampling.LANCZOS,
    )


class AssetsThumbnailEndpoint(RestEndpoint):
    """
    REST API endpoint for generating asset thumbnails on-demand.

    Generates thumbnails with configurable size, maintaining aspect ratio.
    - Static images: PNG format
    - Animated images: WebP format (preserves animation)

    Supports user-uploaded assets, built-in assets, and remote URLs:
    - User assets: "icons/led.png" (no prefix)
    - Built-in assets: "builtin://skull.gif" (builtin:// prefix)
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
                - Built-in assets: "builtin://skull.gif" (builtin:// prefix)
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
                - Built-in assets: "builtin://skull.gif" (builtin:// prefix)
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
        # Check if path is a cached remote URL
        is_cached_url = asset_path.startswith(("http://", "https://"))

        # Create cache key with parameters
        # Use "asset://" prefix for local assets to distinguish from URL-based cache
        # For cached URLs, use the URL directly as the cache key
        if is_cached_url:
            cache_url = asset_path
        else:
            cache_url = f"asset://{asset_path}"

        options = ThumbnailOptions(size, dimension, animated)

        # Check cache first (unless force_refresh is requested)
        cache = get_image_cache()
        if cache and not force_refresh:
            cached = await asyncio.to_thread(
                _read_cached_thumbnail, cache, cache_url, options
            )
            if cached:
                return cached.response()

        try:
            # For URLs, fetch and cache if needed (with validation)
            if is_cached_url:
                from ledfx.utils import open_image

                # open_image handles URL validation, download, and caching
                try:
                    image = await asyncio.to_thread(
                        open_image, asset_path, config_dir=self._ledfx.config_dir
                    )
                    if not image:
                        return await self.invalid_request(
                            message=f"Failed to download or validate URL: {asset_path}",
                            type="error",
                        )

                    # Get cached path after successful download
                    if not cache:
                        return await self.invalid_request(
                            message="Image cache not initialized",
                            type="error",
                        )

                    abs_path = await asyncio.to_thread(cache.get, asset_path)
                    if not abs_path:
                        return await self.invalid_request(
                            message=f"Failed to cache URL: {asset_path}",
                            type="error",
                        )
                except Exception as e:  # noqa: BLE001
                    _LOGGER.warning(
                        "Failed to fetch URL %s: %s",
                        url_for_log(asset_path),
                        error_for_log(e),
                    )
                    return await self.invalid_request(
                        message=f"Failed to fetch URL: {e}",
                        type="error",
                    )
            else:
                # Get the asset path (checks both user assets and built-in assets)
                exists, abs_path, error = await asyncio.to_thread(
                    assets.get_asset_or_builtin_path,
                    self._ledfx.config_dir,
                    asset_path,
                )

                if not exists or abs_path is None:
                    return await self.invalid_request(
                        message=error or f"Asset not found: {asset_path}",
                        type="error",
                    )

            try:
                thumbnail = await self._ledfx.asset_work.decode(
                    _make_and_cache_thumbnail,
                    abs_path,
                    options,
                    cache,
                    cache_url,
                    replace=force_refresh,
                )
                return thumbnail.response()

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
            except AnimationTooLarge:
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

        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Failed to process thumbnail request: %s", e)
            return await self.internal_error(message=f"Failed to process request: {e}")
