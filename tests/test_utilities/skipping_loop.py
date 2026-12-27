"""An event loop whose clock skips the time in which nothing happens, for a test of
something that waits for seconds."""

import asyncio
import selectors
from collections.abc import Coroutine
from typing import TypeVar

from typing_extensions import override

T = TypeVar("T")


class _SkippingSelector(selectors.DefaultSelector):
    """Moves the clock to the next timer in place of waiting for it."""

    now = 0.0

    @override
    def select(
        self, timeout: float | None = None
    ) -> list[tuple[selectors.SelectorKey, int]]:
        if timeout is None:  # no timer: only a thread or a socket can go on
            return super().select()
        ready = super().select(0)
        if not ready:
            self.now += timeout
        return ready


class _SkippingLoop(asyncio.SelectorEventLoop):
    def __init__(self) -> None:
        self._clock = _SkippingSelector()
        super().__init__(self._clock)

    @override
    def time(self) -> float:
        return self._clock.now


def run_skipping(work: Coroutine[object, object, T]) -> T:
    """asyncio.run, with the clock of the loop at 0 when it starts. Not for work with
    threads: the clock doesn't wait for them."""
    with asyncio.Runner(loop_factory=_SkippingLoop) as runner:
        return runner.run(work)
