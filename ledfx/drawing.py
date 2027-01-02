"""What draws every light: each active virtual's frames, each time-based effect's
steps, and anything else that draws (Drawn). One thread does it, or two.

A drawing thread keeps what is due when, draws the most overdue first, and
asks it when it is due again. Many threads that each draw one light queue for
Python's interpreter lock, and with enough lights the queueing costs more
than the drawing. One thread does not. A second one draws beside it only while
one can't keep up and two draw clearly more, which LedFx tries out
(Drawing._choose_threads), and only on a computer with cores to spare (most_threads).
A device whose sends can wait sends from a thread of its own
(ledfx/devices/frame_sender.py), so a frame never waits for one.

A slow light must not hold up the others. What takes QUICK_DRAW_S or longer to
draw on average moves to a second lane, with one thread for late work, and is
tried on the main lane again a while later. So does a light that leaves out every
second frame, as each takes it longer than one lasts (LeftOut). Several lights that
are quicker than that can still be too much for the main lane together: then the
costliest of them moves too. A draw may also not end at all: a watch notices one that
has taken HANG_AFTER_S, and gives its lane a new thread, while the old one finishes that
draw. So there are never more than three drawing threads, plus one for each draw
that hangs at that moment. See docs/developer/threading_model.md.
"""

import enum
import heapq
import itertools
import logging
import os
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import NamedTuple, TypeVar

from ledfx.log_records import Stack
from ledfx.timed_condition import TimedCondition

_Each = TypeVar("_Each")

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
# When the main lane has been behind for this long (see LONGEST_PAUSE_BEHIND_S), and a
# second thread isn't enough, or doesn't help, its costliest light becomes late work,
# and the next one this much later, if that wasn't enough. But not a light that takes
# less than WORTH_MOVING_S on average, as many small lights are quickest on one thread...
MAKE_ROOM_AFTER_S = 0.5
WORTH_MOVING_S = 0.004
# ...nor while the frames begin less late than this on average, a quarter of the
# time between two at 60 fps: that costs less than one more thread that computes.
# Each draw is SHARE_OF_ONE_WAIT of the average.
LATE_ENOUGH_S = 0.004
SHARE_OF_ONE_WAIT = 0.02
# Whether a second thread helps the main lane depends on what the lights show. Many small
# ones are mostly Python, which only one thread at a time can run: two draw up to 40%
# less. Large matrices with an effect such as Smoke are mostly a C library: two draw
# nearly twice as much. No list of effects or systems would tell, so LedFx counts the
# frames for this long with one number of threads, then with the other. In a shorter
# time, a single beat of the music would count for much...
COMPARE_FOR_S = 1.0
# ...and two stay only if they draw this many times as much, as the second one costs a
# processor (measured were 0.6 to 0.95 times and 1.4 to 1.95), or if the lights lose no
# frames then: just over what one can draw, two bring only a little more.
CLEARLY_MORE = 1.1
# Lights lose frames when these begin later than this on average: a light makes up for
# as much (MADE_UP_AT_MOST_S in ledfx/virtuals.py).
LOSES_FRAMES_S = 0.001
# Seconds from the beginning of one try to the next. A number of threads that has just won
# is soon tried against the other again: something else may have kept the computer busy,
# as when the lights are set up. Each time it wins again, the wait is four times as long,
# up to LATE_FOR_AT_MOST_S...
TRY_AGAIN_AFTER_S = 4.0
# ...but after a change of the lights, at most this. While two are tried, there are up to
# a third fewer frames, and while one is, half. So with changes all the time, the tries
# cost 3% of the frames, or 2%. In return, a wrong number may stay for this long.
TRY_TWO_AFTER_S = 10.0
TRY_ONE_AFTER_S = 30.0
# After a change of the lights, the count starts anew, and again with each that follows
# within COMPARE_FOR_S. Those that come later, but sooner than this after the first, are
# what the lights show, as with a quick playlist, or while somebody drags a slider, and
# are counted with: with a new start each time, no comparison would ever end. It takes up
# to 4 s from the first change: COMPARE_FOR_S for those that follow, COUNT_WORK_FOR_S
# with two threads, and COMPARE_FOR_S with one.
COUNT_ANEW_AFTER_S = 5.0
# The second thread goes once all that the lane drew in this many seconds would have
# taken one thread less than this share of them. Each of the two waits for the other's
# interpreter lock, so lights that one thread can draw are quickest on one.
COUNT_WORK_FOR_S = 2.0
ONE_THREAD_IS_ENOUGH = 0.5
# Fewer cores than this have none to spare: the sound and the web page need one too.
CORES_FOR_TWO_THREADS = 3
# How long a thread may keep Python's interpreter lock while another waits for it
# (LedFxCore sets it; Python's own is 5 ms). A frame gives the lock up when it
# sends, and gets it back this much later while late work computes: with twelve
# lights and 5 ms, that was 60 ms for one frame of each.
SWITCH_INTERVAL_S = 0.001
# What does something with every light on the loop: how long it works before the lights
# are drawn again, and for how long (Drawing.in_turns). Of the time a frame is late,
# the light makes up MADE_UP_AT_MOST_S.
WORKS_FOR_S = 0.001
DRAWS_FOR_S = 0.001
ENDED_LATE_S = 0.005  # after one that took this long it only works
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
# When none of a lane's draws ended for this long, the computer slept, as a draw that
# hangs leaves the lane much sooner. Some systems' clocks go on meanwhile.
SLEPT_FOR_S = 1.0
SHORTEST_PAUSE_S = 0.001
# Seconds between two warnings about it.
BEHIND_LOG_INTERVAL_S = 600.0
# Seconds between two log lines about the same Drawn raising.
ERROR_LOG_INTERVAL_S = 5.0
# The same for one that hangs: each has a whole stack, and a light may hang with
# every frame.
HANG_LOG_INTERVAL_S = 600.0


