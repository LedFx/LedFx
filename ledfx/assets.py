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
import functools
import io
import json
import logging
import mimetypes
import os
import posixpath
import tempfile
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, ParamSpec, TypeVar
from uuid import uuid4

from PIL import Image

from ledfx.consts import LEDFX_ASSETS_PATH
from ledfx.events import Resource, ResourceChange, ResourceChangedEvent
from ledfx.fsutil import fsync_directory
from ledfx.loop_thread import assert_loop_thread
from ledfx.utilities.gradient_extraction import extract_gradient_metadata
from ledfx.utilities.image_utils import get_image_metadata
from ledfx.utilities.security_utils import (
    ALLOWED_IMAGE_EXTENSIONS,
    ALLOWED_MIME_TYPES,
    resolve_safe_path_in_directory,
    validate_pil_image,
)
from ledfx.utils import get_image_cache

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# Asset storage configuration
ASSETS_DIRECTORY = "assets"  # Directory name under .ledfx/

# Maximum file size for uploaded assets (10MB default)
# Accounts for animated GIFs and WebP which can be larger
DEFAULT_MAX_ASSET_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB

# Asset metadata cache filename (hidden file in assets directory)
# Stores extracted image metadata (gradients, etc.) to avoid re-processing
ASSET_METADATA_CACHE_FILE = ".asset_metadata_cache.json"

# The private file an asset is written to before it gets its name
STAGED_PREFIX = ".asset_"
STAGED_SUFFIX = ".tmp"

