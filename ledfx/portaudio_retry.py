"""When to try PortAudio again after it failed to start.

A sound server can come up after LedFx, as when both start with the computer. But
sounddevice starts PortAudio as it is imported, and each import that fails keeps
about 270 KB of memory for good. So the tries become rarer.
"""

import time
from collections.abc import Callable

FIRST_WAIT_SECONDS = 5.0
# At one failed try an hour, LedFx grows by about 6 MB a day.
LONGEST_WAIT_SECONDS = 3600.0


class PortAudioRetry:
    """How long to leave PortAudio alone: twice as long after each failed start.
    Safe from any thread: at worst two threads that change it at once cost a try."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._wait_seconds = FIRST_WAIT_SECONDS
        self._not_before: float | None = None

    def may_try(self) -> bool:
        not_before = self._not_before
        return not_before is None or self._clock() >= not_before

    def failed(self) -> None:
        """PortAudio did not start just now."""
        self._not_before = self._clock() + self._wait_seconds
        self._wait_seconds = min(2 * self._wait_seconds, LONGEST_WAIT_SECONDS)

    def start_over(self) -> None:
        """Something happened that can let PortAudio start: try it at once."""
        self._not_before = None
        self._wait_seconds = FIRST_WAIT_SECONDS