def _cores() -> int:
    """How many cores LedFx may use. A limit on a container's processor time doesn't
    show in it."""
    if sys.platform == "linux":
        return len(os.sched_getaffinity(0))
    return os.cpu_count() or 1


def _gil_is_on() -> bool:
    """Whether Python has its interpreter lock now. A free-threaded one switches it on
    when it loads a module that needs it, and nothing tells LedFx."""
    is_on: Callable[[], bool] = getattr(sys, "_is_gil_enabled", lambda: True)
    return is_on()


def _stack_of(thread: threading.Thread) -> Stack | None:
    """Where thread is now, for the log; None once it has ended."""
    if thread.ident is None:
        return None
    frame = sys._current_frames().get(thread.ident)
    return Stack(frame) if frame else None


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
    # The id of the light that it is for, if there is one, and whether it is a step of
    # the light's effect, and no frame. Only for who records what is drawn.
    light_id: str | None = None
    is_step: bool = False
    # When the drawing last logged a hang of it. One that takes its place, as its
    # draw still hangs, is a copy (dataclasses.replace), and goes on from there.
    hang_logged_at: float = float("-inf")


class NothingDrawn(float):
    """What a draw returns that had to give up, or failed: the seconds until it tries
    again."""

    __slots__ = ()


class LeftOut(float):
    """What a draw returns that left its frame out, as each of them takes its light longer
    than one lasts: the seconds until the next one is due."""

    __slots__ = ()


class Draw(NamedTuple):
    """One draw that has ended, in seconds."""

    drawn: Drawn
    began: float  # by the clock of the Drawing
    late: float  # from when it was due to its beginning
    took: float
    worked: float  # processor time of its thread. Windows counts it in steps of 16 ms
    thread: str
    drew: bool = True  # not if it returned NothingDrawn


class EndedThread(NamedTuple):
    """A thread of the drawing that ends, with all the processor time it used."""

    number: int  # that the system has for it
    name: str
    worked: float


