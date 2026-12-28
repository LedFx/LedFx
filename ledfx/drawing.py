"""One thread that draws every light: each active virtual's frames, each
time-based effect's steps, and anything else that draws (Drawn).

A drawing thread keeps what is due when, draws the most overdue first, and
asks it when it is due again. Many threads that each draw one light queue for
Python's interpreter lock, and with enough lights the queueing costs more
than the drawing. One thread does not. A device whose sends can wait sends
from a thread of its own (ledfx/devices/frame_sender.py), so a frame never
waits for one.

A slow light must not hold up the others. What takes QUICK_DRAW_S or longer to
draw on average moves to a second lane, with one thread for late work, and is
tried on the main lane again a while later. Several lights that are quicker than
that can still be too much for one thread together: then the costliest of them
moves too. A draw may also not end at all: a
watch notices one that has taken HANG_AFTER_S, and gives its lane a new thread,
while the old one finishes that draw. So there are never more than two drawing
threads, plus one for each draw that hangs at that moment. See
docs/developer/threading_model.md.
"""

import enum
import heapq
import itertools
import logging
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from ledfx.windows_tick import short_tick

_LOGGER = logging.getLogger(__name__)

# A draw that takes this long hangs: its lane gets a new thread.
HANG_AFTER_S = 0.1
# The watch looks a second time this much later: the whole process may have
# stood still, not the draw.
LOOK_AGAIN_AFTER_S = 0.005
# How often the watch looks while something is drawn.
WATCH_EVERY_S = 0.02
# A draw that took less than this is quick. What takes longer is late work: the
# others would wait this long for each frame.
QUICK_DRAW_S = 0.025
# It is the average that counts, as a computer has something else to do at times:
# each draw is this much of it, and one longer than
# HANG_AFTER_S counts as that long. So one draw alone never makes a quick light
# late work, nor do a few slow ones in a row, and a light at 80 ms is late work
# with its fourth. The price: a light that hangs now and then, but less often than
# about every sixth draw, stays here and holds up the others each time.
SHARE_OF_ONE_DRAW = 0.1
# Late work goes back to the main lane after this long, however slow it is: two
# threads that draw wait for each other's interpreter lock, and a frame of 7 ms
# has taken 90 ms there...
LATE_FOR_S = 2.0
# ...and is late for twice as long as before if it is slow again this soon after
# that...
STILL_SLOW_WITHIN_S = 1.0
# ...up to this.
LATE_FOR_AT_MOST_S = 600.0
# How long after one the next goes back: several slow frames in a row would hold
# up the others for all of them.
BACK_APART_S = 0.5
# When the main lane has been behind for this long (see LONGEST_PAUSE_BEHIND_S), its
# costliest light becomes late work too, and the next one this much later, if that
# wasn't enough. But not a light that takes less than WORTH_MOVING_S on average, as
# many small lights are quickest on one thread...
MAKE_ROOM_AFTER_S = 0.5
WORTH_MOVING_S = 0.004
# ...nor while the frames begin less late than this on average, a quarter of the
# time between two at 60 fps: that costs less than one more thread that computes.
# Each draw is SHARE_OF_ONE_WAIT of the average.
LATE_ENOUGH_S = 0.004
SHARE_OF_ONE_WAIT = 0.02
# The longest sleep while something is due later: a wait on a condition is
# only good to about 16 ms on Windows, a sleep to about 1 ms.
LONGEST_SLEEP_S = 0.02
# How long a thread may keep Python's interpreter lock while another waits for it
# (LedFxCore sets it; Python's own is 5 ms). A frame gives the lock up when it
# sends, and gets it back this much later while late work computes: with twelve
# lights and 5 ms, that was 60 ms for one frame of each. On Windows it takes
# short_tick() too, or the wait is up to 15.6 ms.
SWITCH_INTERVAL_S = 0.001
# How long after a draw that raised it is due again.
AFTER_AN_ERROR_S = 0.1
# A lane is behind while it never has longer than this to wait (a light that
# takes longer than its frame rate allows is due again 1 ms after a frame)...
LONGEST_PAUSE_BEHIND_S = 0.0015
# ...and that it spent at least this share of the time drawing: an effect may
# ask for a step every ms.
SHARE_DRAWING_BEHIND = 0.8
# That may be so while each light still has its frame rate. There is a warning when,
# for this long, a lane had no time to spare: when it only ever waited for a light
# that is too slow by itself. That one is due again after the shortest pause.
WARN_AFTER_S = 10.0
SHORTEST_PAUSE_S = 0.001
# Seconds between two warnings about it.
BEHIND_LOG_INTERVAL_S = 600.0
# Seconds between two log lines about the same Drawn raising.
ERROR_LOG_INTERVAL_S = 5.0
# The same for one that hangs: each has a whole stack, and a light may hang with
# every frame.
HANG_LOG_INTERVAL_S = 600.0


