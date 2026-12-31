"""Pictures, their thumbnails, frames and colors.

A picture is named by its src: a path in the user's asset folder
("icons/led.png"), a built-in picture ("builtin://flame.webp") or an http(s) URL.

The coroutines answer within TIME_LIMIT_S. The other functions read files and
decode pictures, so they run off the event loop (AssetWork.decode)."""

import asyncio
import contextlib
import io
import itertools
import logging
import os
from collections.abc import AsyncGenerator, Generator, Iterator, Mapping
from typing import TYPE_CHECKING, NamedTuple

import pybase64
from PIL import Image, ImageSequence

from ledfx import assets
from ledfx.configuration.fields import picture_settings
from ledfx.errors import Invalid, NotFound, NotReady, Unavailable
from ledfx.libraries.cache import CachedImage, ImageCache
from ledfx.messages import Message, Sentence
from ledfx.usage import UsedBy
from ledfx.utilities.gradient_extraction import (
    PictureGradients,
    extract_gradient_metadata,
)
from ledfx.utilities.security_utils import (
    ALLOWED_IMAGE_EXTENSIONS,
    TooManyScans,
    error_for_log,
    refuse_too_many_scans,
    url_for_log,
    validate_pil_image,
)
from ledfx.utils import (
    PICTURE_NOT_STORED,
    download_into_cache,
    get_image_cache,
    image_from_url,
    on_black,
)

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# How long a client waits for a picture, or for its download
TIME_LIMIT_S = 10

# How large a thumbnail can be, in pixels
DEFAULT_THUMBNAIL_SIZE = 128
MIN_THUMBNAIL_SIZE = 16
MAX_THUMBNAIL_SIZE = 512


# The image of a scene or a playlist without a picture: an icon of the page of LedFx 2.
_NO_PICTURE = "Wallpaper"


def is_url(src: str) -> bool:
    """Is it a picture on the web, and not in one of LedFx's folders?"""
    return src.startswith(("http://", "https://"))


def picture_of(image: str | None) -> str | None:
    """The src of the picture that a scene or a playlist has as its image. None for
    the name of an icon, which only the page of LedFx 2 has.

    That page writes "image:file:///" before a path, and docs/apis/scenes.md has
    "image: "."""
    if image is None:
        return None
    src = image.removeprefix("image:").strip().removeprefix("file:///")
    is_picture = (
        image.startswith(("image:", "file:///"))
        or is_url(src)
        or src.startswith(assets.BUILTIN_PREFIX)
        or os.path.splitext(src)[1].lower() in ALLOWED_IMAGE_EXTENSIONS
    )
    return src if src and is_picture else None


def image_of(picture: str | None) -> str:
    """How that picture is stored: as the page of LedFx 2 shows it too."""
    return _NO_PICTURE if picture is None else f"image:{picture}"


def find_picture(config_dir: str, src: str) -> str:
    """The file of a picture: the user's ("icons/led.png"), a built-in one
    ("builtin://flame.webp"), or LedFx's copy of one from the web. Raises as
    assets.find_asset() does, and NotFound without a copy: looking at a picture
    downloads nothing."""
    if not is_url(src):
        return assets.find_asset(config_dir, src)
    path = image_cache().get(src)
    if path is None:
        raise NotFound("A copy of", url_for_log(src))
    return path


def find_or_download_picture(config_dir: str, src: str) -> str:
    """find_picture() for v1, which downloads a picture from the web that LedFx
    has no copy of. Raises as image_from_url() does, too."""
    if not is_url(src):
        return assets.find_asset(config_dir, src)
    cache = image_cache()
    image_from_url(src).close()
    path = cache.get(src)
    if path is None:
        raise NotReady(PICTURE_NOT_STORED(address=url_for_log(src)))
    return path


# By what Pillow calls the format
CONTENT_TYPES = {
    "BMP": "image/bmp",
    "GIF": "image/gif",
    "ICO": "image/x-icon",
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "PPM": "image/x-portable-anymap",
    "TIFF": "image/tiff",
    "WEBP": "image/webp",
}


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


class PictureFile(NamedTuple):
    """A picture, or a thumbnail of one, as it is sent."""

    data: bytes
    content_type: str


class ThumbnailOptions(NamedTuple):
    """How a thumbnail is made: with the picture's URL, its key in the cache."""

    size: int
    dimension: str
    animated: bool


class AnimationTooLarge(Exception):
    """The picture has more frames, or larger ones, than LedFx decodes."""


class Frames(NamedTuple):
    """The first frames of a picture."""

    total: int  # how many it has
    jpegs: list[str]  # in base64


_NOT_DECODED = Sentence(
    "picture_not_decoded", "LedFx can't read this picture: {picture}"
)

# What Pillow raises for a file that is broken or no picture
_BROKEN_PICTURE = (
    OSError,
    SyntaxError,
    ValueError,
    EOFError,
    Image.DecompressionBombError,
)


