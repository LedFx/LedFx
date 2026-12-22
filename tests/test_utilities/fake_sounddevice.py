"""Stands in for the sounddevice module, with inputs that hear silence.

The same devices on every machine: test_apis.py has a case for each input. It
has the names that LedFx uses. tests/test_audio_input_guard.py compares them
with the real module's.
"""

import threading
from collections.abc import Callable
from typing import ClassVar, TypedDict

import numpy as np
from numpy.typing import NDArray

_INPUT_OVERFLOW = 0x2  # PortAudio's paInputOverflow


class PortAudioError(Exception):
    pass


class CallbackFlags:
    """What went wrong with the block that a stream's callback gets."""

    def __init__(self, flags: int = 0x0) -> None:
        self._flags = flags

    def __bool__(self) -> bool:
        return self._flags != 0

    @property
    def input_overflow(self) -> bool:
        return self._flags & _INPUT_OVERFLOW != 0


# A block, its length, its time and its status.
BlockCallback = Callable[[NDArray[np.float32], int, None, CallbackFlags], None]


class HostApi(TypedDict):
    name: str


class Device(TypedDict):
    name: str
    hostapi: int
    max_input_channels: int
    default_samplerate: float


class default:
    device: ClassVar = {"input": 1, "output": 0}


def query_hostapis() -> tuple[HostApi, ...]:
    return ({"name": "LedFx tests"},)


def _device(name: str, input_channels: int) -> Device:
    return {
        "name": name,
        "hostapi": 0,
        "max_input_channels": input_channels,
        "default_samplerate": 48000.0,
    }


def query_devices() -> tuple[Device, ...]:
    return (
        _device("Speakers", input_channels=0),
        _device("Microphone", input_channels=1),
        _device("Line in", input_channels=2),
        _device("Headset", input_channels=1),
        _device("Speakers [Loopback]", input_channels=2),
    )


def _initialize() -> None:
    pass


def _terminate() -> None:
    pass


class InputStream:
    """Calls back with a block of silence as often as a sound card would."""

    playing: ClassVar[set["InputStream"]] = set()

    def __init__(
        self,
        samplerate: int,
        blocksize: int,
        device: int,
        channels: int,
        dtype: type[np.float32],
        latency: str,
        callback: BlockCallback,
    ) -> None:
        self._block = np.zeros((blocksize, channels), dtype=dtype)
        self._seconds_per_block = blocksize / samplerate
        self._callback = callback
        self._stopped = threading.Event()
        self._thread = threading.Thread(
            target=self._play, name="fake audio input", daemon=True
        )

    def start(self) -> None:
        self.playing.add(self)
        self._thread.start()

    def stop(self) -> None:
        """Returns once the last callback has, as PortAudio does."""
        self._stopped.set()
        if self._thread.is_alive():
            self._thread.join()
        self.playing.discard(self)

    def close(self) -> None:
        self.stop()

    def _play(self) -> None:
        while not self._stopped.wait(self._seconds_per_block):
            self._callback(self._block, len(self._block), None, CallbackFlags())