def _stack_of(thread: threading.Thread) -> str:
    """Where thread is now, for the log; empty once it has ended."""
    if thread.ident is None:
        return ""
    frame = sys._current_frames().get(thread.ident)
    return "".join(traceback.format_stack(frame)) if frame else ""


class WhenItHangs(enum.Enum):
    """What happens to a Drawn whose draw hangs."""

    # The others go on without it. Its next draw waits until this one has ended,
    # and it counts as a slow one.
    MOVES = "moves"
    # It is dropped: it isn't drawn again, and its on_dropped is called.
    IS_DROPPED = "is dropped"


@dataclass(eq=False)
class Drawn:
    """Something the drawing thread draws.

    draw draws one frame or one step, and returns the seconds until it is due
    again, counted from when it returns, or None when it is done. It runs on a
    drawing thread and must not wait for long: not for a lock the loop may
    hold while it waits for the drawing (take Virtual.lock with a try), nor
    for a device (a device whose sends can wait has a sender thread).

    on_dropped is called on the watch's thread when a Drawn that IS_DROPPED
    hangs; it must return at once (hand the news to the loop)."""

    name: str
    draw: Callable[[], float | None]
    when_it_hangs: WhenItHangs = WhenItHangs.MOVES
    on_dropped: Callable[[], None] | None = None
    # When the drawing last logged a hang of it. One that takes its place, as its
    # draw still hangs, is a copy (dataclasses.replace), and goes on from there.
    hang_logged_at: float = float("-inf")


@dataclass(frozen=True)
class Standing:
    """How the drawing keeps up with a Drawn."""

    # Whether it is on the lane for late work, as its draws are slow or the main
    # lane was behind.
    is_late_work: bool
    # How long after it was due the draw that runs now began; 0 while none runs.
    late_by_s: float


ON_TIME = Standing(is_late_work=False, late_by_s=0.0)


class _LaneName(enum.Enum):
    MAIN = "Drawing"
    LATE = "Drawing late work"


@dataclass(eq=False)
class _Entry:
    """A Drawn on the list, and where it stands. Changed under the lock."""

    drawn: Drawn
    lane: _LaneName
    due: float
    # Bumped whenever the entry is pushed: older heap items are stale.
    pushed: int = 0
    # Whether it should still be drawn (remove clears it).
    wanted: bool = True
    # When its draw began, while one runs, and the thread drawing it.
    drawing_since: float | None = None
    drawing_on: threading.Thread | None = None
    # When it last became late work, and for how long.
    late_since: float = float("-inf")
    late_for: float = LATE_FOR_S
    # When it last came back.
    back_since: float = float("-inf")
    # How long its draws take on average, in seconds, wherever they run.
    average: float = 0.0
    # Whether its last draw took all the time that its frame rate allows.
    fills_its_time: bool = False
    # Whether it was added again after a remove, while its draw still runs.
    added_again: bool = False
    # When it last logged an error.
    error_logged_at: float = float("-inf")

    @property
    def is_slow(self) -> bool:
        """By itself, and not only too much together with others."""
        return self.average >= QUICK_DRAW_S


@dataclass(eq=False)
class _Lane:
    """The work one drawing thread does: a heap of (due, order, pushed, entry)."""

    name: _LaneName
    heap: list[tuple[float, int, int, _Entry]] = field(default_factory=list)
    thread: threading.Thread | None = None
    # How many threads this lane has had, to name the next one.
    threads_started: int = 0
    # Since when it has been behind, and how long it has drawn since.
    behind_since: float | None = None
    drew_for: float = 0.0
    # How late its draws begin, on average.
    late_by: float = 0.0
    # Since when it has had no time to spare, and when it last warned about that.
    no_time_since: float | None = None
    behind_logged_at: float = float("-inf")


