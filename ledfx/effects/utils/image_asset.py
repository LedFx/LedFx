"""An effect's image, loaded in the executor (#2185).

The image effects (GIF Player, Image, Keybeat2d) used to open their image
on the render thread, under Virtual.lock, or on the loop: a download, a
cache read or a file read held up every frame of the virtual meanwhile.
An ImageAsset reads the image in the executor and hands it to the effect
on the loop. Its frames, decoded and resized to the matrix by its
FrameRecipe, are made there too, as part of the load. For other frames of an
image it already has (new rows, say) nothing is read again.

An effect asks for its image when it first renders (in do_once), as it
did when it opened the image itself: startup makes an effect for every
stored virtual, paused ones too, and only an effect that renders fetches
anything. Until the first image arrives the effect draws nothing (a blank
frame); when its image changes, it keeps drawing the previous one until
the new one arrives, and its previous frames until the new ones are made.
"""

import asyncio
import functools
import io
import logging
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from PIL import Image, ImageFile

from ledfx.loop_thread import (
    Generation,
    GenerationTicket,
    apply_if_current,
    start_on_loop,
)
from ledfx.utilities.security_utils import url_for_log
from ledfx.utils import open_gif

if TYPE_CHECKING:
    from ledfx.plugin_host import EffectHost

_LOGGER = logging.getLogger(__name__)

# Makes an effect's frames from its image, in the executor. Two recipes
# that compare equal make the same frames: a request with the same
# location and an equal recipe loads nothing.
FrameRecipe = Callable[["LoadedImage"], list[Image.Image]]


class LoadedImage:
    """An image read into memory: decoding its frames reads no file."""

    def __init__(self, encoded: bytes, is_fallback: bool) -> None:
        self.encoded = encoded
        self.image: Image.Image = Image.open(io.BytesIO(encoded))
        # The location was empty or could not be opened, so this is the
        # effect's default.
        self.is_fallback = is_fallback
        # Made by the effect's FrameRecipe; none without one.
        self.frames: list[Image.Image] = []

    def shows_the_same_as(self, other: "LoadedImage | None") -> bool:
        """Whether other is the same picture: its frames may have another size."""
        return other is not None and self.encoded == other.encoded

    def close(self) -> None:
        for frame in self.frames:
            frame.close()
        self.image.close()


class ImageAssetOwner(Protocol):
    """The effect an ImageAsset loads for."""

    lock: threading.Lock

    def image_loaded(self, loaded: LoadedImage) -> None:
        """Take a newly loaded image, replacing (and closing) the one it
        had. Runs on the loop, holding lock."""
        ...


def load_image(
    location: str,
    fallback_path: str,
    config_dir: str,
    frame_recipe: FrameRecipe | None = None,
) -> LoadedImage:
    """Executor only: open ``location`` as open_gif does (a URL, a built-in
    or a user asset), or the effect's own ``fallback_path`` when it is
    empty or cannot be opened or read, read the image into memory, and
    make its frames with ``frame_recipe``, when given."""
    loaded = _load_location_or_fallback(location, fallback_path, config_dir)
    return _with_frames(loaded, frame_recipe)


def remake_frames(
    encoded: bytes, is_fallback: bool, frame_recipe: FrameRecipe | None
) -> LoadedImage:
    """Executor only: an image that load_image read before, with the frames
    of another recipe."""
    return _with_frames(LoadedImage(encoded, is_fallback), frame_recipe)


def _with_frames(loaded: LoadedImage, frame_recipe: FrameRecipe | None) -> LoadedImage:
    if frame_recipe is None:
        return loaded
    try:
        loaded.frames = frame_recipe(loaded)
    except BaseException:
        loaded.close()
        raise
    return loaded


def _load_location_or_fallback(
    location: str, fallback_path: str, config_dir: str
) -> LoadedImage:
    opened = open_gif(location, config_dir=config_dir) if location else None
    if opened is not None:
        try:
            return LoadedImage(_read_and_close(opened), is_fallback=False)
        except OSError as error:
            _LOGGER.warning(
                "Could not read the image %r: %s", url_for_log(location), error
            )
    return LoadedImage(_read_and_close(Image.open(fallback_path)), is_fallback=True)


