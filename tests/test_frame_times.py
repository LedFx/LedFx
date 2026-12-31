"""How fast a virtual is drawn is measured while someone watches."""

import asyncio
import logging
from collections.abc import Iterator
from typing import cast
from unittest.mock import MagicMock

import pytest

from ledfx import frame_times
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import VirtualConfig
from ledfx.drawing import ON_TIME, Standing
from ledfx.frame_times import FrameTimer, FrameTimes
from ledfx.virtuals import Virtual
from tests.test_utilities.fake_loop import FakeLoop
from tests.test_utilities.logged import logged
from tests.test_utilities.virtuals_core import cfg, running_core

# Times that a float holds exactly.
QUICK, SLOW = 1 / 512, 1 / 256


class Drawing:
    """Draws the virtual "strip", with a clock of its own."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = 100.0
        monkeypatch.setattr(frame_times.time, "perf_counter", lambda: self.now)
        self.loop = FakeLoop()
        self.timer = FrameTimer(cast(asyncio.AbstractEventLoop, self.loop))

    def frames(
        self, count: int, *, every: float, taking: float, standing: Standing = ON_TIME
    ) -> None:
        for _ in range(count):
            began = self.now
            self.now += taking
            self.timer.drew(
                "strip", began, target_fps=60, sends_frames=True, standing=standing
            )
            self.now = began + every
        self.loop.run_ready()


@pytest.fixture
def drawing(monkeypatch: pytest.MonkeyPatch) -> Drawing:
    return Drawing(monkeypatch)


def test_a_second_of_frames(drawing: Drawing) -> None:
    told: list[FrameTimes] = []
    drawing.timer.watch("strip", told.append)

    drawing.frames(5, every=0.125, taking=QUICK)
    drawing.frames(4, every=0.125, taking=SLOW)

    assert told == [
        FrameTimes(
            fps=8,
            target_fps=60,
            sends_frames=True,
            draw_s_average=(5 * QUICK + 3 * SLOW) / 8,
            draw_s_min=QUICK,
            draw_s_max=SLOW,
            longest_gap_s=0.125,
            late_s_average=0,
            late_s_max=0,
            is_late_work=False,
        )
    ]


def test_how_late_the_frames_of_a_second_began(drawing: Drawing) -> None:
    told: list[FrameTimes] = []
    drawing.timer.watch("strip", told.append)
    late = Standing(is_late_work=False, late_by_s=SLOW)
    later = Standing(is_late_work=True, late_by_s=2 * SLOW)

    drawing.frames(6, every=0.125, taking=QUICK, standing=late)
    drawing.frames(2, every=0.125, taking=QUICK, standing=later)
    drawing.frames(9, every=0.125, taking=QUICK)

    assert [(times.late_s_average, times.late_s_max) for times in told] == [
        (1.25 * SLOW, 2 * SLOW),
        (0, 0),
    ]


def test_a_light_is_late_work_if_its_last_frame_was(drawing: Drawing) -> None:
    told: list[FrameTimes] = []
    drawing.timer.watch("strip", told.append)
    slow = Standing(is_late_work=True, late_by_s=0)

    drawing.frames(4, every=0.125, taking=QUICK)
    drawing.frames(8, every=0.125, taking=QUICK, standing=slow)
    drawing.frames(5, every=0.125, taking=QUICK)

    assert [times.is_late_work for times in told] == [True, False]


def test_each_second_is_measured_afresh(drawing: Drawing) -> None:
    told: list[FrameTimes] = []
    drawing.timer.watch("strip", told.append)
    drawing.frames(8, every=0.125, taking=SLOW)
    drawing.frames(17, every=0.0625, taking=QUICK)
    assert [times.fps for times in told] == [8, 16]
    assert told[1].draw_s_max == QUICK
    assert told[1].longest_gap_s == 0.0625


def test_a_light_that_takes_seconds_for_a_frame_is_measured(drawing: Drawing) -> None:
    """Such a light is the one that somebody looks at."""
    told: list[FrameTimes] = []
    drawing.timer.watch("strip", told.append)
    drawing.frames(3, every=4, taking=3.9)
    assert [times.fps for times in told] == [0.25, 0.25]


def test_a_pause_is_not_a_slow_frame(drawing: Drawing) -> None:
    told: list[FrameTimes] = []
    drawing.timer.watch("strip", told.append)
    drawing.frames(4, every=0.125, taking=QUICK)
    drawing.now += 60  # off, and on again
    drawing.frames(9, every=0.125, taking=QUICK)
    assert [times.fps for times in told] == [8]


def test_nobody_hears_of_it_after_the_end(drawing: Drawing) -> None:
    first: list[FrameTimes] = []
    second: list[FrameTimes] = []
    stop = drawing.timer.watch("strip", first.append)
    drawing.timer.watch("strip", second.append)
    stop()
    stop()  # a second time does nothing
    drawing.frames(9, every=0.125, taking=QUICK)
    assert (len(first), len(second)) == (0, 1)


def test_one_who_fails_does_not_cost_the_others_theirs(
    drawing: Drawing, caplog: pytest.LogCaptureFixture
) -> None:
    def fail(times: FrameTimes) -> None:
        raise RuntimeError("broken")

    told: list[FrameTimes] = []
    drawing.timer.watch("strip", fail)
    drawing.timer.watch("strip", told.append)
    drawing.frames(9, every=0.125, taking=QUICK)
    assert len(told) == 1
    (error,) = logged(caplog, "ledfx.frame_times", logging.ERROR)
    assert "strip" in error.getMessage()


def test_the_last_who_ends_ends_the_measuring(drawing: Drawing) -> None:
    stops = [drawing.timer.watch("strip", lambda times: None) for _ in range(2)]
    stops[0]()
    assert drawing.timer.is_watched("strip")
    stops[1]()
    assert not drawing.timer.is_watched("strip")


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def drawn(ledfx: MagicMock, virtual: Virtual) -> dict[str, object]:
    """What a virtual says of one frame."""
    ledfx.frame_timer = MagicMock(spec=FrameTimer)
    virtual.assemble_frame()
    ledfx.frame_timer.drew.assert_called_once()
    call = ledfx.frame_timer.drew.call_args
    assert call.args[0] == virtual.id
    return dict(call.kwargs)


def test_a_virtual_says_when_its_frames_go_nowhere(ledfx: MagicMock) -> None:
    bird = ledfx.virtuals.get_or_raise(VirtualId("dj bird"))
    ledfx.virtuals.set_effect(bird.id, "single_color", cfg({}))
    assert drawn(ledfx, bird)["target_fps"] == bird.refresh_rate
    assert drawn(ledfx, bird)["sends_frames"] is True
    bird._paused = True
    assert drawn(ledfx, bird)["sends_frames"] is False
    bird._paused = False
    ledfx.virtuals.set_config(bird.id, VirtualConfig(name="Bird", preview_only=True))
    assert drawn(ledfx, bird)["sends_frames"] is False


def test_a_virtual_says_how_the_drawing_keeps_up_with_it(ledfx: MagicMock) -> None:
    bird = ledfx.virtuals.get_or_raise(VirtualId("dj bird"))
    ledfx.virtuals.set_effect(bird.id, "single_color", cfg({}))
    late = Standing(is_late_work=True, late_by_s=SLOW)
    # Only this: the real drawing has to end the effect's steps.
    ledfx.drawing.standing = MagicMock(return_value=late)
    assert drawn(ledfx, bird)["standing"] == late
    ledfx.drawing.standing.assert_called_once_with(bird._frames)