@contextlib.asynccontextmanager
async def _time_limit(src: str) -> AsyncGenerator[None, None]:
    """Raise NotReady after TIME_LIMIT_S. A download or a thumbnail in progress
    goes on in its thread, and is cached for the next request."""
    try:
        async with asyncio.timeout(TIME_LIMIT_S):
            yield
    except TimeoutError as e:
        raise NotReady(
            Message(
                "picture_too_slow",
                "{picture} took longer than {seconds} seconds",
                picture=url_for_log(src),
                seconds=TIME_LIMIT_S,
            )
        ) from e


@contextlib.contextmanager
def _saying_what_is_wrong(src: str) -> Generator[None, None, None]:
    """Raise Invalid for a picture that can't be decoded, and NotFound for one
    that was deleted since it was looked up."""
    try:
        yield
    except FileNotFoundError:
        raise NotFound("Asset", src) from None
    except AnimationTooLarge:
        raise Invalid(
            Message(
                "picture_has_too_many_frames",
                "The picture has too many frames, or frames that are too large",
            )
        ) from None
    except TooManyScans as e:
        raise Invalid(e.told) from None
    except _BROKEN_PICTURE as e:
        shown = url_for_log(src)
        _LOGGER.warning("Can't read %s: %s", shown, error_for_log(e))
        raise Invalid(_NOT_DECODED(picture=shown)) from e


async def picture(ledfx: "LedFxCore", src: str) -> PictureFile:
    """The picture as it is stored."""
    async with _time_limit(src):
        path = await _find(ledfx, src)
        with _saying_what_is_wrong(src):
            return await asyncio.to_thread(_stored_picture, path)


async def thumbnail(
    ledfx: "LedFxCore", src: str, options: ThumbnailOptions
) -> PictureFile:
    """A thumbnail of the picture: the cached one, or a new one."""
    cache_url = src if is_url(src) else assets.thumbnail_key(src)
    cache = get_image_cache()
    async with _time_limit(src):
        path = await _find(ledfx, src)
        if cache is not None:
            cached = await asyncio.to_thread(
                read_cached_thumbnail, cache, cache_url, options
            )
            if cached is not None:
                return cached
        with _saying_what_is_wrong(src):
            return await ledfx.asset_work.decode(
                make_and_cache_thumbnail, path, options, cache, cache_url, replace=False
            )


async def frames(
    ledfx: "LedFxCore", src: str, *, size_px: int, max_frames: int
) -> Frames:
    """The first frames of the picture, none larger than size_px."""
    async with _time_limit(src):
        path = await _find(ledfx, src)
        with _saying_what_is_wrong(src):
            return await ledfx.asset_work.decode(
                _small_frames, path, size_px, max_frames
            )


async def gradients(ledfx: "LedFxCore", src: str) -> PictureGradients:
    """The gradients made of the picture's colors. They are kept, so they are
    worked out once for each picture."""
    async with _time_limit(src):
        path = await _find(ledfx, src)
        with _saying_what_is_wrong(src):
            found = await ledfx.asset_work.decode(
                _gradients, ledfx.config_dir, src, path
            )
            if found["metadata"]["pattern"] == "fallback":  # it can't be decoded
                await ledfx.asset_work.decode(_refuse_slow_picture, path)
                raise Invalid(_NOT_DECODED(picture=url_for_log(src)))
    return found


async def download(url: str) -> CachedImage:
    """Download the picture of a URL into the cache, in place of the one that is
    there, and drop the thumbnails made from that. If the download fails they all
    stay."""
    async with _time_limit(url):
        return await asyncio.to_thread(_download, url)


async def asset_usage(ledfx: "LedFxCore", path: str) -> UsedBy:
    """What shows one of the user's pictures: an effect, or a scene or a playlist
    that has it as its image."""
    _check_is_picture(assets.listed_path(path))
    await asyncio.to_thread(assets.find_user_asset, ledfx.config_dir, path)

    def is_it(src: object) -> bool:
        return isinstance(src, str) and assets.is_same_asset(
            ledfx.config_dir, src, path
        )

    def shows_it(effect_type: str, settings: Mapping[str, object]) -> bool:
        if not ledfx.effects.knows(effect_type):
            return False
        model = ledfx.effects.get_class(effect_type).config_model()
        return any(is_it(settings.get(name)) for name in picture_settings(model))

    in_effects = ledfx.scenes.using(shows_it)
    return UsedBy(
        virtuals=ledfx.virtuals.using(shows_it),
        scenes={
            scene_id: scene.name
            for scene_id, scene in ledfx.config.scenes.items()
            if scene_id in in_effects or is_it(picture_of(scene.scene_image))
        },
        presets=ledfx.presets.using(shows_it),
        effects=ledfx.saved_effects.drawing_picture(is_it),
        playlists={
            playlist_id: playlist.name
            for playlist_id, playlist in ledfx.config.playlists.items()
            if is_it(picture_of(playlist.image))
        },
    )


async def delete_asset(ledfx: "LedFxCore", path: str) -> None:
    """Delete one of the user's pictures. When v1's list holds the metadata cache
    for longer than the time limit, nothing is deleted."""
    _check_is_picture(assets.listed_path(path))
    async with _time_limit(path):
        await ledfx.asset_work.metadata.acquire()
    try:
        await asyncio.to_thread(assets.remove_asset, ledfx.config_dir, path)
    finally:
        ledfx.asset_work.metadata.release()
    ledfx.assets.say_changed(path, "removed")


