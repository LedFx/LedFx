"""The pictures that built effects show: reading them, and who has them.

Only pictures that LedFx has: the user's, and the built-in ones. Decoding one can
take seconds, so no drawing thread and not the event loop does it. Until its
picture is there, a node draws nothing.
"""

import asyncio
import io
import logging
import math
import os
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING
from weakref import WeakValueDictionary

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageSequence

from ledfx import assets
from ledfx.effect_builder.frame import Floats
from ledfx.errors import LedFxError
from ledfx.loop_thread import assert_loop_thread
from ledfx.utilities.security_utils import refuse_too_many_scans, validate_pil_image

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# A picture that would take more, or is longer on a side, is kept coarser. With the
# smaller copies of it, that makes 32 MB.
_MOST_BYTES = 24 * 1024 * 1024
_LONGEST_SIDE = 512
_CHANNELS = 4
# As browsers do: a frame that says it shows for no time at all shows for this long.
_USUAL_FRAME_MS = 100
_SHORTEST_FRAME_MS = 10

Pixels = NDArray[np.uint8]


@dataclass(frozen=True, eq=False)
class Size:
    """A picture in one size. Shared by all that show it, so read only."""

    # Frames, rows, columns, and red, green, blue and how much each pixel covers.
    # The colours are dimmed by that already.
    frames: Pixels
    # The mean of each column of each frame, 0 to 1: what a strip shows.
    on_a_strip: Floats


@dataclass(frozen=True, eq=False)
class Picture:
    # As its file has it.
    rows: int
    columns: int
    # Each half as large as the one before. A light with few pixels shows a small
    # one: picked out of a large one, its pixels would flicker as the picture moves.
    sizes: tuple[Size, ...]
    # When each frame is over, in seconds from the beginning.
    ends: NDArray[np.float64]

    @property
    def seconds(self) -> float:
        """How long it runs until it begins again."""
        return float(self.ends[-1])

    def frame_at(self, seconds: float) -> int:
        """The number of the frame that shows then, up to seconds."""
        shown = int(np.searchsorted(self.ends, seconds, side="right"))
        return min(shown, len(self.ends) - 1)

    def size_for(self, shrunk: float) -> Size:
        """The one to draw from, if shrunk pixels of the largest go into one of the
        light."""
        halvings = round(math.log2(max(1.0, shrunk)))
        return self.sizes[min(halvings, len(self.sizes) - 1)]


# Those that one effect uses, by src. None: there is none, or it can't be read.
Pictures = Mapping[str, Picture | None]


def without_missing(pictures: Pictures) -> Pictures:
    """An effect tries those again that it doesn't have."""
    return {src: picture for src, picture in pictures.items() if picture is not None}


def decode_picture(data: io.BytesIO) -> Picture:
    """Takes a while. Raises whatever Pillow does for a broken file."""
    with Image.open(data) as image:
        refuse_too_many_scans(image)
        if not validate_pil_image(image):
            raise ValueError("it is too large, or not a kind of picture LedFx shows")
        frame_count = getattr(image, "n_frames", 1)
        columns, rows = image.size
        kept_as = _size_to_keep(columns, rows, frame_count)
        frames = np.empty((frame_count, kept_as[1], kept_as[0], _CHANNELS), np.uint8)
        milliseconds = np.full(frame_count, _USUAL_FRAME_MS, dtype=np.float64)
        for index, frame in enumerate(ImageSequence.Iterator(image)):
            # RGBa has the colours dimmed by what the pixel covers, so that a
            # smaller picture has no fringe of what can't be seen.
            dimmed = frame.convert("RGBA").convert("RGBa")
            if dimmed.size != kept_as:
                dimmed = dimmed.resize(kept_as, Image.Resampling.BOX)
            frames[index] = np.asarray(dimmed)
            shown_ms = frame.info.get("duration", 0)
            if shown_ms > _SHORTEST_FRAME_MS:
                milliseconds[index] = shown_ms
    sizes = tuple(_as_size(frames) for frames in _halved_again_and_again(frames))
    return Picture(rows, columns, sizes, np.cumsum(milliseconds) / 1000)


