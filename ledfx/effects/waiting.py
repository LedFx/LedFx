"""What an effect has heard and not shown yet.

An effect hears each block of audio and shows it in its next frame. It goes on
hearing while its light isn't drawn: a paused one, or one with a draft on top.
"""

from collections import deque

from ledfx.effects import LONGEST_STEP_SECONDS, USUAL_FRAME_RATE

# As many blocks of audio as steps in the longest frame.
MOST_BLOCKS_WAITING = int(LONGEST_STEP_SECONDS * USUAL_FRAME_RATE)


class WaitingHits:
    """The hits heard, until a frame shows them. The audio thread adds them, and
    the thread that draws takes them. Times are on the clock of Effect.now."""

    def __init__(self) -> None:
        self._heard_at: deque[float] = deque(maxlen=MOST_BLOCKS_WAITING)

    def __len__(self) -> int:
        return len(self._heard_at)

    def add(self, heard_at: float) -> None:
        self._heard_at.append(heard_at)

    def take(self, now: float) -> bool:
        """Whether there is a hit for the frame drawn now: the oldest, which waits
        no longer. Each frame gets one. Hits from before the longest frame are
        dropped: a light that wasn't drawn doesn't catch up on them."""
        while self._heard_at:
            if now - self._heard_at.popleft() <= LONGEST_STEP_SECONDS:
                return True
        return False