def image_cache() -> ImageCache:
    cache = get_image_cache()
    if cache is None:
        raise Unavailable(
            "The image cache",
            told=Message(
                "picture_copies_not_available",
                "LedFx can't use its copies of pictures from the web right now.",
            ),
        )
    return cache


async def _find(ledfx: "LedFxCore", src: str) -> str:
    path = await asyncio.to_thread(find_picture, ledfx.config_dir, src)
    _check_is_picture(path)
    return path


def _check_is_picture(path: str) -> None:
    """Raise Invalid for another file that is in the user's folder."""
    assets.check_picture_name(path)


def _stored_picture(path: str) -> PictureFile:
    """The type is that of the picture itself: the name of a cached one comes
    from what its server said."""
    data = assets.read_picture(path)
    content_type = picture_content_type(path)
    with contextlib.suppress(*_BROKEN_PICTURE), Image.open(data) as image:
        content_type = CONTENT_TYPES.get(image.format or "", content_type)
    return PictureFile(data.getvalue(), content_type)


def _small_frames(path: str, size_px: int, max_frames: int) -> Frames:
    with Image.open(assets.read_picture(path)) as image:
        refuse_too_many_scans(image)
        if not validate_pil_image(image):
            raise AnimationTooLarge
        jpegs = itertools.islice(jpeg_frames(image, size_px), max_frames)
        return Frames(
            getattr(image, "n_frames", 1),
            [pybase64.b64encode_as_string(jpeg) for jpeg in jpegs],
        )


def _gradients(config_dir: str, src: str, path: str) -> PictureGradients:
    if not is_url(src):
        return assets.asset_gradients(config_dir, src)
    cached = _cache_entry(image_cache(), src)
    if cached is not None and cached["gradients"]:
        return cached["gradients"]
    return extract_gradient_metadata(assets.read_picture(path))


def _refuse_slow_picture(path: str) -> None:
    """Raise TooManyScans if that is why the picture has no colors."""
    with Image.open(assets.read_picture(path)) as image:
        refuse_too_many_scans(image)


def _download(url: str) -> CachedImage:
    cache = image_cache()
    download_into_cache(url, timeout=TIME_LIMIT_S).close()
    # Under this lock, make_and_cache_thumbnail() stores no more thumbnails of
    # the old picture.
    with assets.asset_files_lock:
        cache.delete_all_for_url(url, thumbnails_only=True)
    entry = _cache_entry(cache, url)
    if entry is None:  # dropped at once to keep the cache within its limits
        raise NotReady(PICTURE_NOT_STORED(address=url_for_log(url)))
    return entry


def _cache_entry(cache: ImageCache, url: str) -> CachedImage | None:
    """What the cache knows of the picture of a URL."""
    entries = cache.get_stats()["entries"]
    return next((entry for entry in entries if entry["url"] == url), None)


def read_cached_thumbnail(
    cache: ImageCache, cache_url: str, options: ThumbnailOptions
) -> PictureFile | None:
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
    return PictureFile(
        data, "image/webp" if cached_path.endswith(".webp") else "image/png"
    )


def make_and_cache_thumbnail(
    path: str,
    options: ThumbnailOptions,
    cache: ImageCache | None,
    cache_url: str,
    *,
    replace: bool,
) -> PictureFile:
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


def _make_thumbnail(picture: io.BytesIO, options: ThumbnailOptions) -> PictureFile:
    """An animated WebP of an animated picture, unless animated is False, and
    a PNG of the (first) frame otherwise. Raises AnimationTooLarge or
    TooManyScans."""
    with Image.open(picture) as img:
        refuse_too_many_scans(img)
        n_frames = getattr(img, "n_frames", 1)
        if getattr(img, "is_animated", False) and n_frames > 1:
            if options.animated:
                return _make_animated_thumbnail(img, n_frames, options)
            img.seek(0)  # Get first frame

        is_plain = img.mode in ("RGB", "L") and not img.has_transparency_data
        frame = img if is_plain else on_black(img)
        buffer = io.BytesIO()
        _shrink(frame, options).save(buffer, format="PNG", optimize=True)
        return PictureFile(buffer.getvalue(), "image/png")


def _make_animated_thumbnail(
    img: Image.Image, n_frames: int, options: ThumbnailOptions
) -> PictureFile:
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
    return PictureFile(buffer.getvalue(), "image/webp")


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


def jpeg_frames(image: Image.Image, max_size_px: int | None = None) -> Iterator[bytes]:
    """Each frame of a picture as a JPEG, which loses a bit but is much
    smaller. A frame that is larger than max_size_px is made smaller."""
    for frame in ImageSequence.Iterator(image):
        jpeg = on_black(frame)
        if max_size_px is not None:
            jpeg.thumbnail((max_size_px, max_size_px), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        jpeg.save(buffer, format="JPEG")
        yield buffer.getvalue()