@dataclass(frozen=True, eq=False)
class _Recorder:
    on_draw: Callable[[Draw], None]
    on_thread_end: Callable[[EndedThread], None]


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
    """Each with the names of the threads that it may have, as a debugger shows them.
    Linux shows the first 15 characters."""

    MAIN = ("Drawing 1", "Drawing 2")
    LATE = ("Drawing slow lights",)


def most_threads(lane: _LaneName, gil_is_on: bool, cores: int) -> int:
    """How many threads may draw what is on lane. A third one costs more than it
    brings: much of what an effect does needs Python's interpreter lock. A Python
    without that lock keeps to one: nobody has measured more there."""
    if lane is _LaneName.MAIN and gil_is_on and cores >= CORES_FOR_TWO_THREADS:
        return 2
    return 1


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
    # How long its draws take on average, in seconds, wherever they run (see
    # Drawing._cost_of). A frame that is left out is none.
    average: float = 0.0
    # From which average on it is late work.
    slow_from: float = QUICK_DRAW_S
    has_left_out_last: bool = False
    # Whether its last draw took all the time that its frame rate allows.
    fills_its_time: bool = False
    # Whether it was added again after a remove, while its draw still runs.
    added_again: bool = False
    # When it last logged an error.
    error_logged_at: float = float("-inf")

    @property
    def is_slow(self) -> bool:
        """By itself, and not only too much together with others."""
        return self.average >= self.slow_from


@dataclass(eq=False)
class _Count:
    """What a lane has drawn since a moment."""

    since: float
    frames: int = 0
    # All together: how late they began, how long they took, and their processor time.
    late: float = 0.0
    took: float = 0.0
    worked: float = 0.0


@dataclass(eq=False)
class _Lane:
    """Work that shares its threads: a heap of (due, order, pushed, entry)."""

    name: _LaneName
    # Told when a thread that has nothing to do should look again; and when the one that
    # waits until something is due should, as something is due before that. Their lock
    # is Drawing's.
    work: threading.Condition
    due_sooner: threading.Condition
    # How many threads it needs now, and whether the computer could start the second
    # one when it was needed.
    needs_threads: int = 1
    can_have_second: bool = True
    heap: list[tuple[float, int, int, _Entry]] = field(default_factory=list)
    # And the name of each one's place. Not one whose draw hangs: that ends with its
    # draw, and another has its place.
    threads: dict[threading.Thread, str] = field(default_factory=dict)
    # The one that waits until something is due, and when that is. The others wait for
    # work.
    sleeper: threading.Thread | None = None
    sleeps_until: float = 0.0
    # How many threads that hung have been replaced in each place.
    replaced: Counter[str] = field(default_factory=Counter)
    count: _Count = field(default_factory=lambda: _Count(since=0.0))
    # While needs_threads is only tried: the frames a second with the other number.
    drew_before: float | None = None
    # The frames a second that one thread drew when the two were compared last; None if
    # they haven't been since the lights changed.
    one_drew: float | None = None
    # When the last try began, and how long after that the next one may.
    tried_at: float = float("-inf")
    try_after: float = TRY_AGAIN_AFTER_S
    # When the first of the latest changes came (see COUNT_ANEW_AFTER_S).
    first_change_at: float = float("-inf")
    # Since when it has been behind, and how long its threads have drawn since.
    behind_since: float | None = None
    drew_for: float = 0.0
    # How late its draws begin, on average.
    late_by: float = 0.0
    # Since when it has had no time to spare, and when it last warned about that.
    no_time_since: float | None = None
    # When its last draw ended.
    drew_at: float = float("-inf")
    behind_logged_at: float = float("-inf")

    @property
    def settled_on(self) -> int:
        """How many threads it needs, as far as is known: not the number on trial."""
        return (
            self.needs_threads if self.drew_before is None else 3 - self.needs_threads
        )


