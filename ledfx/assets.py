"""
Secure asset storage system for LedFx.

This module provides helper functions for storing, listing, and managing
image assets within the LedFx configuration directory. All assets are stored
under `.ledfx/assets/` with strict security controls:

- Path traversal protection (no ../, symlinks, or absolute paths)
- File type validation (extension, MIME type, and PIL format checks)
- Size limits enforcement (default 10MB max)
- Atomic write operations via temporary files
- Safe path normalization and resolution

Supported image formats: png, jpg, jpeg, webp, gif, bmp, tiff, tif, ico
"""

import asyncio
import contextlib
import errno
import functools
import io
import itertools
import json
import logging
import os
import posixpath
import re
import tempfile
import threading
from collections.abc import Callable, Generator, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal, NamedTuple, ParamSpec, TypedDict, TypeVar
from uuid import uuid4

from PIL import ExifTags, Image, ImageOps, UnidentifiedImageError
from PIL.JpegImagePlugin import JpegImageFile, get_sampling

from ledfx.consts import LEDFX_ASSETS_PATH
from ledfx.errors import Invalid, LedFxError, NotFound
from ledfx.events import Resource, ResourceChange, ResourceChangedEvent
from ledfx.fsutil import fsync_directory
from ledfx.loop_thread import assert_loop_thread
from ledfx.messages import Message, Sentence, Told
from ledfx.utilities.gradient_extraction import (
    PictureGradients,
    extract_gradient_metadata,
)
from ledfx.utilities.image_utils import get_image_metadata
from ledfx.utilities.security_utils import (
    ALLOWED_IMAGE_EXTENSIONS,
    ALLOWED_PIL_FORMATS,
    MAX_IMAGE_PIXELS,
    MAX_IMAGE_SIZE_BYTES,
    TooManyScans,
    refuse_too_many_scans,
    resolve_safe_path_in_directory,
    validate_pil_image,
)
from ledfx.utils import builtin_src, get_image_cache

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# Asset storage configuration
ASSETS_DIRECTORY = "assets"  # Directory name under .ledfx/

# LedFx's own pictures: their folder, and what their address starts with
BUILTIN_ASSETS_DIRECTORY = os.path.join(LEDFX_ASSETS_PATH, "gifs")
BUILTIN_PREFIX = "builtin://"
# What people call them, by path in that folder
BUILTIN_NAMES = {
    "dancer.webp": "Dancer",
    "disc.webp": "Spinning disc",
    "fireworks.webp": "Fireworks",
    "flame.webp": "Flame",
    "heart.webp": "Beating heart",
    "moonrise.webp": "Rising moon",
    "rain.webp": "Rain on water",
    "test-pattern.png": "Test pattern",
    "waves.webp": "Rolling waves",
}
# Those that LedFx had until 3.0.0rc1, and the one that shows in place of each. A
# setting keeps the old name, so that an older LedFx finds its picture again.
_REPLACED_BUILTINS = {
    "TVTestPattern.png": "test-pattern.png",
    "blade.webp": "disc.webp",
    "bruces1.gif": "dancer.webp",
    "bumble.gif": "dancer.webp",
    "caddy.gif": "dancer.webp",
    "cat-space.gif": "waves.webp",
    "catfixed.gif": "heart.webp",
    "dancing.gif": "dancer.webp",
    "moonman.gif": "moonrise.webp",
    "phoebe.gif": "dancer.webp",
    "pixelart/akemi_resized.gif": "dancer.webp",
    "pixelart/chicken.gif": "rain.webp",
    "pixelart/dj_bird.gif": "disc.webp",
    "pixelart/fireworks.gif": "fireworks.webp",
    "pixelart/moon_rainbow.gif": "moonrise.webp",
    "saturday.webp": "fireworks.webp",
    "skull.gif": "flame.webp",
    "snoopy.gif": "dancer.webp",
    "sponge.gif": "waves.webp",
    "zilla1.gif": "flame.webp",
}

# Maximum file size for uploaded assets (10MB default)
# Accounts for animated GIFs and WebP which can be larger
PICTURE_FILE_TOO_LARGE = Sentence(
    "picture_file_too_large", "This picture is larger than {most_mb} MB."
)
DEFAULT_MAX_ASSET_SIZE_BYTES = MAX_IMAGE_SIZE_BYTES

# Asset metadata cache filename (hidden file in assets directory)
# Stores extracted image metadata (gradients, etc.) to avoid re-processing
ASSET_METADATA_CACHE_FILE = ".asset_metadata_cache.json"

# What a camera notes (EXIF orientation) about a photo that has to be turned or
# mirrored. 1 is upright.
_TURNED = range(2, 9)

# The private file an asset is written to before it gets its name
STAGED_PREFIX = ".asset_"
STAGED_SUFFIX = ".tmp"

# Where LedFx keeps the cover of the track that plays, with the ending of its type
NOW_PLAYING_FOLDER = "now_playing"
NOW_PLAYING_COVER = "now_playing"

# Files to ignore when listing assets
IGNORED_FILES = {
    ".DS_Store",
    "Thumbs.db",
    "desktop.ini",
    ASSET_METADATA_CACHE_FILE,
}


# What the system says when a path can't be that of a file: a name that is too
# long or has a character it doesn't take, the path of a folder, or one in a file
_NO_FILE_NAME = {
    errno.ENAMETOOLONG,
    errno.EINVAL,
    errno.EISDIR,
    errno.ENOTDIR,
    errno.EEXIST,
}