def _read_and_close(opened: ImageFile.ImageFile) -> bytes:
    """The bytes ``opened`` came from: decoding its frames from them later
    reads no file, so a cache eviction or a deleted asset cannot break it."""
    with opened:
        return _encoded_bytes(opened)


def _encoded_bytes(image: ImageFile.ImageFile) -> bytes:
    """The bytes ``image`` was opened from, whatever its source: a file or
    a download. Its frames are not decoded yet, so its file is still open.
    """
    if image.fp is None:
        raise OSError("the image was closed before it could be read")
    image.fp.seek(0)
    return image.fp.read()


class ImageAsset:
    """Loads its effect's image in the executor, so neither the render
    thread nor the loop waits on the network or the disk, and hands the
    image to the effect on the loop, unless a newer request superseded it.

    Every method runs holding the owner's lock. The owner comes with each
    request, and isn't kept: with a way back to it, an effect that is replaced
    would stay, with all its frames, until Python looks for such circles.
    """

    def __init__(self, ledfx: "EffectHost", fallback_path: str) -> None:
        self._ledfx = ledfx
        self._fallback_path = fallback_path
        self._requests = Generation()
        # What was asked for last, loading or loaded.
        self._requested_location: str | None = None
        self._requested_recipe: FrameRecipe | None = None
        # The image the effect has, and the location it was asked for with.
        self._held: LoadedImage | None = None
        self._held_location: str | None = None
        # Its location could not be opened, so the effect got its default.
        self._location_failed = False

    def request(
        self,
        owner: ImageAssetOwner,
        location: str,
        frame_recipe: FrameRecipe | None = None,
    ) -> None:
        """Load the image at ``location`` for ``owner`` and make its frames with
        ``frame_recipe``, unless that was the last thing asked for. An image
        the effect already has is not loaded again, only its frames are made.
        Call it from do_once, so only an effect that renders loads anything."""
        if (
            location == self._requested_location
            and frame_recipe == self._requested_recipe
        ):
            return
        self._requested_location = location
        self._requested_recipe = frame_recipe
        if self._held is not None and location == self._held_location:
            load = functools.partial(
                remake_frames, self._held.encoded, self._held.is_fallback, frame_recipe
            )
        else:
            self._location_failed = False
            load = functools.partial(
                load_image,
                location,
                self._fallback_path,
                self._ledfx.config_dir,
                frame_recipe,
            )
        start_on_loop(
            self._ledfx.loop,
            self._load(owner, location, load, self._requests.next()),
        )

    def try_a_failed_location_again(self) -> None:
        """Let the next request load the location again if it could not be
        opened last time: it may open now. Call it from config_updated:
        retrying from do_once would load again each time the default
        arrives."""
        if self._location_failed:
            self._requested_location = None
            self._held_location = None

    async def _load(
        self,
        owner: ImageAssetOwner,
        location: str,
        load: Callable[[], LoadedImage],
        request: GenerationTicket,
    ) -> None:
        # asyncio.to_thread runs it in the loop's default executor, which
        # is LedFx's thread_executor.
        await apply_if_current(
            asyncio.to_thread(load),
            lock=owner.lock,
            is_current=request.is_current,
            apply=functools.partial(self._hand_over, owner, location),
            failure=OSError,
            on_failure=functools.partial(self._report_failure, location),
            discard=LoadedImage.close,
        )

    def _hand_over(
        self, owner: ImageAssetOwner, location: str, loaded: LoadedImage
    ) -> None:
        # An empty location asks for the default: getting it is no failure.
        self._location_failed = loaded.is_fallback and location != ""
        self._held = loaded
        self._held_location = location
        owner.image_loaded(loaded)

    def _report_failure(self, location: str, error: OSError) -> None:
        _LOGGER.warning("Could not load the image %r: %s", url_for_log(location), error)
        self._location_failed = True