def _size_to_keep(columns: int, rows: int, frame_count: int) -> tuple[int, int]:
    """Columns and rows, as Pillow has a size."""
    most_pixels = _MOST_BYTES / _CHANNELS / frame_count
    shrunk = min(
        1.0, _LONGEST_SIDE / max(columns, rows), (most_pixels / (columns * rows)) ** 0.5
    )
    return max(1, int(columns * shrunk)), max(1, int(rows * shrunk))


def _halved_again_and_again(frames: Pixels) -> Iterator[Pixels]:
    yield frames
    while max(frames.shape[1:3]) > 1:
        frames = _halved(_halved(frames, axis=1), axis=2)
        yield frames


def _halved(frames: Pixels, axis: int) -> Pixels:
    """The means of two rows (axis 1) or columns (axis 2) each. A last one without
    another stays."""
    count = frames.shape[axis]
    if count == 1:
        return frames
    first = np.arange(0, count, 2)
    second = np.minimum(first + 1, count - 1)
    total = frames.take(first, axis=axis).astype(np.uint16)
    total += frames.take(second, axis=axis)
    return ((total + 1) // 2).astype(np.uint8)


def _as_size(frames: Pixels) -> Size:
    on_a_strip = frames.mean(axis=1, dtype=np.float32) / np.float32(255)
    frames.flags.writeable = on_a_strip.flags.writeable = False
    return Size(frames, on_a_strip)


@dataclass(frozen=True)
class _File:
    """A file as it is now: another picture under its name is another _File."""

    path: str
    changed_ns: int
    bytes: int
    # Two files written within a tick of the clock, 16 ms on Windows, can have the
    # same time and size. An upload is a new file, so its number is another one.
    number: int


def _find(config_dir: str, src: str) -> _File:
    path = assets.find_asset(config_dir, src)
    stat = os.stat(path)
    if stat.st_size > assets.DEFAULT_MAX_ASSET_SIZE_BYTES:
        raise ValueError("the file is larger than 10 MB")
    return _File(path, stat.st_mtime_ns, stat.st_size, stat.st_ino)


def _read(file: _File) -> Picture:
    return decode_picture(assets.read_picture(file.path))


def _missing(config_dir: str, srcs: Iterable[str]) -> set[str]:
    missing: set[str] = set()
    for src in srcs:
        try:
            _find(config_dir, src)
        except (LedFxError, OSError, ValueError):
            missing.add(src)
    return missing


class PictureLibrary:
    """Reads pictures for the built effects of one core. Those that show the same
    one share it, and it goes with the last of them. Loop only."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        self._in_use: WeakValueDictionary[_File, Picture] = WeakValueDictionary()
        self._loading: dict[str, asyncio.Task[Picture | None]] = {}
        # Those that could not be read, which is told once.
        self._told: set[str] = set()

    async def load(self, srcs: Iterable[str]) -> Pictures:
        """These pictures, as their files are now."""
        assert_loop_thread(self._ledfx.loop)
        wanted = list(srcs)
        found = await asyncio.gather(*(self._shared(src) for src in wanted))
        return dict(zip(wanted, found, strict=True))

    async def missing(self, srcs: Collection[str]) -> set[str]:
        """Those of srcs that LedFx doesn't have now."""
        if not srcs:
            return set()
        return await asyncio.to_thread(_missing, self._ledfx.config_dir, srcs)

    async def _shared(self, src: str) -> Picture | None:
        """Read a picture once for all who ask meanwhile. It goes on when one of
        them gives up."""
        task = self._loading.get(src)
        if task is None:
            task = self._loading[src] = asyncio.create_task(self._load(src))
            task.add_done_callback(lambda _: self._loading.pop(src, None))
        return await asyncio.shield(task)

    async def _load(self, src: str) -> Picture | None:
        decode = self._ledfx.asset_work.decode
        try:
            file = await decode(_find, self._ledfx.config_dir, src)
            picture = self._in_use.get(file)
            if picture is None:
                picture = self._in_use[file] = await decode(_read, file)
        except Exception as error:  # noqa: BLE001 - a file can be broken in any way
            if src not in self._told:
                self._told.add(src)
                _LOGGER.warning("The picture %r can't be shown: %s", src, error)
            return None
        self._told.discard(src)
        return picture
