"""Memory for the frames of very large lights, used again from one to the next."""

import sys
import weakref
from collections import deque
from contextlib import suppress
from typing import TypeVar

import numpy as np
from numpy.typing import NDArray

NumberT = TypeVar("NumberT", bound=np.number)

# From how many bytes on: about 43,700 LEDs in float64. Windows keeps the memory of smaller
# arrays at hand itself, and Linux that of all of them. Then a new array is quicker.
USED_AGAIN_FROM = 2**20 if sys.platform == "win32" else sys.maxsize

# How many frames' memory is kept for the next ones. A light has two frames at a time,
# the one that shows and the next, and more only while something is late to read one.
KEPT = 4


class FrameMemory:
    """Copies of frames, in memory that is used again. Windows takes the memory of a very
    large array back when it is freed, and gives a new array its memory page by page:
    with 57,600 LEDs, that takes several times as long as the copy itself.

    Nobody gives a copy back. Its memory is free once Python has freed the copy, and it
    does that when nobody has it any more, nor any part of it, on any thread. So whoever
    has a frame can read it for as long as they like.
    """

    def __init__(self) -> None:
        # Any thread may be the last to have a copy: append and pop are atomic.
        self._free: deque[memoryview] = deque(maxlen=KEPT)

    def copy_of(self, pixels: NDArray[NumberT]) -> NDArray[NumberT]:
        if pixels.nbytes < USED_AGAIN_FROM:
            return pixels.copy(order="K")
        memory = self._memory_for(pixels.nbytes)
        # numpy has the copy and each part of it keep row, as that is the first array
        # with this memory. So row is there for as long as any of them.
        row = np.frombuffer(memory, pixels.dtype)
        weakref.finalize(row, self._free.append, memory).atexit = False
        copy = row.reshape(pixels.shape)
        copy[:] = pixels
        return copy

    def _memory_for(self, size: int) -> memoryview:
        with suppress(IndexError):  # none is free
            memory = self._free.pop()
            if len(memory) == size:  # not that of the light's last size
                return memory
        # From numpy, to begin at the same place in its page as what is copied: 16 bytes
        # after it, some processors take ten times as long. Its data alone, or numpy
        # would have the copies keep this array.
        return np.empty(size, np.uint8).data
