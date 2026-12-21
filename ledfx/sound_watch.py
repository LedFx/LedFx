"""Whether LedFx hears sound, as its clients are told it."""

import asyncio
import threading
import time
from collections.abc import Callable

from ledfx.loop_thread import call_on_loop

# Between two beats of a drum it is silent too: sound ends once none came for
# this long.
SOUND_HOLDS_SECONDS = 1.0

# A timer can fire a little early. One that found the sound not quite over
# would only have to wait again.
_TIMER_MARGIN_SECONDS = 0.05


class SoundWatch:
    """Calls on_change on the loop when sound begins, and when it ends. An
    input that sends no more blocks is silent too."""

    def __init__(self, on_change: Callable[[], None]) -> None:
        self._on_change = on_change
        self._last_heard: float | None = None  # time.monotonic
        # Held to change _last_heard, and to find that the sound is over, so
        # that sound which begins just then is told.
        self._lock = threading.Lock()
        self._timer: asyncio.TimerHandle | None = None  # loop only

    def hears_sound(self) -> bool:
        """Safe from any thread."""
        return self._remaining() > 0

    def heard(self, loop: asyncio.AbstractEventLoop) -> None:
        """A block with sound came. Safe from any thread."""
        with self._lock:
            begins = not self.hears_sound()
            self._last_heard = time.monotonic()
        if begins:
            call_on_loop(loop, self._begin, loop)

    def _remaining(self) -> float:
        """How long the sound still holds, in seconds."""
        last_heard = self._last_heard
        if last_heard is None:
            return 0.0
        return max(0.0, last_heard + SOUND_HOLDS_SECONDS - time.monotonic())

    def _begin(self, loop: asyncio.AbstractEventLoop) -> None:
        self._on_change()
        if self._timer is None:
            self._wait(loop)

    def _wait(self, loop: asyncio.AbstractEventLoop) -> None:
        delay = self._remaining() + _TIMER_MARGIN_SECONDS
        self._timer = loop.call_later(delay, self._end_if_over, loop)

    def _end_if_over(self, loop: asyncio.AbstractEventLoop) -> None:
        self._timer = None
        with self._lock:
            is_over = not self.hears_sound()
        if is_over:
            self._on_change()
        else:
            self._wait(loop)