# What Windows reads as something else than a file in a folder: "a.png:s.png" is a
# part of a.png, "C:x.png" is on another drive, "CON.png" is the console, and a dot
# or a space at the end of a name is dropped.
_OTHER_NAME_ON_WINDOWS = re.compile(
    r"""  .*:.*
        | .*[. ]
        | (con|prn|aux|nul|conin\$|conout\$|(com|lpt)[1-9¹²³])[ ]*(\..*)?
    """,
    re.IGNORECASE | re.VERBOSE | re.DOTALL,
)

# How the name of a file ends, by what Pillow calls its format. The first is the
# usual one.
_ENDINGS = {
    "JPEG": ("jpg", "jpeg"),
    "PNG": ("png",),
    "WEBP": ("webp",),
    "GIF": ("gif",),
}

# This work runs in executor threads (asyncio.to_thread), several at a time.
#
# Held while a user's asset is read into memory, written or removed, or a folder
# made or removed: Windows refuses to replace or remove a file that is open. Hold
# it for that alone, not while a picture is decoded.
asset_files_lock = threading.Lock()
# Held while a metadata cache file is read and written back. A listing holds it
# while it extracts gradients, which can take seconds, so a second listing
# finds them done. Never take it on the event loop.
_metadata_cache_lock = threading.Lock()

_P = ParamSpec("_P")
_R = TypeVar("_R")


class AssetWork:
    """Decodes pictures, song covers too, off the loop. The core has one
    (core.asset_work), and a new one after an in-place restart: a lock
    belongs to the loop that first waits for it."""

    # A decoded picture can take 100 MB, and a thread keeps much of that for
    # its next one. So two threads of its own do this, not all the executor's,
    # which config writes and device lookups need meanwhile.
    THREADS = 2

    def __init__(self) -> None:
        self._threads = ThreadPoolExecutor(
            max_workers=self.THREADS, thread_name_prefix="Pictures"
        )
        # Hold it for work that takes _metadata_cache_lock (a list, a delete):
        # the others wait here, and not in a thread.
        self.metadata = asyncio.Lock()

    def decode(
        self, work: Callable[_P, _R], *args: _P.args, **kwargs: _P.kwargs
    ) -> asyncio.Future[_R]:
        """Run work, which decodes pictures, on one of the two threads. Loop only."""
        return asyncio.get_running_loop().run_in_executor(
            self._threads, functools.partial(work, *args, **kwargs)
        )

    def shut_down(self) -> None:
        """Wait until the work in progress has ended. Blocks: not on the loop."""
        self._threads.shutdown()


