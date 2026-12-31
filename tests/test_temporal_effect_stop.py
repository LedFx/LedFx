"""A temporal effect's steps run on the drawing thread, and stopping it does not
wait until the next step is due: the loop is what would wait."""

import logging
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest
from typing_extensions import override

from ledfx.effects import Effect
from ledfx.effects.temporal import TemporalEffect
from ledfx.virtuals import Virtual
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.logged import logged


@Effect.no_registration
class CountingEffect(TemporalEffect):
    """Counts its loops, seconds_between_loops apart at the default speed."""

    NAME = "Counting"

    def __init__(self, seconds_between_loops: float) -> None:
        super().__init__(fake_ledfx(), self.config_model().model_validate({}))
        self._seconds_between_loops = seconds_between_loops
        self.loop_times: list[float] = []
        self.looped = threading.Semaphore(0)
        # Raised by each step, when set.
        self.failure: Exception | None = None

    @override
    def effect_loop(self) -> float:
        self.loop_times.append(time.perf_counter())
        self.looped.release()
        if self.failure is not None:
            raise self.failure
        # The effect's own unit: 1 is a tenth of a second at speed 1.
        return self._seconds_between_loops * 10


@pytest.fixture
def virtual() -> MagicMock:
    return MagicMock(spec=Virtual, effective_pixel_count=8)


@contextmanager
def running(effect: CountingEffect, virtual: MagicMock) -> Generator[None, None, None]:
    """Stops the effect when a check fails too: its steps would go on."""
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


def test_an_effect_that_is_stopped_steps_no_more(virtual: MagicMock) -> None:
    effect = CountingEffect(seconds_between_loops=0.01)
    with running(effect, virtual):
        assert effect.looped.acquire(timeout=5)
    loops = len(effect.loop_times)

    time.sleep(0.05)

    assert len(effect.loop_times) == loops


def test_an_effect_started_again_steps_at_its_own_speed(virtual: MagicMock) -> None:
    effect = CountingEffect(seconds_between_loops=0.05)
    with running(effect, virtual):
        assert effect.looped.acquire(timeout=5)
    loops_before = len(effect.loop_times)
    while effect.looped.acquire(blocking=False):
        pass

    with running(effect, virtual):
        for _ in range(4):
            assert effect.looped.acquire(timeout=5)

    # Stepped once each time, not once for each time it was started.
    first, *_, last = effect.loop_times[loops_before : loops_before + 4]
    assert last - first >= 3 * 0.05 * 0.9


def test_a_step_that_raises_is_logged_and_the_effect_goes_on(
    virtual: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    effect = CountingEffect(seconds_between_loops=0.01)
    effect.failure = RuntimeError("an effect's bug")
    with (
        caplog.at_level(logging.ERROR, logger="ledfx.effects.temporal"),
        running(effect, virtual),
    ):
        for _ in range(3):
            assert effect.looped.acquire(timeout=5)

    assert len(logged(caplog, "ledfx.effects.temporal", logging.ERROR)) == 1


def test_a_step_that_outlives_a_stop_leaves_its_pixels_behind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The effect was started again meanwhile, on a light of another size."""
    monkeypatch.setattr("ledfx.effects.temporal.STEP_STOP_SECONDS", 0.05)
    effect = CountingEffect(seconds_between_loops=0.01)
    began, let_go = threading.Event(), threading.Event()

    def draws_what_it_read_before() -> None:
        pixels = effect.pixels
        if not began.is_set():
            began.set()
            let_go.wait(5)
        effect.pixels = pixels
        effect.looped.release()

    monkeypatch.setattr(effect, "effect_loop", draws_what_it_read_before)
    before, after = (MagicMock(spec=Virtual, effective_pixel_count=n) for n in (8, 5))
    effect.activate(before)
    assert began.wait(5)
    effect._deactivate()

    with running(effect, after):
        let_go.set()
        for _ in range(3):
            assert effect.looped.acquire(timeout=5)
        assert effect.pixels is not None
        assert effect.pixels.shape == (5, 3)


def test_a_faster_effect_steps_more_often(virtual: MagicMock) -> None:
    effect = CountingEffect(seconds_between_loops=1.0)
    assert effect.step() == pytest.approx(1.0, abs=0.09)
    effect.update_config({"speed": 4.0})
    assert effect.step() == pytest.approx(0.25, abs=0.09)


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
