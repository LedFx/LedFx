import logging
import threading
import time
from collections.abc import Sequence
from typing import Annotated

import numpy as np
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.drawing import Drawn
from ledfx.effects import LONGEST_STEP_SECONDS, Effect

_LOGGER = logging.getLogger(__name__)

# Seconds from one step to the next at speed 1: 10 steps a second, and 100 at the
# highest speed, 10.
DEFAULT_RATE = 1.0 / 10.0

# How long a step may have run when deactivate no longer waits for it.
STEP_STOP_SECONDS = 1.0
# How long the drawing waits before it asks again, while a frame takes the first step.
FIRST_STEP_RETRY_S = 0.01
# Seconds between two log lines about steps that raise.
STEP_ERROR_LOG_INTERVAL_S = 5.0


@Effect.no_registration
class TemporalEffect(Effect):
    """An effect that changes with time on its own: effect_loop runs as steps
    on the drawing thread (ledfx/drawing.py), from on_activate until
    deactivate."""

    class Config(Effect.Config):
        speed: Annotated[CoercedFloat, InForms(help="How fast the effect moves.")] = (
            Field(1.0, description="Speed of the effect", ge=0.1, le=10)
        )

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)
        # One for the effect's whole life: adding it to the drawing again
        # does nothing.
        self._steps = Drawn(f"Effect {self.name}", self._planned_step, is_step=True)
        # Held for a step by the drawing, or by the frame that takes the first one.
        # They can be on two threads. Nobody waits for it.
        self._stepping = threading.Lock()
        self._first_step_was_early = False
        self._step_error_logged_at = float("-inf")
        # Whether a step still ran when deactivate gave up on it.
        self._step_outlived_stop = False
        # When the last step began and the pause it asked for, in seconds. None
        # before the first step.
        self._last_step: tuple[float, float] | None = None
        self._steps_passed = 1.0

    @property
    @override
    def own_draws(self) -> Sequence[Drawn]:
        return (self._steps,)

    @override
    def _render(self) -> None:
        """A frame that comes before the first step takes it, or would be black."""
        if self._last_step is None and self._stepping.acquire(blocking=False):
            try:
                if self._last_step is None and self._active:
                    self.step()
                    self._first_step_was_early = True
            finally:
                self._stepping.release()
        super()._render()

    def _planned_step(self) -> float:
        """Drawn.draw, on the drawing thread. Returns the seconds until the next step
        is due."""
        if not self._stepping.acquire(blocking=False):
            return FIRST_STEP_RETRY_S  # a frame takes the first one at this moment
        try:
            if self._first_step_was_early and self._last_step is not None:
                self._first_step_was_early = False
                started, pause = self._last_step
                return max(started + pause - time.perf_counter(), 0.001)
            return self.step()
        finally:
            self._stepping.release()

    def step(self) -> float:
        """Run effect_loop once, on the drawing thread. Returns the seconds
        until the next step is due. A step that raises is logged (at most
        every 5 s), and the effect goes on."""
        started = time.perf_counter()
        self._begin_step(started)
        try:
            # Treat the return value of the effect loop as a speed modifier
            # such that effects that are naturally faster or slower can have
            # a consistent feel.
            steps = self.effect_loop()
        except Exception:
            # Not of one that deactivate gave up on: it lost its pixels.
            if (
                not self._step_outlived_stop
                and started - self._step_error_logged_at >= STEP_ERROR_LOG_INTERVAL_S
            ):
                self._step_error_logged_at = started
                _LOGGER.exception("Effect %s: a step failed", self.name)
            steps = None
        if self._step_outlived_stop:
            self._step_outlived_stop = False
            if self._virtual is not None:
                # Started again since then: what this step drew may be for a
                # light of another size.
                self.pixels = np.zeros((self._virtual.effective_pixel_count, 3))
        if steps is None:
            steps = 1.0
        pause = steps * DEFAULT_RATE / self.config.speed
        self._last_step = (started, pause)
        # Accounting for a heavy step.
        return max(pause - (time.perf_counter() - started), 0.001)

    def _begin_step(self, now: float) -> None:
        """Work out steps_passed for the step that begins now."""
        if self._last_step is None:
            self._steps_passed = 1.0
            return
        last_started, pause = self._last_step
        most = pause + LONGEST_STEP_SECONDS
        self._steps_passed = min(now - last_started, most) / pause

    def effect_loop(self) -> float | None:
        """
        Triggered periodically based on the effect speed and
        any additional effect modifiers. Returns how many steps of the
        default rate to pause for, None for one.
        """

    @property
    def has_stepped(self) -> bool:
        """Whether it has something to show: until its first step on a light it is
        black. Safe from any thread."""
        return self._last_step is not None

    @property
    def steps_passed(self) -> float:
        """How many of its own steps the effect moves on by in this effect_loop:
        1 when it runs on time, and more when it is late. How often it runs is up
        to the speed, not to the frame rate of the light."""
        return self._steps_passed

    def on_activate(self, pixel_count):
        # Effect.activate calls this twice for an effect without an
        # on_activate of its own.
        self._last_step = None
        self._first_step_was_early = False
        # Only now: __init__ doesn't know the light. A draft's screen has no id.
        self._steps.light_id = getattr(self._virtual, "id", None)
        self._ledfx.drawing.add(self._steps)

    def deactivate(self):
        # The loop stops an effect that is replaced or has faded out, and may
        # hold the virtual's lock meanwhile: a step never takes it. Only a
        # step that runs at this moment is waited for.
        if not self._ledfx.drawing.remove(self._steps, STEP_STOP_SECONDS):
            self._step_outlived_stop = True
            _LOGGER.warning(
                "Effect %s: its step did not end within %.1f s",
                self.name,
                STEP_STOP_SECONDS,
            )

        super().deactivate()