def _with_metadata_cache(work: Callable[_P, _R]) -> Callable[_P, _R]:
    """Run work with _metadata_cache_lock held."""

    @functools.wraps(work)
    def with_lock(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        with _metadata_cache_lock:
            return work(*args, **kwargs)

    return with_lock


def read_picture(path: str) -> io.BytesIO:
    """The picture's file, read into memory: decoding it can take seconds, and
    an upload or a delete doesn't have to wait for that."""
    with asset_files_lock:
        return _read_file(path)


def _read_file(path: str) -> io.BytesIO:
    with open(path, "rb") as f:
        return io.BytesIO(f.read())


def get_assets_directory(config_dir: str) -> str:
    """
    Get the absolute path to the assets directory.

    Args:
        config_dir: LedFx configuration directory path

    Returns:
        Absolute path to the assets directory
    """
    return os.path.join(os.path.abspath(config_dir), ASSETS_DIRECTORY)


def ensure_assets_directory(config_dir: str) -> None:
    """
    Ensure the assets directory exists, creating it if necessary.

    Args:
        config_dir: LedFx configuration directory path

    Raises:
        OSError: If unable to create the assets directory
    """
    assets_dir = get_assets_directory(config_dir)

    if not os.path.exists(assets_dir):
        try:
            os.makedirs(assets_dir, exist_ok=True)
            _LOGGER.info("Created assets directory: %s", assets_dir)
        except OSError as e:
            _LOGGER.warning("Failed to create assets directory: %s", e)
            raise


def _load_asset_metadata_cache(assets_dir: str) -> dict:
    """
    Load asset metadata cache from disk.

    Args:
        assets_dir: Path to assets directory

    Returns:
        Dictionary mapping relative paths to cached metadata
        (e.g., {gradients, version}: see _file_version())
    """
    cache_path = os.path.join(assets_dir, ASSET_METADATA_CACHE_FILE)

    if not os.path.exists(cache_path):
        return {}

    try:
        with open(cache_path, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Failed to load asset metadata cache: %s", e)
        return {}


def _save_asset_metadata_cache(assets_dir: str, cache: dict) -> None:
    """
    Save asset metadata cache to disk.

    Args:
        assets_dir: Path to assets directory
        cache: Dictionary mapping relative paths to cached metadata
    """
    cache_path = os.path.join(assets_dir, ASSET_METADATA_CACHE_FILE)

    try:
        # Ensure directory exists before writing cache file
        os.makedirs(assets_dir, exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(cache, f, indent=2)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Failed to save asset metadata cache: %s", e)


def resolve_safe_asset_path(
    config_dir: str, relative_path: str, create_dirs: bool = False
) -> tuple[bool, str | None, str | None]:
    """
    Resolve and validate an asset path, ensuring it stays within the assets directory.

    This function provides critical security protection against:
    - Path traversal attacks (../, ..\\ etc.)
    - Absolute path usage
    - Symlink escape
    - Paths resolving outside the assets directory

    Args:
        config_dir: LedFx configuration directory path
        relative_path: User-provided relative path to the asset
        create_dirs: If True, create parent directories if they don't exist

    Returns:
        tuple: (is_valid, absolute_path, error_message)
            - is_valid: True if path is safe and valid
            - absolute_path: Resolved absolute path within assets directory (None if invalid)
            - error_message: Description of validation failure (None if valid)
    """
    assets_root = get_assets_directory(config_dir)
    return resolve_safe_path_in_directory(
        assets_root, relative_path, create_dirs, "assets"
    )


def validate_asset_extension(file_path: str) -> tuple[bool, str | None]:
    """
    Validate that the file has an allowed image extension for asset storage.

    Args:
        file_path: Path to validate (can be relative or absolute)

    Returns:
        tuple: (is_valid, error_message)
            - is_valid: True if extension is allowed
            - error_message: Description of validation failure (None if valid)
    """
    _, ext = os.path.splitext(file_path)
    ext_lower = ext.lower()

    if ext_lower not in ALLOWED_IMAGE_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_IMAGE_EXTENSIONS))
        return (
            False,
            f"File extension '{ext}' not allowed. Allowed: {allowed}",
        )

    return True, None


# What is wrong is in the text for v1: who gets here has no use for it.
_PATH_NOT_ALLOWED = Message(
    "picture_path_not_allowed",
    "LedFx can't use this path. It must lead to a place inside the pictures folder.",
)


def check_picture_name(file_path: str, *, loc: tuple[str | int, ...] = ()) -> None:
    """Raise Invalid for a file whose ending isn't one of a picture."""
    is_valid, error = validate_asset_extension(file_path)
    if is_valid:
        return
    _, ending = os.path.splitext(file_path)
    if ending:
        refusal = Message(
            "picture_ending_not_supported",
            "LedFx doesn't accept {ending} files. Save the picture as a PNG or JPEG.",
            ending=ending,
        )
    else:
        refusal = Message(
            "picture_ending_missing",
            "A picture's file name needs an extension, such as .png.",
        )
    raise Invalid(refusal, loc=loc, with_ids=error)


def validate_asset_content(
    data: bytes, file_path: str
) -> tuple[bool, str | None, Image.Image | None]:
    """
    Validate that the file content is a real image using Pillow.

    This prevents attacks where non-image files are renamed with image extensions.
    Validates:
    - File can be opened by Pillow
    - File format matches allowed formats
    - The ending is one of a picture
    - Image dimensions are within safe limits
    - Extension matches PIL format

    Args:
        data: Binary image data to validate
        file_path: File path (for extension cross-check and logging)

    Returns:
        tuple: (is_valid, error_message, image)
            - is_valid: True if content is a valid image
            - error_message: Description of validation failure (None if valid)
            - image: Opened PIL Image object (None if invalid)
    """
    try:
        # Try to open with Pillow
        image = Image.open(io.BytesIO(data))

        # Validate using existing utility function
        # This checks format, dimensions, and other PIL-level validations
        if not validate_pil_image(image):
            return (
                False,
                "Image validation failed (invalid format or dimensions)",
                None,
            )

        is_valid, error = validate_asset_extension(file_path)
        if not is_valid:
            return False, error, None

        # Cross-check extension matches PIL format
        _, ext = os.path.splitext(file_path)
        ext_lower = ext.lower().lstrip(".")

        pil_format = image.format
        if pil_format:
            expected_exts = _ENDINGS.get(pil_format.upper(), ())
            if expected_exts and ext_lower not in expected_exts:
                return (
                    False,
                    f"Extension mismatch: file has .{ext_lower} but contains {pil_format} data",
                    None,
                )

        return True, None, image

    except UnidentifiedImageError:  # its text names a Python object
        _LOGGER.warning("Image validation failed for %s: no known format", file_path)
        return False, "Not a valid image file", None
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Image validation failed for %s: %s", file_path, e)
        return False, f"Not a valid image file: {e}", None


def _why_it_is_no_picture(data: bytes, file_path: str) -> Told:
    """What validate_asset_content() refused, and what helps, for people."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            format_ = image.format or ""
            pixels = image.width * image.height
            frames = getattr(image, "n_frames", 1)
            refuse_too_many_scans(image)
    except TooManyScans as e:
        return e.told
    except Image.DecompressionBombError:
        format_, pixels, frames = "", MAX_IMAGE_PIXELS + 1, 1
    except Exception:  # noqa: BLE001 - whatever Pillow makes of a broken file
        format_, pixels, frames = "", 0, 0
    if pixels > MAX_IMAGE_PIXELS:
        return Message(
            "picture_too_many_pixels",
            "This picture has too many pixels. LedFx accepts up to {width} × {height}, "
            "so make it smaller.",
            width=4096,
            height=MAX_IMAGE_PIXELS // 4096,
        )
    if format_ and format_ not in ALLOWED_PIL_FORMATS:
        return Message(
            "picture_format_not_supported",
            "LedFx doesn't accept {format} pictures. Save it as a PNG or JPEG.",
            format=format_,
        )
    _, ending = os.path.splitext(file_path)
    endings = _ENDINGS.get(format_)
    if endings and ending.lower().lstrip(".") not in endings:
        name = "WebP" if format_ == "WEBP" else format_
        return Message(
            "picture_ending_wrong",
            "This is a {format} file with the extension {ending}. Change its extension "
            "to {right_ending}.",
            format=name,
            ending=ending,
            right_ending=f".{endings[0]}",
        )
    if frames > 1:
        return Message(
            "animation_too_large",
            "This animation has too many frames, or frames that are too large. Make it "
            "shorter or smaller.",
        )
    return Message(
        "picture_not_readable",
        "LedFx can't read this file as a picture. It's either damaged or not a "
        "picture.",
    )


def validate_asset_size(
    data: bytes, max_size: int = DEFAULT_MAX_ASSET_SIZE_BYTES
) -> tuple[bool, str | None]:
    """
    Validate that the asset size is within the allowed limit.

    Args:
        data: Binary data to check
        max_size: Maximum allowed size in bytes

    Returns:
        tuple: (is_valid, error_message)
            - is_valid: True if size is acceptable
            - error_message: Description of validation failure (None if valid)
    """
    size = len(data)

    if size > max_size:
        max_mb = max_size / (1024 * 1024)
        actual_mb = size / (1024 * 1024)
        return (
            False,
            f"File too large: {actual_mb:.2f}MB (max {max_mb:.2f}MB)",
        )

    return True, None


def listed_path(path: str) -> str:
    """A path in an asset folder as the list shows it."""
    return posixpath.normpath(path.strip().replace("\\", "/"))


def is_same_asset(config_dir: str, src: str, path: str) -> bool:
    """Whether src, as a setting has it, is the user's picture at path. It can be
    the whole path of the file, in old configs, and a link to it."""
    folder = get_assets_directory(config_dir)

    def file_of(name: str) -> str:
        file = os.path.normpath(os.path.join(folder, listed_path(name)))
        # Only there: to ask for a link in a network path calls that computer.
        if file.startswith(folder + os.sep):
            file = os.path.realpath(file)
        return os.path.normcase(file)

    return file_of(src) == file_of(path)


def _plain_src(src: str) -> str:
    """src, with "builtin://…" for the file of one of LedFx's own in an old config. A
    user's picture can have been uploaded to a folder of that name."""
    return src if src.startswith("ledfx_assets/") else builtin_src(src)


def listed_src(src: str) -> str:
    """What find_asset() finds a picture by, as the list shows it."""
    src = _plain_src(src)
    if src.startswith(BUILTIN_PREFIX):
        return BUILTIN_PREFIX + _builtin_path(src.removeprefix(BUILTIN_PREFIX))
    return listed_path(src)


def _builtin_path(path: str) -> str:
    """The path of one of LedFx's own pictures as the list shows it, also for one
    that another has replaced."""
    path = listed_path(path)
    return _REPLACED_BUILTINS.get(path, path)


def replaced_by(path: str) -> list[str]:
    """The src of each older picture that the built-in one at path stands in for."""
    return [
        BUILTIN_PREFIX + old for old, new in _REPLACED_BUILTINS.items() if new == path
    ]


@dataclass(frozen=True)
class StagedAsset:
    """A checked asset in a private file beside its place, so publishing it is
    a rename on one file system. Neither the assets API nor a listing shows
    the private file."""

    private_path: str
    path: str
    relative_path: str
    allow_overwrite: bool = True

    def publish(self) -> str:
        """Put the asset in its place, or beside it when that is taken and may not
        be replaced. Returns where it is. Raises OSError."""
        with asset_files_lock:
            path = self.path if self.allow_overwrite else _free_path(self.path)
            # Windows says only "access denied" when it is asked to replace a
            # folder, as it does for a file that LedFx may not write.
            if os.path.isdir(path):
                raise IsADirectoryError(
                    errno.EISDIR, os.strerror(errno.EISDIR), self.relative_path
                )
            os.replace(self.private_path, path)
        if path == self.path:
            invalidate_thumbnails(self.relative_path)
        return path

    def discard(self) -> None:
        """Delete the private file, unless the asset was published."""
        try:
            os.remove(self.private_path)
        except FileNotFoundError:
            pass
        except OSError as exc:
            _LOGGER.warning("Failed to clean up %s: %s", self.private_path, exc)


def _free_path(path: str) -> str:
    """The path, or the first free one of "led (2).png", "led (3).png" and so on.
    Names that differ in capitals alone are the same: they are on Windows and macOS,
    where the folder may be copied to. Hold asset_files_lock."""
    folder, name = os.path.split(path)
    stem, extension = os.path.splitext(name)
    taken = {other.casefold() for other in os.listdir(folder)}
    for number in itertools.count(2):
        # The system may see more names as the same, such as two ways to write "ä"
        if name.casefold() not in taken and not os.path.lexists(path):
            break
        name = f"{stem} ({number}){extension}"
        path = os.path.join(folder, name)
    return path


def thumbnail_key(src: str) -> str:
    """What the image cache keeps the thumbnails of a user's or built-in picture
    under: its path as the list shows it, however a client spelt it."""
    return f"asset://{listed_src(src)}"


def invalidate_thumbnails(relative_path: str) -> None:
    """Drop the cached thumbnails of a picture that was replaced or removed."""
    cache = get_image_cache()
    if cache is None:
        return
    try:
        cache.delete_all_for_url(thumbnail_key(relative_path))
    except Exception as e:  # noqa: BLE001 - the asset itself is done
        _LOGGER.warning(
            "Failed to clear cached thumbnails for %s: %s", relative_path, e
        )


def _check_new_name(relative_path: str) -> None:
    """Raise Invalid for a path that would not come back as it was given, on this
    system or on one that the folder is copied to."""
    if "\0" in relative_path:
        raise Invalid(
            Message("picture_path_has_nul", "A NUL character is not allowed in a path"),
            loc=("body", "path"),
        )
    if "://" in relative_path:
        return  # an address, which resolve_safe_asset_path() refuses
    names = listed_path(relative_path).split("/")
    if names[-1].startswith(STAGED_PREFIX):
        raise Invalid(
            Message(
                "picture_name_reserved",
                "Names that start with {start} are reserved for LedFx's own files",
                start=STAGED_PREFIX,
            ),
            loc=("body", "path"),
        )
    for name in names:
        if name not in (".", "..") and _OTHER_NAME_ON_WINDOWS.fullmatch(name):
            raise Invalid(
                Message(
                    "picture_name_reserved_by_windows",
                    "This name isn't allowed because Windows reserves it: {name}",
                    name=name,
                ),
                loc=("body", "path"),
            )


def stage_asset(
    config_dir: str,
    relative_path: str,
    data: bytes,
    max_size: int = DEFAULT_MAX_ASSET_SIZE_BYTES,
    allow_overwrite: bool = False,
) -> StagedAsset:
    """Check a picture for the user's asset folder and write it to its private
    file, for the caller to publish or discard. Blocks on the disk.

    Raises:
        Invalid: for a path outside the folder, a name that LedFx or Windows
            uses for something else, a type LedFx doesn't take, and data that is
            too large or no picture of that type
        OSError: when it can't be written
    """
    _check_new_name(relative_path)
    ensure_assets_directory(config_dir)

    with asset_files_lock:  # it makes the folder, and a delete removes empty ones
        is_valid, absolute_path, error = resolve_safe_asset_path(
            config_dir, relative_path, create_dirs=True
        )
    if not is_valid or absolute_path is None:
        raise Invalid(
            _PATH_NOT_ALLOWED,
            loc=("body", "path"),
            with_ids=error or "Invalid path",
        )
    check_picture_name(absolute_path, loc=("body", "path"))
    is_valid, error = validate_asset_size(data, max_size)
    if not is_valid:
        raise Invalid(
            PICTURE_FILE_TOO_LARGE(most_mb=max_size // 1024**2),
            loc=("body", "file"),
            with_ids=error,
        )
    is_valid, error, image = validate_asset_content(data, absolute_path)
    if not is_valid:
        raise Invalid(
            _why_it_is_no_picture(data, absolute_path),
            loc=("body", "file"),
            with_ids=error,
        )
    if image:
        image.close()

    parent_dir = os.path.dirname(absolute_path)
    # A delete may have emptied and removed the folder since it was made.
    with asset_files_lock:
        os.makedirs(parent_dir, exist_ok=True)
        fd, private_path = tempfile.mkstemp(
            dir=parent_dir, prefix=STAGED_PREFIX, suffix=STAGED_SUFFIX
        )
    staged = StagedAsset(private_path, absolute_path, relative_path, allow_overwrite)
    try:
        with os.fdopen(fd, "wb") as private_file:
            private_file.write(data)
            private_file.flush()
            os.fsync(private_file.fileno())
    except OSError:
        staged.discard()
        raise
    return staged


def _has_to_be_turned(photo: Image.Image) -> bool:
    return photo.getexif().get(ExifTags.Base.Orientation) in _TURNED


def _upright(data: bytes, max_size: int) -> bytes:
    """A photo with its pixels turned the way it is to be shown. Cameras store it as
    the sensor saw it, with a note (EXIF) on how to turn it. A browser follows the
    note, but nothing in LedFx that draws, measures or shrinks a picture does.

    Phones also write JPEGs that hold more than the photo, such as its depth or what
    a bright screen adds (MPO). LedFx takes no such file, so this is the photo alone.

    What else the camera noted, such as the place, is not kept. Any other picture
    comes back as it is, and so does a photo that can't be read, or that would get
    larger than max_size, unless it is the first of several: that is refused.
    Pillow turns a TIFF itself, whenever it opens one.
    """
    try:
        photo = Image.open(io.BytesIO(data))
        has_several = photo.format == "MPO"
        if has_several:
            photo = JpegImageFile(io.BytesIO(data))  # reads the first one alone
        with photo:
            if (
                photo.format not in ("JPEG", "WEBP")
                or not (has_several or _has_to_be_turned(photo))
                or getattr(photo, "n_frames", 1) > 1
                or not validate_pil_image(photo)  # before it is decoded
            ):
                return data
            turned = io.BytesIO()
            upright = ImageOps.exif_transpose(photo)
            profile = photo.info.get("icc_profile")
            upright.info.clear()  # save() would write the comment again
            if isinstance(photo, JpegImageFile):
                # As much detail as it had, and so about the same size
                upright.save(
                    turned,
                    "JPEG",
                    qtables=photo.quantization,
                    subsampling=get_sampling(photo),
                    icc_profile=profile,
                )
            else:
                upright.save(turned, "WEBP", quality=95, icc_profile=profile)
    except UnidentifiedImageError:  # stage_asset() says so
        return data
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Can't read an uploaded photo to store it upright: %s", e)
        return data
    if turned.tell() > max_size and not has_several:
        return data
    return turned.getvalue()


class StoredAsset(NamedTuple):
    path: str  # absolute
    listed: "ListedAsset"


def store_asset(
    config_dir: str,
    relative_path: str,
    data: bytes,
    max_size: int = DEFAULT_MAX_ASSET_SIZE_BYTES,
    allow_overwrite: bool = False,
) -> StoredAsset:
    """Store a picture in the user's asset folder, a photo the right way up. When its
    name is taken and allow_overwrite is False, it gets another. Nobody reads half a picture, and the
    cached thumbnails of one that it replaces go. Raises as stage_asset() and
    publish() do."""
    data = _upright(data, max_size)
    try:
        staged = stage_asset(config_dir, relative_path, data, max_size, allow_overwrite)
        try:
            # Now, for another request may replace or delete it at once.
            listed = _describe_asset(staged.private_path, listed_path(relative_path))
            path = staged.publish()
        finally:
            staged.discard()
    except OSError as e:
        if e.errno not in _NO_FILE_NAME:
            raise
        raise Invalid(
            Message(
                "picture_name_not_storable",
                "LedFx can't save a picture with this name. Choose another one.",
            ),
            loc=("body", "path"),
            with_ids=f"Write failed: {e.strerror}",
        ) from e
    fsync_directory(os.path.dirname(path))  # persist the rename itself
    if path != staged.path:
        root = os.path.realpath(get_assets_directory(config_dir))
        listed = listed._replace(path=listed_path(os.path.relpath(path, root)))
        invalidate_thumbnails(listed.path)
    _LOGGER.info("Saved asset: %s (%s bytes)", listed.path, len(data))
    return StoredAsset(path, listed)


def v1_text(error: LedFxError) -> str:
    """How v1 says it."""
    if isinstance(error, NotFound):
        return f"{error.kind} not found: {error.id}"
    return str(error)


def withdraw_asset(config_dir: str, relative_path: str) -> StagedAsset | None:
    """Take an asset away: a rename to a private file, which the caller has to
    discard. The asset is out of reach from here on, and one saved in its place
    is safe from the discard. Returns None when there is no such asset. Raises
    OSError."""
    valid, path, _error = resolve_safe_asset_path(
        config_dir, relative_path, create_dirs=False
    )
    if not valid or path is None:
        return None
    private_path = os.path.join(
        os.path.dirname(path), f"{STAGED_PREFIX}{uuid4().hex}{STAGED_SUFFIX}"
    )
    try:
        with asset_files_lock:
            os.replace(path, private_path)
    except FileNotFoundError:
        return None
    return StagedAsset(private_path, path, relative_path)


def save_asset(
    config_dir: str,
    relative_path: str,
    data: bytes,
    max_size: int = DEFAULT_MAX_ASSET_SIZE_BYTES,
    allow_overwrite: bool = False,
) -> tuple[bool, str | None, str | None]:
    """store_asset(), answered as v1 does: (success, absolute path, error)."""
    try:
        stored = store_asset(config_dir, relative_path, data, max_size, allow_overwrite)
    except LedFxError as e:
        _LOGGER.warning("Did not save asset %s: %s", relative_path, e)
        return False, None, v1_text(e)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Failed to save asset %s: %s", relative_path, e)
        return False, None, f"Write failed: {e}"
    return True, stored.path, None


def remove_asset(config_dir: str, relative_path: str) -> None:
    """Delete a picture from the user's asset folder, and the folders it leaves
    empty. Raises Invalid for a path outside the folder or of a folder, NotFound
    when there is none, and OSError when it can't be deleted."""
    absolute_path = find_user_asset(config_dir, relative_path)
    try:
        with asset_files_lock:
            os.remove(absolute_path)
    except FileNotFoundError:  # another request deleted it since the check
        raise NotFound("Asset", relative_path) from None
    _LOGGER.info("Deleted asset: %s", relative_path)
    invalidate_thumbnails(relative_path)
    _forget_asset_metadata(config_dir, relative_path)
    _cleanup_empty_directories(config_dir, os.path.dirname(absolute_path))


def delete_asset(config_dir: str, relative_path: str) -> tuple[bool, str | None]:
    """remove_asset(), answered as v1 does: (success, error)."""
    try:
        remove_asset(config_dir, relative_path)
    except LedFxError as e:
        _LOGGER.warning("Did not delete asset %s: %s", relative_path, e)
        return False, v1_text(e)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Failed to delete asset %s: %s", relative_path, e)
        return False, f"Delete failed: {e}"
    return True, None


@_with_metadata_cache
def _forget_asset_metadata(config_dir: str, relative_path: str) -> None:
    """Drop a deleted asset's entry from the metadata cache."""
    assets_dir = get_assets_directory(config_dir)
    metadata_cache = _load_asset_metadata_cache(assets_dir)
    cache_key = listed_path(relative_path)
    if cache_key in metadata_cache:
        del metadata_cache[cache_key]
        _save_asset_metadata_cache(assets_dir, metadata_cache)


def _cleanup_empty_directories(config_dir: str, dir_path: str) -> None:
    """
    Remove empty directories up to (but not including) the assets root.

    This is a helper to keep the asset tree clean after deletions.

    Args:
        config_dir: LedFx configuration directory path
        dir_path: Directory to start cleanup from
    """
    assets_root = get_assets_directory(config_dir)

    current = dir_path
    while current and current != assets_root:
        try:
            with asset_files_lock:
                # Only remove if directory is empty
                if not os.path.isdir(current) or os.listdir(current):
                    # Not empty or not a directory, stop
                    break
                os.rmdir(current)
            _LOGGER.debug("Removed empty directory: %s", current)
            current = os.path.dirname(current)
        except Exception as e:  # noqa: BLE001
            _LOGGER.debug("Could not remove directory %s: %s", current, e)
            break


class ListedAsset(NamedTuple):
    """A picture in an asset folder. One that can't be read has no width, height
    and format."""

    path: str  # in the folder, with forward slashes
    size: int  # of the file, in bytes
    modified: str  # ISO 8601
    width: int
    height: int
    format: str | None
    n_frames: int
    is_animated: bool


class AssetWithColors(TypedDict):
    """A ListedAsset and its gradients, as v1 lists it."""

    path: str
    size: int
    modified: str
    width: int
    height: int
    format: str | None
    n_frames: int
    is_animated: bool
    gradients: PictureGradients | None


def _describe_asset(abs_path: str, path: str) -> ListedAsset:
    """Hold asset_files_lock, or an upload could replace the picture halfway."""
    stat_info = os.stat(abs_path)
    return ListedAsset(
        path, stat_info.st_size, _modified(stat_info), *get_image_metadata(abs_path)
    )


def _modified(stat_info: os.stat_result) -> str:
    """When the file was last written."""
    return datetime.fromtimestamp(stat_info.st_mtime, tz=UTC).isoformat()


def _file_version(path: str) -> str:
    """Changes when an upload replaces the picture. Its colors are kept with it:
    they are worked out once for each version of a file. Raises OSError.

    The time alone is not enough: two files written within one tick of the clock,
    16 ms on Windows, have the same. An upload is a new file, made while the old one
    is still there, so its number (st_ino) differs from that one's. A file that something else
    writes over, and gives its old time, counts as the same: v1 is pinned to that."""
    stat_info = os.stat(path)
    return f"{_modified(stat_info)} {stat_info.st_ino}"


def _picture_files(root_dir: str) -> Iterator[tuple[str, str]]:
    """The absolute path of every picture in a folder and the folders in it, and
    its path in the folder."""
    for root, _dirs, files in os.walk(root_dir):
        for filename in files:
            if filename in IGNORED_FILES:
                continue
            if filename.endswith(STAGED_SUFFIX) or filename.startswith(STAGED_PREFIX):
                continue
            abs_path = os.path.join(root, filename)
            path = os.path.relpath(abs_path, root_dir).replace("\\", "/")
            if os.path.splitext(filename)[1].lower() not in ALLOWED_IMAGE_EXTENSIONS:
                _LOGGER.debug("Skipping non-image file: %s", path)
                continue
            yield abs_path, path


@_with_metadata_cache
def _list_assets_from_directory(
    root_dir: str, log_prefix: str = "assets", cache_dir: str | None = None
) -> list[AssetWithColors]:
    """
    List all pictures in a folder, as v1 does: with their colors. Those of a
    new picture are worked out first.

    Args:
        root_dir: Root directory to scan for assets
        log_prefix: Prefix for log messages (e.g., "assets", "built-in assets")
        cache_dir: Optional directory for metadata cache. If None, uses root_dir.
                   Use this to store cache in config directory instead of assets directory.

    Returns:
        List of dicts, sorted by path: the fields of ListedAsset, and gradients
    """
    assets: list[AssetWithColors] = []
    cache_location = cache_dir if cache_dir is not None else root_dir
    metadata_cache = _load_asset_metadata_cache(cache_location)
    cache_updated = False

    try:
        for abs_path, rel_path in _picture_files(root_dir):
            try:
                cached_entry = metadata_cache.get(rel_path) or {}
                with asset_files_lock:
                    asset = _describe_asset(abs_path, rel_path)
                    version = _file_version(abs_path)
                    colors_are_known = cached_entry.get("version") == version
                    picture = None
                    if not colors_are_known:
                        try:
                            picture = _read_file(abs_path)
                        except OSError:
                            picture = io.BytesIO()  # listed as a broken one

                gradient_data = None
                if picture is None:
                    gradient_data = cached_entry.get("gradients")
                else:
                    try:
                        gradient_data = extract_gradient_metadata(picture)
                    except Exception as e:  # noqa: BLE001
                        _LOGGER.warning(
                            "Failed to extract gradients for %s %s: %s",
                            log_prefix,
                            rel_path,
                            e,
                            exc_info=False,
                        )
                    # A failure is cached too, so that not every list tries again
                    metadata_cache[rel_path] = {
                        "gradients": gradient_data,
                        "version": version,
                    }
                    cache_updated = True

                assets.append(
                    {
                        "path": asset.path,
                        "size": asset.size,
                        "modified": asset.modified,
                        "width": asset.width,
                        "height": asset.height,
                        "format": asset.format,
                        "n_frames": asset.n_frames,
                        "is_animated": asset.is_animated,
                        "gradients": gradient_data,
                    }
                )

            except Exception as e:  # noqa: BLE001 - the others are still listed
                _LOGGER.warning(
                    "Could not get metadata for %s %s: %s", log_prefix, rel_path, e
                )

        assets.sort(key=lambda x: x["path"])
        _LOGGER.debug("Listed %s %s with metadata", len(assets), log_prefix)
        if cache_updated:
            _save_asset_metadata_cache(cache_location, metadata_cache)

    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Error listing %s: %s", log_prefix, e)

    return assets


AssetSource = Literal["user", "builtin"]  # whose picture it is


class _AssetFolder(NamedTuple):
    pictures: str
    metadata_cache: str  # the folder of its metadata cache file


def _asset_folder(config_dir: str, source: AssetSource) -> _AssetFolder:
    if source == "user":
        folder = get_assets_directory(config_dir)
        return _AssetFolder(folder, folder)
    # LedFx may not write to where it is installed.
    return _AssetFolder(BUILTIN_ASSETS_DIRECTORY, os.path.join(config_dir, "cache"))


def is_now_playing_cover(path: str) -> bool:
    """Whether LedFx keeps the cover of the track that plays at this path in the
    user's folder. Windows and macOS don't tell capitals apart."""
    without_ending, _ = os.path.splitext(listed_path(path))
    return without_ending.casefold() == f"{NOW_PLAYING_FOLDER}/{NOW_PLAYING_COVER}"


def describe_assets(config_dir: str, source: AssetSource) -> list[ListedAsset]:
    """The pictures of a source, sorted by path. The cover of the track that plays
    is not one of the user's."""
    described = []
    for abs_path, path in _picture_files(_asset_folder(config_dir, source).pictures):
        if source == "user" and is_now_playing_cover(path):
            continue
        try:
            with asset_files_lock:
                described.append(_describe_asset(abs_path, path))
        except OSError as e:  # deleted meanwhile, say
            _LOGGER.warning("Could not list asset %s: %s", path, e)
    return sorted(described, key=lambda asset: asset.path)


def asset_gradients(config_dir: str, src: str) -> PictureGradients:
    """The colors of a picture that find_asset() finds: those that v1's list
    keeps, or worked out now, and then kept for both."""
    absolute_path = find_asset(config_dir, src)
    path = listed_src(src)
    source: AssetSource = "builtin" if path.startswith(BUILTIN_PREFIX) else "user"
    cache_dir = _asset_folder(config_dir, source).metadata_cache
    cache_key = path.removeprefix(BUILTIN_PREFIX)
    with asset_files_lock:
        version = _file_version(absolute_path)
        picture = _read_file(absolute_path)

    with _metadata_cache_unless_busy() as may_use_cache:
        if may_use_cache:
            entry = _load_asset_metadata_cache(cache_dir).get(cache_key) or {}
            known = entry.get("gradients")
            if known and entry.get("version") == version:
                return known

    gradients = extract_gradient_metadata(picture)
    with _metadata_cache_unless_busy() as may_use_cache:
        if may_use_cache:
            cache = _load_asset_metadata_cache(cache_dir)
            cache[cache_key] = {"gradients": gradients, "version": version}
            _save_asset_metadata_cache(cache_dir, cache)
    return gradients


@contextlib.contextmanager
def _metadata_cache_unless_busy() -> Generator[bool, None, None]:
    """Hold _metadata_cache_lock, or give False after a second: v1's list holds
    it for as long as it works out the colors of new pictures."""
    held = _metadata_cache_lock.acquire(timeout=1)
    try:
        yield held
    finally:
        if held:
            _metadata_cache_lock.release()


def list_assets(config_dir: str) -> list[AssetWithColors]:
    """The user's pictures, as v1 lists them."""
    return _list_assets_from_directory(get_assets_directory(config_dir), "assets")


def list_builtin_assets(config_dir: str) -> list[AssetWithColors]:
    """LedFx's own pictures, as v1 lists them."""
    folder = _asset_folder(config_dir, "builtin")
    return _list_assets_from_directory(
        folder.pictures, "built-in assets", cache_dir=folder.metadata_cache
    )


def find_user_asset(config_dir: str, relative_path: str) -> str:
    """The absolute path of a picture in the user's asset folder. Raises Invalid
    for a path outside the folder or of a folder, NotFound when there is none."""
    return _find_file("Asset", get_assets_directory(config_dir), relative_path)


def find_builtin_asset(relative_path: str) -> str:
    """The absolute path of one of LedFx's own pictures, or of the one that has
    replaced it. Raises as find_user_asset() does."""
    path = _REPLACED_BUILTINS.get(listed_path(relative_path), relative_path)
    return _find_file("Built-in asset", BUILTIN_ASSETS_DIRECTORY, path)


def find_asset(config_dir: str, src: str) -> str:
    """The absolute path of a picture of the user's ("backgrounds/galaxy.jpg")
    or of LedFx's own ("builtin://flame.webp"). Raises as
    find_user_asset() does."""
    src = _plain_src(src)
    if src.startswith(BUILTIN_PREFIX):
        return find_builtin_asset(src.removeprefix(BUILTIN_PREFIX))
    return find_user_asset(config_dir, src)


def _find_file(kind: str, root: str, relative_path: str) -> str:
    is_valid, absolute_path, error = resolve_safe_path_in_directory(
        root,
        relative_path,
        create_dirs=False,
        directory_name="assets" if kind == "Asset" else "built-in assets",
    )
    if not is_valid or absolute_path is None:
        raise Invalid(_PATH_NOT_ALLOWED, with_ids=error or "Invalid path")
    if not os.path.exists(absolute_path):
        raise NotFound(kind, relative_path)
    if not os.path.isfile(absolute_path):
        raise Invalid(
            Message(
                "picture_path_not_a_file",
                "Not a file: {path}",
                path=relative_path,
            )
        )
    return absolute_path


class Assets:
    """The user's images: LedFx's asset folder. A change goes through here, so
    that open pages hear of it."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx

    async def save(self, path: str, data: bytes) -> tuple[bool, str | None, str | None]:
        """save_asset() in LedFx's folder, off the loop. As in v1, it replaces the
        picture that has this path."""
        saved = await self._ledfx.asset_work.decode(  # it may have to turn a photo
            save_asset, self._ledfx.config_dir, path, data, allow_overwrite=True
        )
        if saved[0]:
            self.say_changed(path)
        return saved

    async def store(
        self, path: str, data: bytes, *, allow_overwrite: bool = False
    ) -> ListedAsset:
        """store_asset() in LedFx's folder, off the loop. Returns the picture as
        the list shows it. Raises Invalid for the place of the cover of the track
        that plays, too: LedFx replaces and deletes what is there."""
        if is_now_playing_cover(path):
            raise Invalid(
                Message(
                    "picture_path_reserved",
                    "This path is reserved for the cover of the track that's playing",
                ),
                loc=("body", "path"),
            )
        stored = await self._ledfx.asset_work.decode(  # it may have to turn a photo
            store_asset,
            self._ledfx.config_dir,
            path,
            data,
            allow_overwrite=allow_overwrite,
        )
        self.say_changed(stored.listed.path)
        return stored.listed

    async def delete(self, path: str) -> tuple[bool, str | None]:
        """delete_asset() in LedFx's folder, off the loop."""
        async with self._ledfx.asset_work.metadata:
            deleted = await asyncio.to_thread(
                delete_asset, self._ledfx.config_dir, path
            )
        if deleted[0]:
            self.say_changed(path, "removed")
        return deleted

    def say_changed(self, path: str, change: ResourceChange = "changed") -> None:
        """Tell the pages. For who changed the image without this class."""
        assert_loop_thread(self._ledfx.loop)
        self._ledfx.events.fire_event(
            ResourceChangedEvent(Resource.ASSET, listed_path(path), change)
        )
