"""The loudness of each band of the sound, for who watches it."""

import asyncio
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from ledfx.configuration.models import LedFxConfig
from ledfx.loop_thread import assert_loop_thread, call_on_loop

# Gets how loud each band is, from low to high, and its frequency in Hz. The
# frequencies are the same array until the bands change.
OnSpectrum = Callable[[NDArray[np.floating], NDArray[np.integer]], None]


def clock() -> float:
    return time.monotonic()


def next_turn(due_at: float, interval_s: float, now: float) -> float | None:
    """When something that is due at due_at, and then every interval_s, is due
    after now. None if now is too early for it. Asked once for each block of sound."""
    # A block that comes a little early counts, or a watcher that wants each
    # block would miss some.
    if due_at > now + interval_s / 4:
        return None
    # On a grid, so that the rate is right on average, but without catching up on
    # what was missed while there was no sound.
    following = due_at + interval_s
    return following if following >= now else now + interval_s


@dataclass(eq=False)
class Watcher:
    interval_s: float
    on_spectrum: OnSpectrum
    due_at: float


class _SpectrumHost(Protocol):
    @property
    def loop(self) -> asyncio.AbstractEventLoop: ...

    @property
    def config(self) -> LedFxConfig: ...


class Spectrum:
    """Hands the spectrum to each watcher, as often as it asked for.

    The audio thread asks take_due() at each block of sound. Without a watcher
    that is due it computes nothing."""

    def __init__(self, ledfx: _SpectrumHost) -> None:
        self._ledfx = ledfx
        self._lock = threading.Lock()
        self._watchers: list[Watcher] = []

    def watch(self, fps: int, on_spectrum: OnSpectrum) -> Callable[[], None]:
        """Call on_spectrum, on the loop, at most fps times a second until the
        returned function is called."""
        assert_loop_thread(self._ledfx.loop)
        watcher = Watcher(1 / fps, on_spectrum, due_at=clock())
        with self._lock:
            self._watchers.append(watcher)

        def stop() -> None:
            with self._lock:
                if watcher in self._watchers:
                    self._watchers.remove(watcher)

        return stop

    def fps_of(self, fps: int) -> int:
        """The most frames a second for a watcher that asked for fps: LedFx
        reads the sound in blocks."""
        return min(fps, self._ledfx.config.audio.sample_rate)

    def take_due(self) -> list[Watcher]:
        """Who gets the spectrum of this block. Audio thread."""
        if not self._watchers:
            return []
        now = clock()
        due: list[Watcher] = []
        with self._lock:
            for watcher in self._watchers:
                following = next_turn(watcher.due_at, watcher.interval_s, now)
                if following is not None:
                    watcher.due_at = following
                    due.append(watcher)
        return due

    def send(
        self,
        watchers: Sequence[Watcher],
        levels: NDArray[np.floating],
        frequencies: NDArray[np.integer],
    ) -> None:
        """Hand a copy of levels to these watchers. Audio thread."""
        call_on_loop(
            self._ledfx.loop, self._deliver, watchers, levels.copy(), frequencies
        )

    def _deliver(
        self,
        watchers: Sequence[Watcher],
        levels: NDArray[np.floating],
        frequencies: NDArray[np.integer],
    ) -> None:
        for watcher in watchers:
            if watcher in self._watchers:  # it can have stopped since
                watcher.on_spectrum(levels, frequencies)
