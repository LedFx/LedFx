"""Pictures as thumbnails and as frames. These functions read files and decode
pictures, so they run off the event loop (AssetWork.decode)."""

import io
import logging
import os
from collections.abc import Iterator
from typing import NamedTuple

from PIL import Image, ImageSequence

from ledfx import assets
from ledfx.errors import NotReady, Unavailable
from ledfx.libraries.cache import ImageCache
from ledfx.utilities.security_utils import (
    DOWNLOAD_TIMEOUT,
    url_for_log,
    validate_pil_image,
)
from ledfx.utils import get_image_cache, image_from_url

_LOGGER = logging.getLogger(__name__)

# How large a thumbnail can be, in pixels
DEFAULT_THUMBNAIL_SIZE = 128
MIN_THUMBNAIL_SIZE = 16
MAX_THUMBNAIL_SIZE = 512


def is_url(src: str) -> bool:
    """Is it a picture on the web, and not in one of LedFx's folders?"""
    return src.startswith(("http://", "https://"))


def find_picture(
    config_dir: str, src: str, *, download_timeout: float = DOWNLOAD_TIMEOUT
) -> str:
    """The file of a picture: the user's ("icons/led.png"), a built-in one
    ("builtin://skull.gif"), or one from the web, which is downloaded unless it is
    cached. Raises as assets.find_asset() and image_from_url() do."""
    if not is_url(src):
        return assets.find_asset(config_dir, src)

    cache = get_image_cache()
    if cache is None:
        raise Unavailable("The image cache")
    image_from_url(src, timeout=download_timeout).close()
    path = cache.get(src)
    if path is None:
        raise NotReady(f"LedFx could not store {url_for_log(src)}")
    return path


def picture_content_type(file_path: str) -> str:
    """
    Determine content type from file extension.

    Args:
        file_path: Path to the file

    Returns:
        MIME type string
    """
    ext = os.path.splitext(file_path)[1].lower()

    content_types = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
        ".tiff": "image/tiff",
        ".tif": "image/tiff",
        ".ico": "image/x-icon",
    }

    return content_types.get(ext, "application/octet-stream")


class Thumbnail(NamedTuple):
    """A thumbnail as it is sent and cached."""

    data: bytes
    content_type: str


class ThumbnailOptions(NamedTuple):
    """How a thumbnail is made: with the picture's URL, its key in the cache."""

    size: int
    dimension: str
    animated: bool


class AnimationTooLarge(Exception):
    """The picture has more frames, or larger ones, than LedFx decodes."""


def read_cached_thumbnail(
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


def make_and_cache_thumbnail(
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


def _calculate_thumbnail_dimensions(
    width: int, height: int, size: int, dimension: str
) -> tuple[int, int]:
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


def jpeg_frames(image: Image.Image) -> Iterator[bytes]:
    """Each frame of a picture as a JPEG, which loses a bit but is much
    smaller."""
    for frame in ImageSequence.Iterator(image):
        buffer = io.BytesIO()
        frame.convert("RGB").save(buffer, format="JPEG")
        yield buffer.getvalue()
