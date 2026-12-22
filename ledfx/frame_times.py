"""How fast the lights are drawn, measured only while someone watches."""

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from ledfx.drawing import Standing
from ledfx.loop_thread import assert_loop_thread, call_on_loop

_LOGGER = logging.getLogger(__name__)

# How long a FrameTimes is about, at least.
PERIOD_S = 1.0
# A light that wasn't drawn for so long was off, or had no effect: the frame
# after that starts a new period.
PAUSE_S = 2.0


@dataclass(frozen=True)
class FrameTimes:
    """The frames of a virtual since the last one of these, about a second."""

    fps: float
    target_fps: int
    sends_frames: bool  # the last one went to the devices
    draw_s_average: float
    draw_s_min: float
    draw_s_max: float
    longest_gap_s: float  # from the start of a frame to the start of the next
    late_s_average: float  # from when a frame was due to its start
    late_s_max: float
    is_late_work: bool  # the last one was drawn on the lane for late work


@dataclass
class _Period:
    """The frames drawn since began. Only the thread that draws the virtual
    changes it."""

    began: float
    last_frame_began: float
    last_frame_ended: float
    draw_s: list[float] = field(default_factory=list)
    late_s: list[float] = field(default_factory=list)
    longest_gap_s: float = 0.0


@dataclass
class _Watched:
    """A virtual that is measured."""

    listeners: list[Callable[[FrameTimes], None]] = field(default_factory=list)
    period: _Period | None = None  # None until its first frame


class FrameTimer:
    """Measures the frames of the virtuals that someone watches.

    The thread that draws a virtual calls drew() for each frame. A virtual that
    nobody watches costs a lookup."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._watched: dict[str, _Watched] = {}  # changed on the loop only

    def watch(
        self, virtual_id: str, on_times: Callable[[FrameTimes], None]
    ) -> Callable[[], None]:
        """Call on_times, on the loop, about once a second while the virtual is
        drawn, until the returned function is called. A virtual that is deleted
        and made again is still watched. Loop only."""
        assert_loop_thread(self._loop)

        def listener(times: FrameTimes) -> None:  # one of its own for each watch()
            on_times(times)

        self._watched.setdefault(virtual_id, _Watched()).listeners.append(listener)

        def stop() -> None:
            assert_loop_thread(self._loop)
            watched = self._watched.get(virtual_id)
            if watched is None or listener not in watched.listeners:
                return
            watched.listeners.remove(listener)
            if not watched.listeners:
                del self._watched[virtual_id]

        return stop

    def is_watched(self, virtual_id: str) -> bool:
        return virtual_id in self._watched

    def drew(
        self,
        virtual_id: str,
        began: float,
        *,
        target_fps: int,
        sends_frames: bool,
        standing: Standing,
    ) -> None:
        """A frame of the virtual was drawn just now. began is the
        time.perf_counter() before it, and standing how the drawing keeps up
        with the virtual. Safe from the thread that draws it."""
        watched = self._watched.get(virtual_id)
        if watched is None:
            return
        ended = time.perf_counter()
        period = watched.period
        if period is None or began - period.last_frame_ended > PAUSE_S:
            watched.period = _Period(
                began, began, ended, [ended - began], [standing.late_by_s]
            )
            return
        period.longest_gap_s = max(
            period.longest_gap_s, began - period.last_frame_began
        )
        elapsed = began - period.began
        if elapsed >= PERIOD_S:
            times = FrameTimes(
                fps=len(period.draw_s) / elapsed,
                target_fps=target_fps,
                sends_frames=sends_frames,
                draw_s_average=sum(period.draw_s) / len(period.draw_s),
                draw_s_min=min(period.draw_s),
                draw_s_max=max(period.draw_s),
                longest_gap_s=period.longest_gap_s,
                late_s_average=sum(period.late_s) / len(period.late_s),
                late_s_max=max(period.late_s),
                is_late_work=standing.is_late_work,
            )
            call_on_loop(self._loop, self._tell, virtual_id, times)
            period = watched.period = _Period(began, began, ended)
        period.last_frame_began, period.last_frame_ended = began, ended
        period.draw_s.append(ended - began)
        period.late_s.append(standing.late_by_s)

    def _tell(self, virtual_id: str, times: FrameTimes) -> None:
        watched = self._watched.get(virtual_id)
        for listener in list(watched.listeners) if watched is not None else ():
            try:
                listener(times)
            except Exception:
                _LOGGER.exception("Could not say how fast %s is drawn", virtual_id)
