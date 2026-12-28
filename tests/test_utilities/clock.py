"""A clock that a test moves."""

from datetime import datetime, tzinfo

import pytest
from typing_extensions import override


class HandClock:
    """Stands still until a test sets now. It stands in for a function that
    returns the time, and for the time module's monotonic()."""

    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def monotonic(self) -> float:
        return self.now


def set_wall_clock(
    monkeypatch: pytest.MonkeyPatch, module: str, clock: HandClock
) -> None:
    """Have datetime.now() in this module of LedFx tell the clock's time, in seconds
    since 1970. For a test that needs two moments to differ, or to be the same: on
    Windows before Python 3.13 the real one moves in steps of 15.6 ms."""

    class SetByHand(datetime):
        @classmethod
        @override
        def now(cls, tz: tzinfo | None = None) -> "SetByHand":
            return cls.fromtimestamp(clock.now, tz)

    monkeypatch.setattr(f"{module}.datetime", SetByHand)
