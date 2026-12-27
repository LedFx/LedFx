"""The change from one effect to another, or to none, while it is under way. How the
two are mixed is in ledfx/transitions.py."""

import asyncio
from collections.abc import Callable

from ledfx.effects import DummyEffect, Effect


class Transition:
    """The loop begins and ends it (Virtual._begin_transition, end_transition). The
    drawing thread asks for its progress, and says when its last frame is drawn."""

    def __init__(
        self,
        leaving: Effect | DummyEffect | None,
        seconds: float,
        *,
        first_step_s: float,
        when_over: Callable[[], object] | None = None,
    ) -> None:
        # What is mixed with the light's effect; None if there is nothing to mix.
        self.leaving = leaving
        self.when_over = when_over
        # Calls when_over for a light that draws no last frame.
        self.timer: asyncio.TimerHandle | None = None
        self.is_drawn = False
        self._seconds = seconds
        self._first_step_s = first_step_s
        self._began_at: float | None = None

    def progress(self, now: float) -> float:
        """From 0 to 1. The first frame begins it, as an effect can take long to
        start, and is a step of its own."""
        if self._began_at is None:
            self._began_at = now - self._first_step_s
        return min((now - self._began_at) / self._seconds, 1.0)
