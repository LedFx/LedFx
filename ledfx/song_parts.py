"""Which part of a song LedFx hears, for who watches it."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

from ledfx.loop_thread import assert_loop_thread, call_on_loop

if TYPE_CHECKING:
    from ledfx.effects.audio import AudioAnalysisSource

SongPart = Literal["normal", "build", "drop", "breakdown"]

# Gets the part, or None while LedFx hears nothing.
OnPart = Callable[[SongPart | None], None]


@dataclass(eq=False)
class _Watcher:
    on_part: OnPart
    # What it heard last.
    latest: SongPart | None


class _Sound(Protocol):
    @property
    def hears_sound(self) -> bool: ...


class _SongPartsHost(Protocol):
    @property
    def loop(self) -> asyncio.AbstractEventLoop: ...

    @property
    def audio_service(self) -> _Sound: ...


class SongParts:
    """Tells each watcher which part of the song plays, and when that changes.
    Without a watcher it computes nothing."""

    def __init__(self, ledfx: _SongPartsHost) -> None:
        self._ledfx = ledfx
        # Replaced whole, on the loop: the audio thread reads it without a lock.
        self._watchers: tuple[_Watcher, ...] = ()
        # In the latest block of sound. None when the blocks are too long for the
        # tracker (AudioAnalysisSource.sections).
        self._heard: SongPart | None = None

    def watch(self, on_part: OnPart) -> Callable[[], None]:
        """Call on_part, on the loop, now and at each change, until the returned
        function is called. It doesn't make LedFx listen to sound."""
        assert_loop_thread(self._ledfx.loop)
        watcher = _Watcher(on_part, latest=self._part())
        self._watchers = (*self._watchers, watcher)
        on_part(watcher.latest)

        def stop() -> None:
            self._watchers = tuple(w for w in self._watchers if w is not watcher)

        return stop

    def hear(self, audio: "AudioAnalysisSource") -> None:
        """A block of sound has been analysed. Audio thread."""
        if not self._watchers:
            return
        sections = audio.sections()
        heard = None if sections is None else sections.part
        if heard != self._heard:
            self._heard = heard
            call_on_loop(self._ledfx.loop, self.tell)

    def tell(self) -> None:
        """Tell the watchers, if the part has changed: LedFx heard another one, or
        the sound began or ended. Loop only."""
        part = self._part()
        for watcher in self._watchers:
            if watcher.latest != part:
                watcher.latest = part
                watcher.on_part(part)

    def _part(self) -> SongPart | None:
        # The tracker goes by the beats, so in silence it keeps the last part.
        return self._heard if self._ledfx.audio_service.hears_sound else None