class Drawing:
    """The drawing threads of one LedFx core. Safe from any thread.

    Its lock is a leaf: it is never held while something is drawn."""

    def __init__(
        self,
        clock: Callable[[], float] = time.perf_counter,
        processor_time: Callable[[], float] = time.thread_time,
        gil_is_on: Callable[[], bool] = _gil_is_on,
        cores: int | None = None,
    ) -> None:
        """cores: how many LedFx may use; by default those of this computer."""
        # What the drawing threads tell the time with: a test moves a clock of its own.
        self._clock = clock
        self._processor_time = processor_time
        self._gil_is_on = gil_is_on
        self._cores = _cores() if cores is None else cores
        lock = threading.RLock()
        self._changed = threading.Condition(lock)
        self._entries: dict[Drawn, _Entry] = {}
        self._lanes = {
            name: _Lane(name, threading.Condition(lock), TimedCondition(lock))
            for name in _LaneName
        }
        self._order = itertools.count()
        self._watch: threading.Thread | None = None
        self._stopped = False
        # What a thread waits for that only lets time pass: it never comes.
        self._never = threading.Event()
        # When a thread last logged an error of its own.
        self._error_logged_at = float("-inf")
        # When something late last went back to the main lane.
        self._last_back = float("-inf")
        self._recorders: tuple[_Recorder, ...] = ()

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
            self._lights_changed()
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
                self._lights_changed()
                if entry.drawing_since is None:
                    del self._entries[drawn]
                elif entry.drawing_on is not threading.current_thread():
                    running.append(entry)
                # Else drawn takes itself off while it draws: it ends with this draw.
            # One that waited for one of these looks again: nothing may be left for it.
            self._wake_all()
            # Worked out again whenever a draw ends: one that hangs doesn't keep the
            # caller waiting for as long as another one, which had just begun, could.
            while running:
                running = [e for e in running if e.drawing_since is not None]
                wait = max((timeout - self._has_run_for(e) for e in running), default=0)
                if wait <= 0:
                    break
                self._changed.wait(wait)
            return [entry.drawn for entry in running]

    def in_turns(self, each: Iterable[_Each]) -> Iterator[_Each]:
        """each, for a change of many lights that has to be one for whoever looks: the
        lights are drawn now and then while it goes on.

        A frame gives the interpreter lock up whenever it sends, and gets it back
        SWITCH_INTERVAL_S later. So while the caller computes, the lights hardly move.
        Here it sleeps in between: that holds the loop up too, so a change that needn't
        be one awaits something instead. While the drawing has no time to spare, a sleep
        ends late. So it sleeps no longer in all than it has worked, and no more after
        one that ended much too late."""
        began = works_since = time.perf_counter()
        slept = last_sleep = 0.0
        for one in each:
            now = time.perf_counter()
            worked = now - began - slept
            may_sleep = last_sleep < ENDED_LATE_S and slept <= worked
            if now - works_since >= WORKS_FOR_S and may_sleep and self._entries:
                time.sleep(DRAWS_FOR_S)
                works_since = time.perf_counter()
                last_sleep = works_since - now
                slept += last_sleep
            yield one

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
                self._lights_changed()

    def has_changed(self, drawn: Drawn) -> None:
        """It has another frame rate, size, setting or part of its effect, so its frames
        may take longer now, or less long."""
        with self._changed:
            if drawn in self._entries:
                self._lights_changed()

    def is_drawn(self, drawn: Drawn) -> bool:
        """Whether drawn is on the list (or its last draw still runs)."""
        with self._changed:
            return drawn in self._entries

    def record(
        self,
        on_draw: Callable[[Draw], None],
        on_thread_end: Callable[[EndedThread], None] = lambda _ended: None,
    ) -> Callable[[], None]:
        """Call on_draw after each draw, and on_thread_end when a thread ends, until the
        returned function is called. They run on the drawing threads, so they must
        return at once."""
        recorder = _Recorder(on_draw, on_thread_end)

        def stop() -> None:
            with self._changed:
                self._recorders = tuple(
                    one for one in self._recorders if one is not recorder
                )

        with self._changed:
            self._recorders += (recorder,)
        return stop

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
            self._wake_all()
            return self._changed.wait_for(lambda: not self._entries, timeout)

    def _wake_all(self) -> None:
        """Have each thread that waits look again: it ends if nothing is left. The
        caller holds the lock."""
        for lane in self._lanes.values():
            lane.work.notify_all()
            lane.due_sooner.notify_all()

    def thread_count(self) -> int:
        """The drawing threads running now, the watch not counted."""
        with self._changed:
            threads = {entry.drawing_on for entry in self._entries.values()}
            for lane in self._lanes.values():
                threads |= lane.threads.keys()
            threads.discard(None)
            return len(threads)

    # On the drawing threads.

    def _push(self, entry: _Entry) -> None:
        """Put entry on its lane's heap, and see that the lane has a thread.
        The caller holds the lock."""
        entry.pushed += 1
        lane = self._lanes[entry.lane]
        heapq.heappush(lane.heap, (entry.due, next(self._order), entry.pushed, entry))
        if not lane.threads:
            self._start_thread(lane)
        elif lane.sleeper is None:
            lane.work.notify()
        elif entry.due < lane.sleeps_until:
            lane.due_sooner.notify()
        if self._watch is None:
            watch = threading.Thread(
                name="Drawing watch",
                target=self._keep_running,
                args=(self._run_watch,),
                daemon=True,
            )
            watch.start()
            self._watch = watch

    def _most_threads(self, lane: _Lane) -> int:
        """How many threads lane may have now. The caller holds the lock."""
        most = most_threads(lane.name, self._gil_is_on(), self._cores)
        return most if lane.can_have_second else 1

    def _start_thread(
        self, lane: _Lane, in_place_of: threading.Thread | None = None
    ) -> threading.Thread:
        """Give lane one more thread, or one in place of a thread that hangs. Raises
        RuntimeError if the computer can't start one. The caller holds the lock."""
        lane.behind_since = lane.no_time_since = None
        if in_place_of is None:
            taken = lane.threads.values()
            name = place = next(each for each in lane.name.value if each not in taken)
        else:
            place = lane.threads[in_place_of]
            hung_before = lane.replaced[place]
            name = f"{place} after hang"
            if hung_before:
                name = f"{name} {hung_before + 1}"
        thread = threading.Thread(
            name=name,
            target=self._keep_running,
            args=(lambda: self._run(lane),),
            daemon=True,
        )
        thread.start()
        if in_place_of is not None:
            del lane.threads[in_place_of]
            lane.replaced[place] += 1
        lane.threads[thread] = place
        return thread

    def _start_second_thread(self, lane: _Lane) -> None:
        """The caller holds the lock."""
        try:
            self._start_thread(lane)
        except RuntimeError:
            lane.can_have_second = False
            lane.needs_threads, lane.drew_before = 1, None
            _LOGGER.warning(
                "This computer could not start one more thread to draw on. The lights "
                "go on with one.",
                exc_info=True,
            )

    def _leave(self, lane: _Lane, thread: threading.Thread) -> None:
        """thread draws for lane no more. The caller holds the lock."""
        lane.threads.pop(thread, None)
        if not lane.threads:
            lane.needs_threads, lane.drew_before = 1, None
        lane.work.notify_all()  # another one may have waited for it

    def _keep_running(self, run: Callable[[], None]) -> None:
        """What each thread does: run, until that returns. Without its thread, the
        lights of a lane would stand still until LedFx starts again, so an error is
        logged, and the thread goes on."""
        while True:
            try:
                run()
                return self._tell_that_this_thread_ends()
            except Exception:
                now = self._clock()
                if now - self._error_logged_at >= ERROR_LOG_INTERVAL_S:
                    self._error_logged_at = now
                    name = threading.current_thread().name
                    _LOGGER.exception("%s: an error, and it goes on", name)
                self._never.wait(AFTER_AN_ERROR_S)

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
                if lane.sleeper is me:
                    lane.sleeper = None
                if me not in lane.threads:
                    return  # its draw hung, and the lane went on without it
                if lane.needs_threads > self._most_threads(lane):
                    lane.needs_threads, lane.drew_before = 1, None
                entry = self._next(lane)
                is_too_many = len(lane.threads) > lane.needs_threads
                if entry is None or self._stopped or is_too_many:
                    self._leave(lane, me)
                    return
                now = self._clock()
                wait = entry.due - now
                # Only one waits for the time, also if this is due before that: whoever
                # put it on the list has woken it.
                if wait > 0 and lane.sleeper:
                    lane.work.wait()
                    continue
                if wait > 0:
                    lane.sleeper, lane.sleeps_until = me, entry.due
                    if not entry.fills_its_time:
                        lane.no_time_since = None
                    lane.due_sooner.wait(wait)
                    if self._clock() - now > LONGEST_PAUSE_BEHIND_S:
                        lane.behind_since = None
                    continue
                self._take(entry, lane, now)
            worked_before = self._processor_time()
            due_in = self._draw(entry, now)
            worked = self._processor_time() - worked_before
            with self._changed:
                ended = self._clock()
                cost = self._cost_of(ended - now, worked, lane)
                if me in lane.threads:
                    self._warn_if_behind(lane, now, ended)
                    lane.late_by += SHARE_OF_ONE_WAIT * (-wait - lane.late_by)
                    lane.count.frames += 1
                    lane.count.late += -wait
                    lane.count.took += ended - now
                    lane.count.worked += worked
                self._drawn(entry, now, due_in, cost)
                if me in lane.threads and lane.name is _LaneName.MAIN:
                    self._choose_threads(lane)
                    self._make_room(lane)
            if self._recorders:
                took, drew = ended - now, not isinstance(due_in, NothingDrawn)
                self._tell_recorders(
                    Draw(entry.drawn, now, -wait, took, worked, me.name, drew)
                )

    def _tell_recorders(self, draw: Draw) -> None:
        """A method of its own: a variable of the loop in _run would keep the last
        recorder, with all that it holds, for as long as the thread lives."""
        for recorder in self._recorders:
            recorder.on_draw(draw)

    def _tell_that_this_thread_ends(self) -> None:
        me = threading.current_thread()
        if me.native_id is None:
            return
        ended = EndedThread(me.native_id, me.name, self._processor_time())
        for recorder in self._recorders:
            recorder.on_thread_end(ended)

    def _take(self, entry: _Entry, lane: _Lane, now: float) -> None:
        """This thread draws entry, the next one on lane. The caller holds the lock."""
        heapq.heappop(lane.heap)
        entry.drawing_since, entry.drawing_on = now, threading.current_thread()
        if self._next(lane) is None:
            return
        if len(lane.threads) < lane.needs_threads:
            # It is needed from now on, or had nothing to do for a moment, and went.
            self._start_second_thread(lane)
        else:
            lane.work.notify()

    def _cost_of(self, took: float, worked: float, lane: _Lane) -> float:
        """What a draw cost, in seconds, that took so long by the clock, and worked for
        so much processor time.

        One thread is busy with a draw for as long as that takes. With two on the lane,
        a draw also waits for the other's interpreter lock, which says nothing about
        its light: with lights that all waited, each looked slow in turn. A draw that
        waits for something else still counts, as its thread draws nothing meanwhile.
        Windows counts processor time in steps of 16 ms, hence at most what it took. For
        several draws, as with all of a _Count, the steps matter less."""
        threads = len(lane.threads)
        return took if threads < 2 else max(took / threads, min(worked, took))

    def _choose_threads(self, lane: _Lane) -> None:
        """Find out whether lane's lights get more frames with one thread or with two,
        and only while they lose some. The caller holds the lock.

        With one thread, the second is tried when that one is full. With two, one is
        tried now and then, and at once if they draw less than one did. Between two tries
        is a wait that grows (TRY_AGAIN_AFTER_S)."""
        now = self._clock()
        count, counted_for = lane.count, now - lane.count.since
        settled_on_two = lane.needs_threads == 2 and lane.drew_before is None
        if counted_for < (COUNT_WORK_FOR_S if settled_on_two else COMPARE_FOR_S):
            return
        lane.count = _Count(since=now)
        frames = count.frames / counted_for
        lose_frames = count.late > LOSES_FRAMES_S * count.frames
        cost = self._cost_of(count.took, count.worked, lane)
        is_full = cost >= SHARE_DRAWING_BEHIND * counted_for
        if lane.drew_before is not None:
            self._end_try(lane, lane.drew_before, frames, lose_frames)
        elif settled_on_two and cost < ONE_THREAD_IS_ENOUGH * counted_for:
            self._use_threads(lane, 1)
            # Two did help, and may again at any time.
            lane.tried_at = float("-inf")
        elif settled_on_two and lose_frames:
            fewer_than_one = lane.one_drew is not None and frames < lane.one_drew
            if fewer_than_one or self._may_try(lane):
                self._use_threads(lane, 1, drew_before=frames)
        elif lose_frames and is_full and self._may_try_two(lane):
            self._use_threads(lane, 2, drew_before=frames)

    def _may_try(self, lane: _Lane) -> bool:
        """The caller holds the lock."""
        return self._clock() >= lane.tried_at + lane.try_after

    def _may_try_two(self, lane: _Lane) -> bool:
        """The caller holds the lock."""
        return lane.needs_threads < self._most_threads(lane) and self._may_try(lane)

    def _end_try(
        self, lane: _Lane, drew_before: float, frames: float, lose_frames: bool
    ) -> None:
        """Keep the better number of threads: lane drew so many frames a second with the
        one that it has now, and drew_before with the other. The caller holds the
        lock."""
        if lane.needs_threads == 2:
            one, two = drew_before, frames
            two_are_enough = two >= one and not lose_frames
            two_are_better = two >= CLEARLY_MORE * one or two_are_enough
        else:
            one, two = frames, drew_before
            two_are_better = two >= CLEARLY_MORE * one
        better = 2 if two_are_better else 1
        _LOGGER.debug(
            "One thread draws %.0f frames a second, two draw %.0f: it is %d from now on",
            one,
            two,
            better,
        )
        if better == lane.settled_on:
            lane.try_after = min(4 * lane.try_after, LATE_FOR_AT_MOST_S)
        else:
            lane.try_after = TRY_AGAIN_AFTER_S
        lane.one_drew = one
        self._use_threads(lane, better)

    def _use_threads(
        self, lane: _Lane, threads: int, drew_before: float | None = None
    ) -> None:
        """Have so many threads draw for lane from now on; with drew_before, only as a
        try. A second one starts when the next light is drawn (_take). The caller holds
        the lock."""
        now = self._clock()
        if drew_before is not None:
            lane.tried_at = now
        lane.needs_threads, lane.drew_before = threads, drew_before
        lane.count = _Count(since=now)
        lane.work.notify_all()

    def _lights_changed(self) -> None:
        """What is drawn has changed, so the other number of threads may be better now,
        and what the main lane drew until now can't be compared with what it draws from
        now on: a try ends undecided, unless such changes come all the time
        (COUNT_ANEW_AFTER_S). The caller holds the lock."""
        lane, now = self._lanes[_LaneName.MAIN], self._clock()
        threads = lane.settled_on
        lane.one_drew = None
        at_most = TRY_ONE_AFTER_S if threads == 2 else TRY_TWO_AFTER_S
        lane.try_after = min(lane.try_after, at_most)
        since_the_first = now - lane.first_change_at
        if since_the_first >= COUNT_ANEW_AFTER_S:
            lane.first_change_at = now
        elif since_the_first >= COMPARE_FOR_S:
            return
        if lane.drew_before is not None:
            lane.tried_at = float("-inf")
        self._use_threads(lane, threads)

    def _draw(self, entry: _Entry, began: float) -> float | None:
        try:
            return entry.drawn.draw()
        except BaseException:  # a panic in a library is no Exception
            if began - entry.error_logged_at >= ERROR_LOG_INTERVAL_S:
                entry.error_logged_at = began
                _LOGGER.exception("%s: drawing failed", entry.drawn.name)
            return NothingDrawn(AFTER_AN_ERROR_S)

    def _drawn(
        self, entry: _Entry, began: float, due_in: float | None, cost: float
    ) -> None:
        """entry's draw has ended: put it back on the list, or take it off. The
        caller holds the lock."""
        ended = self._clock()
        took = min(ended - began, HANG_AFTER_S)
        has_left_out = isinstance(due_in, LeftOut)
        if has_left_out:
            # Each of its frames would take the others one. It isn't noticed as with a
            # light that draws all of them: the lane has a pause now, and isn't behind.
            entry.slow_from = min(QUICK_DRAW_S, SHARE_DRAWING_BEHIND * due_in)
        else:
            if not entry.has_left_out_last:
                entry.slow_from = QUICK_DRAW_S
            cost = min(cost, HANG_AFTER_S)
            entry.average += SHARE_OF_ONE_DRAW * (cost - entry.average)
        entry.has_left_out_last = has_left_out
        entry.drawing_since = entry.drawing_on = None
        self._changed.notify_all()
        if due_in is None and entry.added_again:
            due_in = 0.0  # it was done before it was added again
        entry.added_again = False
        if due_in is None or not entry.wanted or self._stopped:
            if self._entries.get(entry.drawn) is entry:
                del self._entries[entry.drawn]
                self._lights_changed()
            if not self._entries:
                self._wake_all()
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
                entry.average = min(entry.average, entry.slow_from)
        elif entry.is_slow and not has_left_out:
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
        self._lights_changed()  # the others go on without it

    def _make_room(self, lane: _Lane) -> None:
        """If lane is behind, and a second thread is no help, make its costliest light
        late work, so that the others get their frames. The caller holds the lock."""
        now = self._clock()
        if (
            self._behind_for(lane, now) < MAKE_ROOM_AFTER_S
            or lane.late_by < LATE_ENOUGH_S
            or lane.drew_before is not None
            or self._may_try_two(lane)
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
        could_draw_for = behind_for * len(lane.threads)
        was_busy = lane.drew_for >= SHARE_DRAWING_BEHIND * could_draw_for
        return behind_for if was_busy else 0.0

    def _warn_if_behind(self, lane: _Lane, began: float, ended: float) -> None:
        """Warn once lane has had no time to spare for WARN_AFTER_S; a draw on it went
        from began to ended. The caller holds the lock."""
        if lane.behind_since is None:
            lane.behind_since, lane.drew_for = began, 0.0
        lane.drew_for += ended - began
        if ended - lane.drew_at >= SLEPT_FOR_S:
            lane.no_time_since = ended
        elif lane.no_time_since is None:
            lane.no_time_since = began
        lane.drew_at = ended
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
        while True:
            with self._changed:
                if self._stopped or not self._entries:
                    self._watch = None
                    return
                for lane in self._lanes.values():
                    # Its thread could not be started when it got work.
                    if not lane.threads and self._next(lane) is not None:
                        self._start_thread(lane)
                hanging = self._hanging()
            if not hanging:
                self._never.wait(WATCH_EVERY_S)
                continue
            self._never.wait(LOOK_AGAIN_AFTER_S)
            with self._changed:
                for entry, since in hanging:
                    if entry.drawing_since == since:
                        self._hangs(entry)

    def _hanging(self) -> list[tuple[_Entry, float]]:
        """The draws on a lane's own threads that have taken HANG_AFTER_S, and
        when each began. The caller holds the lock."""
        now = self._clock()
        found = []
        for entry in self._entries.values():
            since, thread = entry.drawing_since, entry.drawing_on
            if (
                since is not None
                and now - since >= HANG_AFTER_S
                and thread in self._lanes[entry.lane].threads
            ):
                found.append((entry, since))
        return found

    def _hangs(self, entry: _Entry) -> None:
        """entry's draw hangs: log it with its stack, at most every
        HANG_LOG_INTERVAL_S, and give its lane a new thread. The caller holds
        the lock."""
        # First: if that fails, the watch tries it again.
        thread = entry.drawing_on
        self._start_thread(self._lanes[entry.lane], in_place_of=thread)
        stack = _stack_of(thread) if thread else None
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
