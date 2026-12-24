"""How much a client may send."""

import time


class Allowance:
    """So much a second, and at_once after a pause. What is over it is refused, and
    doesn't count."""

    def __init__(self, per_second: float, at_once: float) -> None:
        self._per_second = per_second
        self._at_once = at_once
        self._left = at_once
        self._seen_at = time.monotonic()

    def take(self, amount: float = 1) -> bool:
        """Whether amount may come now."""
        now = time.monotonic()
        earned = (now - self._seen_at) * self._per_second
        self._left = min(self._at_once, self._left + earned)
        self._seen_at = now
        if amount > self._left:
            return False
        self._left -= amount
        return True
