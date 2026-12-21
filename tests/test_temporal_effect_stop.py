"""A temporal effect draws on a thread of its own, and stopping it does not wait
out that thread's sleep: the render thread or the loop is what would wait."""

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest
from typing_extensions import override

from ledfx.effects import Effect
from ledfx.effects.temporal import TemporalEffect
from ledfx.virtuals import Virtual
from tests.test_utilities.fake_ledfx import fake_ledfx


@Effect.no_registration
class CountingEffect(TemporalEffect):
    """Counts its loops, seconds_between_loops apart at the default speed."""

    NAME = "Counting"

    def __init__(self, seconds_between_loops: float) -> None:
        super().__init__(fake_ledfx(), self.config_model().model_validate({}))
        self._seconds_between_loops = seconds_between_loops
        self.loop_times: list[float] = []
        self.looped = threading.Semaphore(0)

    @override
    def on_activate(self, pixel_count: int) -> None:
        # Effect.activate calls the base's on_activate and then the effect's
        # own: without one here, the base's would run twice.
        pass

    @override
    def effect_loop(self) -> float:
        self.loop_times.append(time.perf_counter())
        self.looped.release()
        # The effect's own unit: 1 is a tenth of a second at speed 1.
        return self._seconds_between_loops * 10


@pytest.fixture
def virtual() -> MagicMock:
    return MagicMock(spec=Virtual, effective_pixel_count=8)


def effect_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "Effect: Counting"]


@pytest.fixture(autouse=True)
def no_thread_left() -> Iterator[None]:
    yield
    assert effect_threads() == []


@contextmanager
def running(effect: CountingEffect, virtual: MagicMock) -> Iterator[None]:
    """Stops the effect's thread when a check fails too: it would keep pytest
    from exiting."""
    effect.activate(virtual)
    try:
        yield
    finally:
        effect._deactivate()


def test_a_stop_does_not_wait_for_the_next_loop(virtual: MagicMock) -> None:
    effect = CountingEffect(seconds_between_loops=8)
    with running(effect, virtual):
        assert effect.looped.acquire(timeout=5)
        asked_at = time.perf_counter()

    assert time.perf_counter() - asked_at < 1
    assert effect_threads() == []


def test_an_effect_started_again_draws_on_one_thread(virtual: MagicMock) -> None:
    effect = CountingEffect(seconds_between_loops=0.01)
    with running(effect, virtual):
        pass
    loops_before = len(effect.loop_times)

    with running(effect, virtual):
        assert len(effect_threads()) == 1
        for _ in range(loops_before + 2):
            assert effect.looped.acquire(timeout=5)


@pytest.mark.parametrize("seconds_between_loops", [0.01, 0.1])
def test_loops_are_no_closer_than_the_speed_asks(
    virtual: MagicMock, seconds_between_loops: float
) -> None:
    effect = CountingEffect(seconds_between_loops)
    with running(effect, virtual):
        for _ in range(4):
            assert effect.looped.acquire(timeout=5)

    first, *_, last = effect.loop_times[:4]
    # Each sleep may end a hair early by this clock.
    assert last - first >= 3 * seconds_between_loops * 0.9
