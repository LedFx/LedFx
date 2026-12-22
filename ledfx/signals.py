"""What a setting can follow in the sound, for who watches it."""

import asyncio
import threading
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

import numpy as np

from ledfx.effect_builder.follow import Signals
from ledfx.effect_builder.frame import Floats
from ledfx.effect_builder.listen import Listener
from ledfx.effect_builder.sources import SourceName
from ledfx.loop_thread import assert_loop_thread, call_on_loop
from ledfx.spectrum import clock, next_turn

if TYPE_CHECKING:
    from ledfx.effects.audio import AudioAnalysisSource

_NO_SPECTRUM: Floats = np.zeros(0, np.float32)

OnSignals = Callable[[Signals], None]


@dataclass(eq=False)
class _Watcher:
    sources: Collection[SourceName]
    interval_s: float
    on_signals: OnSignals
    due_at: float
    # Used on the audio thread alone.
    listener: Listener = field(default_factory=Listener)


class _SignalsHost(Protocol):
    @property
    def loop(self) -> asyncio.AbstractEventLoop: ...


class SignalWatchers:
    """Tells each watcher what the sound does, as often as it asked for. Every
    block of sound is heard, so that no hit is missed between two times."""

    def __init__(self, ledfx: _SignalsHost) -> None:
        self._ledfx = ledfx
        self._lock = threading.Lock()
        self._watchers: tuple[_Watcher, ...] = ()

    def watch(
        self, sources: Collection[SourceName], fps: int, on_signals: OnSignals
    ) -> Callable[[], None]:
        """Call on_signals, on the loop, at most fps times a second until the
        returned function is called. Only while LedFx listens to sound."""
        assert_loop_thread(self._ledfx.loop)
        watcher = _Watcher(sources, 1 / fps, on_signals, due_at=clock())
        with self._lock:
            self._watchers = (*self._watchers, watcher)

        def stop() -> None:
            with self._lock:
                self._watchers = tuple(w for w in self._watchers if w is not watcher)

        return stop

    def hear(self, audio: "AudioAnalysisSource") -> None:
        """A block of sound has been analysed. Audio thread."""
        for watcher in self._watchers:
            signals = watcher.listener.hear(audio, watcher.sources, _NO_SPECTRUM)
            following = next_turn(watcher.due_at, watcher.interval_s, clock())
            if following is not None:
                watcher.due_at = following
                call_on_loop(self._ledfx.loop, self._deliver, watcher, signals)

    def _deliver(self, watcher: _Watcher, signals: Signals) -> None:
        if watcher in self._watchers:  # it can have stopped since
            watcher.on_signals(signals)