# Files to ignore when listing assets
IGNORED_FILES = {
    ".DS_Store",
    "Thumbs.db",
    "desktop.ini",
    ASSET_METADATA_CACHE_FILE,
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
    """Decodes pictures for the asset routes, off the loop. The core has one
    (core.asset_work), and a new one after an in-place restart: a lock
    belongs to the loop that first waits for it."""

    # A decoded picture can take 100 MB, and a thread keeps much of that for
    # its next one. So two threads of its own do this, not all the executor's,
    # which config writes and device lookups need meanwhile.
    THREADS = 2

    def __init__(self) -> None:
        self._threads = ThreadPoolExecutor(
            max_workers=self.THREADS, thread_name_prefix="pictures"
        )
        # Hold it for work that takes _metadata_cache_lock (a list, a delete):
        # the others wait here, and not in a thread.
        self.metadata = asyncio.Lock()

    async def decode(
        self, work: Callable[_P, _R], *args: _P.args, **kwargs: _P.kwargs
    ) -> _R:
        """Run work, which decodes pictures, on one of the two threads."""
        return await asyncio.get_running_loop().run_in_executor(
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
        (e.g., {gradients, modified_time, ...})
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


def validate_asset_content(
    data: bytes, file_path: str
) -> tuple[bool, str | None, Image.Image | None]:
    """
    Validate that the file content is a real image using Pillow.

    This prevents attacks where non-image files are renamed with image extensions.
    Validates:
    - File can be opened by Pillow
    - File format matches allowed formats
    - MIME type matches allowed types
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

        # Check MIME type
        mime_type, _ = mimetypes.guess_type(file_path)
        if mime_type and mime_type not in ALLOWED_MIME_TYPES:
            return (
                False,
                f"Invalid MIME type: {mime_type} (not in allowed list)",
                None,
            )

        # Cross-check extension matches PIL format
        _, ext = os.path.splitext(file_path)
        ext_lower = ext.lower().lstrip(".")

        pil_format = image.format
        if pil_format:
            # Normalize format names for comparison
            format_extensions = {
                "JPEG": {"jpg", "jpeg"},
                "PNG": {"png"},
                "WEBP": {"webp"},
                "GIF": {"gif"},
            }

            # Find matching format
            expected_exts = format_extensions.get(pil_format.upper(), set())
            if expected_exts and ext_lower not in expected_exts:
                return (
                    False,
                    f"Extension mismatch: file has .{ext_lower} but contains {pil_format} data",
                    None,
                )

        return True, None, image

    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Image validation failed for %s: %s", file_path, e)
        return False, f"Not a valid image file: {e}", None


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


class AssetRefused(Exception):
    """An asset that can't be saved; the message says why."""


@dataclass(frozen=True)
class StagedAsset:
    """A checked asset in a private file beside its place, so publishing it is
    a rename on one file system. Neither the assets API nor a listing shows
    the private file."""

    private_path: str
    path: str
    relative_path: str

    def publish(self) -> None:
        """Put the asset in its place, over any that is there. Raises OSError."""
        with asset_files_lock:
            os.replace(self.private_path, self.path)
        invalidate_thumbnails(self.relative_path)

    def discard(self) -> None:
        """Delete the private file, unless the asset was published."""
        try:
            os.remove(self.private_path)
        except FileNotFoundError:
            pass
        except OSError as exc:
            _LOGGER.warning("Failed to clean up %s: %s", self.private_path, exc)


def invalidate_thumbnails(relative_path: str) -> None:
    """Drop the cached thumbnails of the asset that was at this path before."""
    try:
        cache = get_image_cache()
        if cache:
            cache.delete_all_for_url(f"asset://{relative_path}")
    except Exception as exc:  # noqa: BLE001 - the asset is in its place already
        _LOGGER.warning(
            "Failed to clear cached thumbnails for %s: %s", relative_path, exc
        )


def stage_asset(
    config_dir: str,
    relative_path: str,
    data: bytes,
    max_size: int = DEFAULT_MAX_ASSET_SIZE_BYTES,
    allow_overwrite: bool = False,
) -> StagedAsset:
    """Check an asset as save_asset does and write it to its private file, for
    the caller to publish or discard. Raises AssetRefused. Blocks on the disk."""
    # Ensure assets directory exists
    try:
        ensure_assets_directory(config_dir)
    except OSError as e:
        raise AssetRefused(f"Assets directory error: {e}") from e

    # 1. Validate and resolve safe path
    with asset_files_lock:  # it makes the folder, and a delete removes empty ones
        is_valid, absolute_path, error = resolve_safe_asset_path(
            config_dir, relative_path, create_dirs=True
        )
    if not is_valid or absolute_path is None:
        _LOGGER.warning("Path validation failed: %s", error)
        raise AssetRefused(error)

    # 2. Validate file extension
    is_valid, error = validate_asset_extension(absolute_path)
    if not is_valid:
        _LOGGER.warning("Extension validation failed: %s", error)
        raise AssetRefused(error)

    # 3. Check for overwrite if not allowed
    if not allow_overwrite and os.path.exists(absolute_path):
        raise AssetRefused(
            f"File already exists: {relative_path} (overwrite not allowed)"
        )

    # 4. Validate file size
    is_valid, error = validate_asset_size(data, max_size)
    if not is_valid:
        _LOGGER.warning("Size validation failed: %s", error)
        raise AssetRefused(error)

    # 5. Validate content is a real image
    is_valid, error, image = validate_asset_content(data, absolute_path)
    if not is_valid:
        _LOGGER.warning("Content validation failed: %s", error)
        raise AssetRefused(error)

    # Image validated, can close it now
    if image:
        image.close()

    # 6. Write the private file
    parent_dir = os.path.dirname(absolute_path)
    private_path = None
    try:
        # A delete may have emptied and removed the folder since step 1.
        with asset_files_lock:
            os.makedirs(parent_dir, exist_ok=True)
            fd, private_path = tempfile.mkstemp(
                dir=parent_dir, prefix=STAGED_PREFIX, suffix=STAGED_SUFFIX
            )
        with os.fdopen(fd, "wb") as private_file:
            private_file.write(data)
            private_file.flush()
            os.fsync(private_file.fileno())
    except OSError as e:
        _LOGGER.warning("Failed to save asset %s: %s", relative_path, e)
        if private_path is not None:
            StagedAsset(private_path, absolute_path, relative_path).discard()
        raise AssetRefused(f"Write failed: {e}") from e
    return StagedAsset(private_path, absolute_path, relative_path)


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
    """
    Securely save an asset file with full validation and atomic write.

    This function performs comprehensive security checks:
    1. Path validation (no traversal, stays in assets directory)
    2. Extension validation (only allowed image types)
    3. Size validation (enforces max size limit)
    4. Content validation (MIME type, PIL format, real image data)
    5. Overwrite protection (optional)
    6. Atomic write (temp file + rename)
    7. Thumbnail cache invalidation (clears stale cached thumbnails)

    Args:
        config_dir: LedFx configuration directory path
        relative_path: Relative path within assets directory for the file
        data: Binary file data to save
        max_size: Maximum allowed file size in bytes
        allow_overwrite: If False, reject if file already exists (default)

    Returns:
        tuple: (success, absolute_path, error_message)
            - success: True if file was saved successfully
            - absolute_path: Full path to saved file (None if failed)
            - error_message: Description of failure (None if successful)

    Note:
        When an asset is saved (either new or overwriting existing), any cached
        thumbnails for that asset path are automatically cleared to prevent serving
        stale thumbnails on subsequent requests. Cache clearing failures do not
        affect the save operation.
    """
    try:
        staged = stage_asset(config_dir, relative_path, data, max_size, allow_overwrite)
    except AssetRefused as refusal:
        return False, None, str(refusal)

    try:
        staged.publish()
    except OSError as e:
        _LOGGER.warning("Failed to save asset %s: %s", relative_path, e)
        staged.discard()
        return False, None, f"Write failed: {e}"

    fsync_directory(os.path.dirname(staged.path))  # persist the rename itself
    _LOGGER.info("Saved asset: %s (%s bytes)", relative_path, len(data))
    return True, staged.path, None


def delete_asset(config_dir: str, relative_path: str) -> tuple[bool, str | None]:
    """
    Securely delete an asset file.

    Validates that the path is within the assets directory before deletion.

    Args:
        config_dir: LedFx configuration directory path
        relative_path: Relative path within assets directory to delete

    Returns:
        tuple: (success, error_message)
            - success: True if file was deleted successfully
            - error_message: Description of failure (None if successful)
    """
    # Validate and resolve safe path (don't create dirs)
    is_valid, absolute_path, error = resolve_safe_asset_path(
        config_dir, relative_path, create_dirs=False
    )
    if not is_valid or absolute_path is None:
        _LOGGER.warning("Path validation failed for delete: %s", error)
        return False, error

    # Check if file exists
    if not os.path.exists(absolute_path):
        return False, f"Asset not found: {relative_path}"

    # Ensure it's a file, not a directory
    if not os.path.isfile(absolute_path):
        return False, f"Not a file: {relative_path}"

    # Delete the file
    try:
        with asset_files_lock:
            os.remove(absolute_path)
        _LOGGER.info("Deleted asset: %s", relative_path)

        _forget_asset_metadata(config_dir, relative_path)

        # Optionally clean up empty parent directories (but not assets root)
        _cleanup_empty_directories(config_dir, os.path.dirname(absolute_path))

        return True, None

    except FileNotFoundError:  # another request deleted it since the check
        return False, f"Asset not found: {relative_path}"
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Failed to delete asset %s: %s", relative_path, e)
        return False, f"Delete failed: {e}"


@_with_metadata_cache
def _forget_asset_metadata(config_dir: str, relative_path: str) -> None:
    """Drop a deleted asset's entry from the metadata cache."""
    assets_dir = get_assets_directory(config_dir)
    metadata_cache = _load_asset_metadata_cache(assets_dir)
    # Normalize path for cache lookup
    cache_key = relative_path.replace("\\", "/")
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


@_with_metadata_cache
def _list_assets_from_directory(
    root_dir: str, log_prefix: str = "assets", cache_dir: str | None = None
) -> list[dict]:
    """
    List all image assets in a directory recursively with metadata.

    Internal helper function that walks a directory tree and extracts metadata
    for all image files.

    Args:
        root_dir: Root directory to scan for assets
        log_prefix: Prefix for log messages (e.g., "assets", "built-in assets")
        cache_dir: Optional directory for metadata cache. If None, uses root_dir.
                   Use this to store cache in config directory instead of assets directory.

    Returns:
        List of asset metadata dicts, each containing:
            - path: Relative path from root_dir
            - size: File size in bytes
            - modified: ISO 8601 timestamp of last modification
            - width: Image width in pixels
            - height: Image height in pixels
            - format: Image format (e.g., "PNG", "JPEG", "GIF", "WEBP")
            - n_frames: Number of frames (1 for static images, >1 for animations)
            - is_animated: Boolean indicating if image is animated
    """
    if not os.path.exists(root_dir):
        _LOGGER.debug(
            "%s directory does not exist: %s",
            log_prefix.capitalize(),
            root_dir,
        )
        return []

    assets = []

    # Determine cache location (use cache_dir if provided, otherwise root_dir)
    cache_location = cache_dir if cache_dir is not None else root_dir

    # Load asset metadata cache for performance
    metadata_cache = _load_asset_metadata_cache(cache_location)
    cache_updated = False

    try:
        # Walk the directory recursively
        for root, _dirs, files in os.walk(root_dir):
            for filename in files:
                # Skip ignored system files
                if filename in IGNORED_FILES:
                    continue

                # Skip temporary files
                if filename.endswith(STAGED_SUFFIX) or filename.startswith(
                    STAGED_PREFIX
                ):
                    continue

                # Get absolute path
                abs_path = os.path.join(root, filename)

                # Get relative path from root directory
                rel_path = os.path.relpath(abs_path, root_dir)

                # Normalize to forward slashes for consistency
                rel_path = rel_path.replace("\\", "/")

                # Only include files with allowed image extensions
                _, ext = os.path.splitext(filename)
                if ext.lower() not in ALLOWED_IMAGE_EXTENSIONS:
                    _LOGGER.debug(
                        "Skipping non-image file in %s: %s",
                        log_prefix,
                        rel_path,
                    )
                    continue

                # Get file metadata
                try:
                    cached_entry = metadata_cache.get(rel_path) or {}
                    # Held for all that is read, or an upload could replace the
                    # picture halfway.
                    with asset_files_lock:
                        stat_info = os.stat(abs_path)
                        file_size = stat_info.st_size
                        modified_time = datetime.fromtimestamp(
                            stat_info.st_mtime, tz=UTC
                        ).isoformat()

                        # Get image dimensions and animation metadata
                        width, height, img_format, n_frames, is_animated = (
                            get_image_metadata(abs_path)
                        )

                        # Colours are extracted once for each version of a file
                        colours_are_known = (
                            cached_entry.get("modified_time") == modified_time
                        )
                        picture = None
                        if not colours_are_known:
                            try:
                                picture = _read_file(abs_path)
                            except OSError:
                                picture = io.BytesIO()  # listed as a broken one

                    gradient_data = None
                    if picture is None:
                        # Use cached metadata if file hasn't changed
                        gradient_data = cached_entry.get("gradients")
                        _LOGGER.debug(
                            "Using cached metadata for %s %s",
                            log_prefix,
                            rel_path,
                        )
                    else:
                        # Extract gradients for new or modified files
                        try:
                            gradient_data = extract_gradient_metadata(picture)
                            # Update cache
                            metadata_cache[rel_path] = {
                                "gradients": gradient_data,
                                "modified_time": modified_time,
                            }
                            cache_updated = True
                        except Exception as e:  # noqa: BLE001
                            _LOGGER.warning(
                                "Failed to extract gradients for %s %s: %s",
                                log_prefix,
                                rel_path,
                                e,
                                exc_info=False,
                            )
                            # Cache the failure to avoid re-attempting on every list
                            metadata_cache[rel_path] = {
                                "gradients": None,
                                "modified_time": modified_time,
                            }
                            cache_updated = True
                        # Continue without gradients - not a critical failure

                    assets.append(
                        {
                            "path": rel_path,
                            "size": file_size,
                            "modified": modified_time,
                            "width": width,
                            "height": height,
                            "format": img_format,
                            "n_frames": n_frames,
                            "is_animated": is_animated,
                            "gradients": gradient_data,
                        }
                    )

                except Exception as e:  # noqa: BLE001
                    _LOGGER.warning(
                        "Could not get metadata for %s %s: %s",
                        log_prefix,
                        rel_path,
                        e,
                    )
                    # Skip this file if we can't get its metadata
                    continue

        # Sort by path for consistent ordering
        assets.sort(key=lambda x: x["path"])

        _LOGGER.debug("Listed %s %s with metadata", len(assets), log_prefix)

        # Save metadata cache if it was updated
        if cache_updated:
            _save_asset_metadata_cache(cache_location, metadata_cache)

    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Error listing %s: %s", log_prefix, e)

    return assets


def list_assets(config_dir: str) -> list[dict]:
    """
    List all assets in the assets directory recursively with metadata.

    Returns asset information including path, size, modification time, and dimensions.
    Filters out:
    - Temporary files (.tmp extension)
    - System files (.DS_Store, Thumbs.db, etc.)
    - Non-image files (optionally, based on extension)

    Args:
        config_dir: LedFx configuration directory path

    Returns:
        List of asset metadata dicts, each containing:
            - path: Relative path (e.g., "icon.png", "buttons/play.png")
            - size: File size in bytes
            - modified: ISO 8601 timestamp of last modification
            - width: Image width in pixels
            - height: Image height in pixels
            - format: Image format (e.g., "PNG", "JPEG", "GIF", "WEBP")
            - n_frames: Number of frames (1 for static images, >1 for animations)
            - is_animated: Boolean indicating if image is animated
    """
    assets_root = get_assets_directory(config_dir)
    return _list_assets_from_directory(assets_root, "assets")


def get_asset_path(
    config_dir: str, relative_path: str
) -> tuple[bool, str | None, str | None]:
    """
    Get the absolute path to an existing asset file.

    This is a convenience function for retrieving assets with validation.

    Args:
        config_dir: LedFx configuration directory path
        relative_path: Relative path within assets directory

    Returns:
        tuple: (exists, absolute_path, error_message)
            - exists: True if asset exists and is accessible
            - absolute_path: Full path to asset file (None if not found)
            - error_message: Description of issue (None if successful)
    """
    # Validate and resolve safe path
    is_valid, absolute_path, error = resolve_safe_asset_path(
        config_dir, relative_path, create_dirs=False
    )
    if not is_valid:
        return False, None, error

    # Check if file exists
    if not os.path.exists(absolute_path):
        return False, None, f"Asset not found: {relative_path}"

    # Ensure it's a file
    if not os.path.isfile(absolute_path):
        return False, None, f"Not a file: {relative_path}"

    return True, absolute_path, None


def get_asset_or_builtin_path(
    config_dir: str, relative_path: str
) -> tuple[bool, str | None, str | None]:
    """
    Get the absolute path to an asset file from either user assets or built-in assets.

    Uses explicit prefix to differentiate sources:
    - "builtin://path" -> Built-in assets from LEDFX_ASSETS_PATH/gifs/
    - "path" (no prefix) -> User assets from config_dir/assets/

    Args:
        config_dir: LedFx configuration directory path
        relative_path: Relative path to the asset, optionally with "builtin://" prefix

    Returns:
        tuple: (exists, absolute_path, error_message)
            - exists: True if asset exists and is accessible
            - absolute_path: Full path to asset file (None if not found)
            - error_message: Description of issue (None if successful)

    Examples:
        "backgrounds/galaxy.jpg" -> User asset at {config_dir}/assets/backgrounds/galaxy.jpg
        "builtin://skull.gif" -> Built-in asset at {ledfx_assets}/gifs/skull.gif
        "builtin://pixelart/dj_bird.gif" -> Built-in at {ledfx_assets}/gifs/pixelart/dj_bird.gif
    """
    # Check for builtin:// prefix
    if relative_path.startswith("builtin://"):
        # Built-in asset requested explicitly
        actual_path = relative_path[10:]  # Remove "builtin://" prefix
        gifs_root = os.path.join(LEDFX_ASSETS_PATH, "gifs")

        # Use the same path validation as user assets
        is_valid, resolved_path, error = resolve_safe_path_in_directory(
            gifs_root,
            actual_path,
            create_dirs=False,
            directory_name="built-in assets",
        )

        if not is_valid:
            return False, None, error

        # Check if file exists
        if not os.path.exists(resolved_path):
            return False, None, f"Built-in asset not found: {actual_path}"

        # Ensure it's a file
        if not os.path.isfile(resolved_path):
            return False, None, f"Not a file: {actual_path}"

        return True, resolved_path, None

    # No prefix - user asset
    return get_asset_path(config_dir, relative_path)


class Assets:
    """The user's images: LedFx's asset folder. A change goes through here, so
    that open pages hear of it."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx

    async def save(
        self, path: str, data: bytes, *, allow_overwrite: bool = False
    ) -> tuple[bool, str | None, str | None]:
        """save_asset() in LedFx's folder, off the loop."""
        saved = await asyncio.to_thread(
            save_asset,
            self._ledfx.config_dir,
            path,
            data,
            allow_overwrite=allow_overwrite,
        )
        if saved[0]:
            self.say_changed(path)
        return saved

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
        """Tell the pages. For who stored the image with save_asset() itself."""
        assert_loop_thread(self._ledfx.loop)
        # As save_asset() stores it, and list_assets() names it.
        listed_path = posixpath.normpath(path.strip().replace("\\", "/"))
        self._ledfx.events.fire_event(
            ResourceChangedEvent(Resource.ASSET, listed_path, change)
        )
