"""A clock that a test moves."""


class HandClock:
    """Stands still until a test sets now. It stands in for a function that
    returns the time, and for the time module's monotonic()."""

    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def monotonic(self) -> float:
        return self.now
