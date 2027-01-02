"""Silence for LedFx to hear while its sound input sends nothing."""

import asyncio
from collections.abc import Callable

# A break in the sound longer than this many seconds is silence. A shorter one can be the
# network's.
SILENCE_AFTER = 0.25
# In seconds, once the loop was late, or the computer slept.
MOST_SILENCE_AT_ONCE = 0.1
# After this long the lights are at rest: a beat goes on for at most 10 seconds
# (AudioConfig.beat_hold_s). From then on a block of silence now and then is enough,
# so that a computer that is quiet all day has little to do.
AT_REST_AFTER = 15.0
AT_REST_EVERY = 0.1


class SilenceFeed:
    """While no sound comes, has LedFx hear the silence that a microphone in a quiet
    room gives. The lights settle then instead of holding their last frame, and the
    action for silence starts."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        hear_silence: Callable[[], object],
    ) -> None:
        """hear_silence hears one block of it. It is called on the loop."""
        self._loop = loop
        self._hear_silence = hear_silence
        # No silence before then, by the loop's clock. Any thread writes it, so the
        # loop only reads it.
        self._sound_until = loop.time()
        # Loop only.
        self._seconds = 0.0  # of a block
        self._next_silence = 0.0
        self._timer: asyncio.TimerHandle | None = None

    def sound_came(self, seconds: float = 0.0) -> None:
        """Sound came, which lasts this long from now. Safe from any thread."""
        self._sound_until = self._loop.time() + seconds + SILENCE_AFTER

    def start(self, is_open: Callable[[], bool], blocks_per_second: int) -> None:
        """Begin, and go on for as long as the input is open. Loop only. Again when the
        input is opened again: lights at rest then stay at rest."""
        self.stop()
        self._seconds = 1 / blocks_per_second
        self._next_silence = self._loop.time() + SILENCE_AFTER
        self._feed(is_open)

    def stop(self) -> None:
        """Loop only. Not needed for an input that was closed."""
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _feed(self, is_open: Callable[[], bool]) -> None:
        if not is_open():
            return
        now = self._loop.time()
        self._next_silence = max(
            self._next_silence, self._sound_until, now - MOST_SILENCE_AT_ONCE
        )
        is_at_rest = now - self._sound_until > AT_REST_AFTER
        while max(self._next_silence, self._sound_until) <= now:
            self._hear_silence()
            self._next_silence += AT_REST_EVERY if is_at_rest else self._seconds
        due = max(self._next_silence, self._sound_until)
        wait = min(due - now, SILENCE_AFTER)  # no longer, as the input can close
        self._timer = self._loop.call_later(wait, self._feed, is_open)
