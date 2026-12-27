"""What a light is on its way to, by the clock: to another effect or to none
(Transition), and to on or off (Switching). How two effects are mixed is in
ledfx/transitions.py."""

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
        starts_at: float = 0.0,
    ) -> None:
        # What is mixed with the light's effect; None if there is nothing to mix.
        self.leaving = leaving
        self.when_over = when_over
        # Calls when_over for a light that draws no last frame.
        self.timer: asyncio.TimerHandle | None = None
        self.is_drawn = False
        self._seconds = seconds
        self._first_step_s = first_step_s
        self._starts_at = starts_at
        self._began_at: float | None = None

    def progress(self, now: float) -> float:
        """From 0 to 1. The first frame begins it, as an effect can take long to
        start, and is a step of its own."""
        if self._began_at is None:
            self._began_at = now - self._first_step_s
        if self._seconds <= 0:
            return 1.0
        return min(self._starts_at + (now - self._began_at) / self._seconds, 1.0)


class Switching(Transition):
    """A light gets brighter or darker, whatever it draws meanwhile. Its frames stay
    as they are for the previews and for the lights that draw with them: only what
    goes to the LEDs is dimmed."""

    def __init__(
        self,
        level: float,
        seconds: float,
        *,
        on: bool,
        first_step_s: float,
        when_over: Callable[[], object] | None = None,
    ) -> None:
        super().__init__(
            None,
            seconds,
            first_step_s=first_step_s,
            when_over=when_over,
            starts_at=level if on else 1 - level,
        )
        self.on = on
        # How bright the frame is that is sent now, or was sent last, from 0 to 1.
        self.level = level

    def take_step(self, now: float) -> None:
        progress = self.progress(now)
        self.level = progress if self.on else 1 - progress

    def skip_to_its_end(self) -> None:
        """The next frame is the last one, and one that is being drawn is sent like
        it. Needs no lock."""
        self._starts_at = 1.0
        self.level = float(self.on)