class Drawing:
    """The drawing threads of one LedFx core. Safe from any thread.

    Its lock is a leaf: it is never held while something is drawn."""

    def __init__(
        self,
        clock: Callable[[], float] = time.perf_counter,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        # What the drawing threads tell the time and wait with: a test moves
        # a clock of its own. The watch waits in real time.
        self._clock = clock
        self._sleep = sleep
        self._changed = threading.Condition()
        self._entries: dict[Drawn, _Entry] = {}
        self._lanes = {name: _Lane(name) for name in _LaneName}
        self._order = itertools.count()
        self._watch: threading.Thread | None = None
        self._stopped = False
        # What a thread waits for when it can't sleep: it never comes.
        self._never = threading.Event()
        self._told_of_no_sleep = False
        # When a thread last logged an error of its own.
        self._error_logged_at = float("-inf")
        # When something late last went back to the main lane.
        self._last_back = float("-inf")

    def add(self, drawn: Drawn) -> None:
        """Draw drawn from now on, the first time at once. Adding it again
        does nothing; one taken off while its draw still runs comes back once
        that draw ends. Does nothing once the drawing has stopped."""
        with self._changed:
            if self._stopped:
                return
            entry = self._entries.get(drawn)
            if entry is not None:
                entry.wanted = True
                # The draw that runs now may just have found that it is done.
                entry.added_again = entry.drawing_since is not None
                return
            entry = _Entry(drawn, _LaneName.MAIN, self._clock())
            self._push(entry)
            # Only now: if no thread would start, it can be added again.
            self._entries[drawn] = entry
            self._changed.notify_all()

    def remove(self, drawn: Drawn, timeout: float) -> bool:
        """Draw drawn no more. When its draw runs at that moment, wait for it
        to end, at most until it has run for timeout seconds: one that has hung
        for longer isn't waited for. Returns whether no draw of it runs any
        more: one that hangs ends unseen, and drawn isn't drawn again."""
        return not self.remove_all([drawn], timeout)

    def remove_all(self, all_drawn: Iterable[Drawn], timeout: float) -> list[Drawn]:
        """remove for several, which are waited for at the same time: at most
        timeout seconds, however many hang. Returns those whose draw still runs."""
        with self._changed:
            running: list[_Entry] = []
            for drawn in all_drawn:
                entry = self._entries.get(drawn)
                if entry is None:
                    continue
                entry.wanted = False
                if entry.drawing_since is None:
                    del self._entries[drawn]
                elif entry.drawing_on is not threading.current_thread():
                    running.append(entry)
                # Else drawn takes itself off while it draws: it ends with this draw.
            # Worked out again whenever a draw ends: one that hangs doesn't keep the
            # caller waiting for as long as another one, which had just begun, could.
            while running:
                running = [e for e in running if e.drawing_since is not None]
                wait = max((timeout - self._has_run_for(e) for e in running), default=0)
                if wait <= 0:
                    break
                self._changed.wait(wait)
            return [entry.drawn for entry in running]

    def has_run_for(self, drawn: Drawn) -> float:
        """How long the draw of drawn that runs now has taken, in seconds; 0 while
        none runs. Doesn't take the lock: a change for all lights asks for each of
        them, and would wait for the drawing threads each time."""
        entry = self._entries.get(drawn)
        return 0.0 if entry is None else self._has_run_for(entry)

    def _has_run_for(self, entry: _Entry) -> float:
        since = entry.drawing_since
        return 0.0 if since is None else self._clock() - since

    def draws_something_else(self, drawn: Drawn) -> None:
        """How slow drawn was says nothing about it any more: if it is late work, it
        is tried on the main lane again within LATE_FOR_S."""
        with self._changed:
            entry = self._entries.get(drawn)
            if entry is not None:
                entry.late_for = LATE_FOR_S

    def is_drawn(self, drawn: Drawn) -> bool:
        """Whether drawn is on the list (or its last draw still runs)."""
        with self._changed:
            return drawn in self._entries

    def standing(self, drawn: Drawn) -> Standing:
        """How the drawing keeps up with drawn; ON_TIME if it isn't on the list.
        For its own draw, which alone knows how late it began."""
        with self._changed:
            entry = self._entries.get(drawn)
            if entry is None:
                return ON_TIME
            since = entry.drawing_since
            return Standing(
                is_late_work=entry.lane is _LaneName.LATE,
                late_by_s=0.0 if since is None else since - entry.due,
            )

    def stop(self, timeout: float) -> bool:
        """Draw nothing from now on: take everything off, and wait, at most
        timeout seconds, for the draws that run. Returns whether they ended.
        The threads are daemons: a draw that still hangs ends with LedFx."""
        with self._changed:
            self._stopped = True
            for drawn, entry in list(self._entries.items()):
                entry.wanted = False
                if entry.drawing_since is None:
                    del self._entries[drawn]
            self._changed.notify_all()
            return self._changed.wait_for(lambda: not self._entries, timeout)

    def thread_count(self) -> int:
        """The drawing threads running now, the watch not counted."""
        with self._changed:
            threads = {lane.thread for lane in self._lanes.values()}
            threads |= {entry.drawing_on for entry in self._entries.values()}
            threads.discard(None)
            return len(threads)

    # On the drawing threads.

    def _push(self, entry: _Entry) -> None:
        """Put entry on its lane's heap, and see that the lane has a thread.
        The caller holds the lock."""
        entry.pushed += 1
        lane = self._lanes[entry.lane]
        heapq.heappush(lane.heap, (entry.due, next(self._order), entry.pushed, entry))
        if lane.thread is None:
            self._start_thread(lane)
        if self._watch is None:
            watch = threading.Thread(
                name="Drawing watch",
                target=self._keep_running,
                args=(self._run_watch,),
                daemon=True,
            )
            watch.start()
            self._watch = watch

    def _start_thread(self, lane: _Lane) -> None:
        """Give lane a new thread, or raise RuntimeError if the computer can't start
        one. The caller holds the lock."""
        lane.threads_started += 1
        lane.behind_since = lane.no_time_since = None
        name = lane.name.value
        if lane.threads_started > 1:
            name = f"{name} {lane.threads_started}"
        thread = threading.Thread(
            name=name,
            target=self._keep_running,
            args=(lambda: self._run(lane),),
            daemon=True,
        )
        thread.start()
        lane.thread = thread

    def _keep_running(self, run: Callable[[], None]) -> None:
        """What each thread does: run, until that returns. Without its thread, the
        lights of a lane would stand still until LedFx starts again, so an error is
        logged, and the thread goes on."""
        while True:
            try:
                return run()
            except Exception:
                now = self._clock()
                if now - self._error_logged_at >= ERROR_LOG_INTERVAL_S:
                    self._error_logged_at = now
                    name = threading.current_thread().name
                    _LOGGER.exception("%s: an error, and it goes on", name)
                self._never.wait(AFTER_AN_ERROR_S)

    def _rest(self, sleep: Callable[[float], None], seconds: float) -> None:
        """sleep, or wait without it: Windows may be out of what a sleep needs."""
        try:
            sleep(seconds)
        except OSError as error:
            if not self._told_of_no_sleep:
                self._told_of_no_sleep = True
                _LOGGER.warning(
                    "This computer refused a pause between two frames, as it may do "
                    "when its resources run out: %s. The lights go on.",
                    error,
                )
            self._never.wait(seconds)

    def _next(self, lane: _Lane) -> _Entry | None:
        """The entry due first on lane, its stale heap items dropped. The
        caller holds the lock."""
        while lane.heap:
            _, _, pushed, entry = lane.heap[0]
            current = (
                entry.pushed == pushed
                and entry.lane is lane.name
                and entry.drawing_since is None
                and self._entries.get(entry.drawn) is entry
            )
            if current and entry.wanted:
                return entry
            heapq.heappop(lane.heap)
            if current and not entry.wanted:
                del self._entries[entry.drawn]
                self._changed.notify_all()
        return None

    def _run(self, lane: _Lane) -> None:
        me = threading.current_thread()
        while True:
            with self._changed:
                if lane.thread is not me:
                    return
                entry = self._next(lane)
                if entry is None or self._stopped:
                    lane.thread = None
                    return
                now = self._clock()
                wait = entry.due - now
                if wait <= 0:
                    heapq.heappop(lane.heap)
                    entry.drawing_since, entry.drawing_on = now, me
                elif wait > LONGEST_PAUSE_BEHIND_S:
                    lane.behind_since = None
                if wait > 0 and not entry.fills_its_time:
                    lane.no_time_since = None
            if wait > 0:
                self._rest(self._sleep, min(wait, LONGEST_SLEEP_S))
                continue
            due_in = self._draw(entry, now)
            with self._changed:
                if lane.thread is me:
                    self._warn_if_behind(lane, now, self._clock())
                    lane.late_by += SHARE_OF_ONE_WAIT * (-wait - lane.late_by)
                self._drawn(entry, now, due_in)
                if lane.thread is me and lane.name is _LaneName.MAIN:
                    self._make_room(lane)

    def _draw(self, entry: _Entry, began: float) -> float | None:
        try:
            return entry.drawn.draw()
        except BaseException:  # a panic in a library is no Exception
            if began - entry.error_logged_at >= ERROR_LOG_INTERVAL_S:
                entry.error_logged_at = began
                _LOGGER.exception("%s: drawing failed", entry.drawn.name)
            return AFTER_AN_ERROR_S

    def _drawn(self, entry: _Entry, began: float, due_in: float | None) -> None:
        """entry's draw has ended: put it back on the list, or take it off. The
        caller holds the lock."""
        ended = self._clock()
        took = min(ended - began, HANG_AFTER_S)
        entry.average += SHARE_OF_ONE_DRAW * (took - entry.average)
        entry.drawing_since = entry.drawing_on = None
        self._changed.notify_all()
        if due_in is None and entry.added_again:
            due_in = 0.0  # it was done before it was added again
        entry.added_again = False
        if due_in is None or not entry.wanted or self._stopped:
            if self._entries.get(entry.drawn) is entry:
                del self._entries[entry.drawn]
            return
        entry.due = ended + due_in
        took_most_of_it = took >= SHARE_DRAWING_BEHIND * (took + due_in)
        entry.fills_its_time = due_in <= SHORTEST_PAUSE_S and took_most_of_it
        if entry.lane is _LaneName.LATE:
            had_its_time = ended - entry.late_since >= entry.late_for
            if had_its_time and ended - self._last_back >= BACK_APART_S:
                entry.lane = _LaneName.MAIN
                entry.back_since = self._last_back = ended
                # On the edge, if it was slow: its first draw decides.
                entry.average = min(entry.average, QUICK_DRAW_S)
        elif entry.is_slow:
            # If this draw hung, the main lane went on without it already, on a new
            # thread.
            self._make_late(entry, began, ended)
        self._push(entry)

    def _make_late(self, entry: _Entry, slow_at: float, now: float) -> None:
        """The caller holds the lock, and pushes entry."""
        still_slow = slow_at - entry.back_since < STILL_SLOW_WITHIN_S
        entry.late_for = (
            min(2 * entry.late_for, LATE_FOR_AT_MOST_S) if still_slow else LATE_FOR_S
        )
        entry.lane, entry.late_since = _LaneName.LATE, now

    def _make_room(self, lane: _Lane) -> None:
        """Make the costliest light on lane late work if lane is behind, so that the
        others get their frames. The caller holds the lock."""
        now = self._clock()
        if (
            self._behind_for(lane, now) < MAKE_ROOM_AFTER_S
            or lane.late_by < LATE_ENOUGH_S
        ):
            return
        waiting = [
            entry
            for entry in self._entries.values()
            if entry.lane is lane.name and entry.drawing_since is None
        ]
        if len(waiting) < 2:
            return  # nobody waits for it
        if any(entry.is_slow for entry in waiting):
            return  # it is only tried here: its next draw decides
        may_go = [entry for entry in waiting if entry.average >= WORTH_MOVING_S]
        if not may_go:
            return
        costliest = max(may_go, key=lambda entry: entry.average)
        self._make_late(costliest, now, now)
        self._push(costliest)
        lane.behind_since = None

    def _behind_for(self, lane: _Lane, now: float) -> float:
        """How long lane has been behind; 0 if it isn't. The caller holds the lock."""
        if lane.behind_since is None:
            return 0.0
        behind_for = now - lane.behind_since
        was_busy = lane.drew_for >= SHARE_DRAWING_BEHIND * behind_for
        return behind_for if was_busy else 0.0

    def _warn_if_behind(self, lane: _Lane, began: float, ended: float) -> None:
        """Warn once lane has had no time to spare for WARN_AFTER_S; a draw on it went
        from began to ended. The caller holds the lock."""
        if lane.behind_since is None:
            lane.behind_since, lane.drew_for = began, 0.0
        lane.drew_for += ended - began
        if lane.no_time_since is None:
            lane.no_time_since = began
        behind_for = ended - lane.no_time_since
        if (
            behind_for < WARN_AFTER_S
            or ended - lane.behind_logged_at < BEHIND_LOG_INTERVAL_S
        ):
            return
        lane.behind_logged_at = ended
        if lane.name is _LaneName.LATE:
            late = [e.drawn.name for e in self._entries.values() if e.lane is lane.name]
            _LOGGER.warning(
                "Too slow to draw for their frame rates, for %.0f s now: %s. A simpler "
                "effect, fewer pixels or a lower frame rate help.",
                behind_for,
                ", ".join(sorted(late)),
            )
            return
        _LOGGER.warning(
            "This computer can't draw the lights as fast as their frame rates ask: "
            "for %.0f s, all of them have been slower. Fewer lights at once, lower "
            "frame rates or simpler effects on the largest lights help.",
            behind_for,
        )

    # On the watch's thread.

    def _run_watch(self) -> None:
        # It runs for as long as something is drawn.
        with short_tick():
            while self._is_drawing():
                self._look_for_hangs()

    def _is_drawing(self) -> bool:
        """Whether the watch goes on. If not, the next Drawn starts a new one."""
        with self._changed:
            if self._entries and not self._stopped:
                return True
            self._watch = None
            return False

    def _look_for_hangs(self) -> None:
        with self._changed:
            for lane in self._lanes.values():
                # Its thread could not be started when it got work.
                if lane.thread is None and self._next(lane) is not None:
                    self._start_thread(lane)
            hanging = self._hanging()
        if not hanging:
            self._rest(time.sleep, WATCH_EVERY_S)
            return
        self._rest(time.sleep, LOOK_AGAIN_AFTER_S)
        with self._changed:
            for entry, since in hanging:
                if entry.drawing_since == since:
                    self._hangs(entry)

    def _hanging(self) -> list[tuple[_Entry, float]]:
        """The draws on a lane's own thread that have taken HANG_AFTER_S, and
        when each began. The caller holds the lock."""
        now = self._clock()
        found = []
        for entry in self._entries.values():
            since, thread = entry.drawing_since, entry.drawing_on
            if (
                since is not None
                and now - since >= HANG_AFTER_S
                and thread is self._lanes[entry.lane].thread
            ):
                found.append((entry, since))
        return found

    def _hangs(self, entry: _Entry) -> None:
        """entry's draw hangs: log it with its stack, at most every
        HANG_LOG_INTERVAL_S, and give its lane a new thread. The caller holds
        the lock."""
        # First: if that fails, the watch tries it again.
        self._start_thread(self._lanes[entry.lane])
        thread = entry.drawing_on
        stack = _stack_of(thread) if thread else ""
        drawn = entry.drawn
        if drawn.when_it_hangs is WhenItHangs.IS_DROPPED:
            _LOGGER.warning(
                "%s has drawn for %.1f s: it is dropped. Its stack:\n%s",
                drawn.name,
                HANG_AFTER_S,
                stack,
            )
            entry.wanted = False
            if drawn.on_dropped is not None:
                drawn.on_dropped()
        elif self._clock() - drawn.hang_logged_at >= HANG_LOG_INTERVAL_S:
            drawn.hang_logged_at = self._clock()
            _LOGGER.warning(
                "%s has drawn for %.1f s: the others go on without it. Its stack:\n%s",
                drawn.name,
                HANG_AFTER_S,
                stack,
            )
