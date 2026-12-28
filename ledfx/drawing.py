"""What draws every light: each active virtual's frames, each time-based effect's
steps, and anything else that draws (Drawn). One thread does it, or two.

A drawing thread keeps what is due when, draws the most overdue first, and
asks it when it is due again. Many threads that each draw one light queue for
Python's interpreter lock, and with enough lights the queueing costs more
than the drawing. One thread does not. A second one draws beside it only while
one can't keep up, and only on a computer with cores to spare (most_threads).
A device whose sends can wait sends from a thread of its own
(ledfx/devices/frame_sender.py), so a frame never waits for one.

A slow light must not hold up the others. What takes QUICK_DRAW_S or longer to
draw on average moves to a second lane, with one thread for late work, and is
tried on the main lane again a while later. Several lights that are quicker than
that can still be too much for the main lane together: then the costliest of them
moves too. A draw may also not end at all: a watch notices one that has taken
HANG_AFTER_S, and gives its lane a new thread, while the old one finishes that
draw. So there are never more than three drawing threads, plus one for each draw
that hangs at that moment. See docs/developer/threading_model.md.
"""

import enum
import heapq
import itertools
import logging
import os
import platform
import sys
import threading
import time
import traceback
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from ledfx.beat import BEAT_S, Beat
from ledfx.timed_condition import TimedCondition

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
# When the main lane has been behind for this long (see LONGEST_PAUSE_BEHIND_S), it
# gets a second thread. If it is behind with that too, or can't have one, its
# costliest light becomes late work, and the next one this much later, if that wasn't
# enough. But not a light that takes less than WORTH_MOVING_S on average, as
# many small lights are quickest on one thread...
MAKE_ROOM_AFTER_S = 0.5
WORTH_MOVING_S = 0.004
# ...nor while the frames begin less late than this on average, a quarter of the
# time between two at 60 fps: that costs less than one more thread that computes.
# Each draw is SHARE_OF_ONE_WAIT of the average.
LATE_ENOUGH_S = 0.004
SHARE_OF_ONE_WAIT = 0.02
# The second thread for the main lane costs the others less than one for late work, as
# all lights share it: it comes when the frames are this late, a quarter of the time
# between two at 125 fps.
LATE_ENOUGH_FOR_TWO_S = 0.002
# The second thread goes once all that the lane drew in this many seconds would have
# taken one thread less than this share of them. Each of the two waits for the other's
# interpreter lock, so lights that one thread can draw are quickest on one.
COUNT_WORK_FOR_S = 2.0
ONE_THREAD_IS_ENOUGH = 0.5
# Fewer cores than this have none to spare: the sound and the web page need one too.
CORES_FOR_TWO_THREADS = 3
# Only where it was measured to help, on ARM with a server and not with a Raspberry Pi.
# Windows and macOS haven't been measured well enough. With ordinary Python, Windows needs
# a clock tick of 1 ms first (#3667), and then a measurement in a real LedFx.
A_SECOND_THREAD_HELPS = (
    sys.platform == "linux"
    and platform.machine() in ("x86_64", "aarch64")
    and sys.maxsize > 2**32  # a 32-bit Python runs on these too
)
# How long a thread may keep Python's interpreter lock while another waits for it
# (LedFxCore sets it; Python's own is 5 ms). A frame gives the lock up when it
# sends, and gets it back this much later while late work computes: with twelve
# lights and 5 ms, that was 60 ms for one frame of each.
# The beat needs it as well: with 5 ms, a block of sound is often heard too late to
# give it.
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


@dataclass(frozen=True)
class OnTheBeat:
    """What a draw returns that goes by the beat of the sound (ledfx/beat.py)."""

    # It is due again when the number of the beat, in half beats, divides by this.
    half_beats: int
    # Of those that are due at the same time, it is drawn after the others.
    goes_last: bool = False


@dataclass(eq=False)
class Drawn:
    """Something the drawing thread draws.

    draw draws one frame or one step, and returns OnTheBeat, or the seconds until it is
    due again, counted from when it returns, or None when it is done. It runs on a
    drawing thread and must not wait for long: not for a lock the loop may
    hold while it waits for the drawing (take Virtual.lock with a try), nor
    for a device (a device whose sends can wait has a sender thread).

    on_dropped is called on the watch's thread when a Drawn that IS_DROPPED
    hangs; it must return at once (hand the news to the loop)."""

    name: str
    draw: Callable[[], float | OnTheBeat | None]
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
    # How late the draw that runs now began; 0 while none runs. One that goes by the beat
    # is late from its next turn on: all lights are due at once, and wait for each other.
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
    if lane is _LaneName.MAIN:
        has_room = gil_is_on and cores >= CORES_FOR_TWO_THREADS
        return 2 if has_room and A_SECOND_THREAD_HELPS else 1
    return 1


@dataclass(eq=False)
class _Entry:
    """A Drawn on the list, and where it stands. Changed under the lock."""

    drawn: Drawn
    lane: _LaneName
    due: float
    # Bumped whenever the entry is pushed: older heap items are stale.
    pushed: int = 0
    # Set while it goes by the beat. It isn't on the heap while it waits for one.
    on_the_beat: OnTheBeat | None = None
    waits_for_beat: bool = False
    # The number of the beat that it became due at, and of the one its last draw showed.
    due_at_number: int = 0
    drawn_at_number: int = 0
    # When its last draw began, how late that was, and when it ended.
    began: float = float("-inf")
    late_by: float = 0.0
    ended: float = float("-inf")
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
    # Drawing._cost_of).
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

    def has_its_turn(self, on_the_beat: OnTheBeat, number: int) -> bool:
        """Whether a beat it goes by came since its last draw began. That may have been
        a moment halfway to number which nobody gave, as all were busy."""
        half_beats = on_the_beat.half_beats
        return number // half_beats > self.drawn_at_number // half_beats

    def soonest(self, on_the_beat: OnTheBeat) -> float:
        """When it may be drawn again. Not at once, as two frames in a row are too much
        for some lights, and the loop may wait for this one's lock."""
        half_of_its_time = on_the_beat.half_beats * BEAT_S / 4
        return max(self.began + half_of_its_time, self.ended + SHORTEST_PAUSE_S)

    def is_late_by(self, now: float) -> float:
        """How late a draw is that begins now."""
        if self.on_the_beat is None:
            return now - self.due
        its_time = self.on_the_beat.half_beats * BEAT_S / 2
        return max(0.0, now - max(self.due, self.began + its_time))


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
    # When a light becomes due that wasn't yet when they were last put in order.
    line_up_at: float = float("inf")
    # How many threads that hung have been replaced in each place.
    replaced: Counter[str] = field(default_factory=Counter)
    # While it has two threads: since when its work is counted, and how much it was.
    counted_since: float = 0.0
    worked: float = 0.0
    # Since when it has been behind, and how long its threads have drawn since.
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
        self._beat = Beat(clock())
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

    def sound_came(self) -> None:
        """All effects have heard a block of sound. For the thread that brings it, which
        never waits here for a draw."""
        with self._changed:
            now = self._clock()
            if self._beat.sound_came(now):
                self._begin_beat(now)

    def is_drawn(self, drawn: Drawn) -> bool:
        """Whether drawn is on the list (or its last draw still runs)."""
        with self._changed:
            return drawn in self._entries

    def beat_of(self, drawn: Drawn) -> int | None:
        """The number of the beat, in half beats, that the last draw of drawn began on.
        None if it isn't on the list, or not drawn yet."""
        with self._changed:
            entry = self._entries.get(drawn)
            if entry is None or entry.began == float("-inf"):
                return None
            return entry.drawn_at_number

    def standing(self, drawn: Drawn) -> Standing:
        """How the drawing keeps up with drawn; ON_TIME if it isn't on the list.
        For its own draw, which alone knows how late it began."""
        with self._changed:
            entry = self._entries.get(drawn)
            if entry is None:
                return ON_TIME
            return Standing(
                is_late_work=entry.lane is _LaneName.LATE,
                late_by_s=0.0 if entry.drawing_since is None else entry.late_by,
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
        """Put entry on its lane's heap, unless it waits for the beat, and see that the
        lane has a thread. The caller holds the lock."""
        entry.pushed += 1
        lane = self._lanes[entry.lane]
        if entry.waits_for_beat and entry.on_the_beat is not None:
            # When the others that wait need the next beat, a thread knows already.
            halfway = entry.on_the_beat.half_beats % 2 == 1
            due = self._beat.is_due_at(or_halfway=halfway)
        else:
            due = entry.due
            self._put_on_heap(entry, lane, due)
        if lane.threads:
            self._wake(lane, due)
        else:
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

    def _put_on_heap(self, entry: _Entry, lane: _Lane, at: float) -> None:
        item = (at, next(self._order), entry.pushed, entry)
        heapq.heappush(lane.heap, item)

    def _wake(self, lane: _Lane, due: float) -> None:
        """Something on lane is due then: have a thread see to it that has nothing to do
        till then. The caller holds the lock."""
        if lane.sleeper is None:
            if len(lane.threads) > 1:  # one alone is awake, and looks itself
                lane.work.notify()
        elif due < lane.sleeps_until:
            lane.due_sooner.notify()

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
            lane.needs_threads = 1
            _LOGGER.warning(
                "This computer could not start one more thread to draw on. The lights "
                "go on with one.",
                exc_info=True,
            )
            return
        lane.needs_threads = 2
        lane.counted_since, lane.worked = self._clock(), 0.0

    def _leave(self, lane: _Lane, thread: threading.Thread) -> None:
        """thread draws for lane no more. The caller holds the lock."""
        lane.threads.pop(thread, None)
        if not lane.threads:
            lane.needs_threads = 1
        lane.work.notify_all()  # another one may have waited for it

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

    def _has_work(self, lane: _Lane) -> bool:
        """Whether something on lane is to be drawn, now or later, or waits for a beat
        that one of its threads has to give. The caller holds the lock."""
        return self._next(lane) is not None or self._beat_is_due_at(lane) < float("inf")

    def _beat_is_due_at(self, lane: _Lane) -> float:
        """When LedFx gives the beat itself that something on lane waits for; never if
        nothing does. The caller holds the lock."""
        waiting = [
            entry.on_the_beat.half_beats
            for entry in self._entries.values()
            if entry.waits_for_beat and entry.on_the_beat and entry.lane is lane.name
        ]
        if not waiting:
            return float("inf")
        return self._beat.is_due_at(or_halfway=any(n % 2 for n in waiting))

    def _keep_beat(self, now: float) -> None:
        """Give LedFx's own beat if it is time: whichever thread comes by first. The
        caller holds the lock."""
        if self._beat.time_passed(now):
            self._begin_beat(now)

    def _begin_beat(self, now: float) -> None:
        """What goes by this beat is due. The caller holds the lock.

        That may be the sound's thread, so this starts none: if the computer refused a
        lane its thread, the watch tries again."""
        for lane in self._lanes.values():
            self._line_up(lane, now)

    def _line_up(self, lane: _Lane, now: float) -> None:
        """Put the lights of lane on its list that are due at this beat, and in order with
        those that still are from beats before. The caller holds the lock.

        While there is time for all, the one goes first whose next turn comes soonest: a
        light at 24 has time while those at 120 have none. When that is the same beat for
        several, a long draw waits for the short ones, which hardly delay it, and then the
        one goes first whose turn came first: those at 120 have a new one at each beat, and
        would pass one at 60 again and again. With too much to draw it is the one drawn
        longest ago, so they all get as many frames."""
        number = self._beat.number
        too_much = self._is_too_much(lane)
        waiting: list[tuple[tuple[int, bool, int, bool, float], _Entry]] = []
        for entry in self._entries.values():
            goes_by = entry.on_the_beat
            if goes_by is None or entry.lane is not lane.name:
                continue
            if entry.drawing_since is not None:
                continue  # its turn is looked at when that draw ends
            # As has_its_turn: a call for each light and beat is a third of this loop.
            half_beats = goes_by.half_beats
            if number // half_beats <= entry.drawn_at_number // half_beats:
                continue
            if entry.waits_for_beat:
                entry.waits_for_beat = False
                entry.due_at_number = number
                entry.due = max(now, entry.soonest(goes_by))
            came = entry.due_at_number
            next_turn = came + half_beats
            # Of those with the same next turn, as the lights of one device have. One that
            # missed its turn doesn't let the others pass again and again.
            goes_last = goes_by.goes_last and came == number
            waits = goes_last or entry.average >= WORTH_MOVING_S
            if too_much:
                next_turn = came = 0
                waits = False
            order = (next_turn, waits, came, goes_last, entry.began)
            waiting.append((order, entry))
        # One that was just drawn is due a little later. A long draw would go before it
        # even then, had it the place of its time only.
        not_yet = [] if too_much else [e.due for _, e in waiting if e.due > now]
        lane.line_up_at = min(not_yet, default=float("inf"))
        if not waiting:
            return
        waiting.sort(key=lambda each: each[0])
        # They change places only with each other. Behind the steps of effects, which go
        # by seconds and keep theirs, a light might never have its turn.
        places = iter(sorted(e.due for _, e in waiting if e.due <= now))
        for _, entry in waiting:
            entry.pushed += 1
            at = next(places) if entry.due <= now else entry.due
            self._put_on_heap(entry, lane, at)
        self._wake(lane, min(entry.due for _, entry in waiting))

    def _run(self, lane: _Lane) -> None:
        me = threading.current_thread()
        while True:
            with self._changed:
                if lane.sleeper is me:
                    lane.sleeper = None
                if me not in lane.threads:
                    return  # its draw hung, and the lane went on without it
                if lane.needs_threads > 1:
                    most = self._most_threads(lane)
                    lane.needs_threads = min(lane.needs_threads, most)
                now = self._clock()
                if now >= self._beat.next_at:
                    self._keep_beat(now)
                if now >= lane.line_up_at:
                    self._line_up(lane, now)
                entry = self._next(lane)
                due = float("inf") if entry is None else entry.due
                if due > now:
                    due = min(due, self._beat_is_due_at(lane))
                is_too_many = len(lane.threads) > lane.needs_threads
                if due == float("inf") or self._stopped or is_too_many:
                    self._leave(lane, me)
                    return
                wait = due - now
                # Only one waits for the time, also if this is due before that: whoever
                # put it on the list has woken it.
                if wait > 0 and lane.sleeper:
                    lane.work.wait()
                    continue
                if wait > 0 or entry is None:
                    lane.sleeper, lane.sleeps_until = me, due
                    has_time = not self._is_too_much(lane)
                    if has_time and (entry is None or not entry.fills_its_time):
                        lane.no_time_since = None
                    lane.due_sooner.wait(wait)
                    if has_time and self._clock() - now > LONGEST_PAUSE_BEHIND_S:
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
                    lane.late_by += SHARE_OF_ONE_WAIT * (entry.late_by - lane.late_by)
                    self._count_work(lane, cost, ended)
                self._drawn(entry, now, due_in, cost)
                if me in lane.threads and lane.name is _LaneName.MAIN:
                    self._make_room(lane)

    def _take(self, entry: _Entry, lane: _Lane, now: float) -> None:
        """This thread draws entry, the next one on lane. The caller holds the lock."""
        heapq.heappop(lane.heap)
        entry.late_by, entry.began = entry.is_late_by(now), now
        entry.drawn_at_number = self._beat.number
        entry.drawing_since, entry.drawing_on = now, threading.current_thread()
        if lane.needs_threads == 1 or not self._has_work(lane):
            return  # there is no other thread to do it, or nothing to do
        if len(lane.threads) < lane.needs_threads:
            self._start_second_thread(lane)  # the last one had nothing to do, and went
        else:
            lane.work.notify()

    def _cost_of(self, took: float, worked: float, lane: _Lane) -> float:
        """What a draw cost, in seconds, that took so long by the clock, and worked for
        so much processor time.

        One thread is busy with a draw for as long as that takes. With two on the lane,
        a draw also waits for the other's interpreter lock, which says nothing about
        its light: with lights that all waited, each looked slow in turn. A draw that
        waits for something else still counts, as its thread draws nothing meanwhile.
        Windows counts processor time in steps of 16 ms, hence at most what it took."""
        threads = len(lane.threads)
        return took if threads < 2 else max(took / threads, min(worked, took))

    def _count_work(self, lane: _Lane, cost: float, now: float) -> None:
        """Take the second thread from lane once one is enough. The caller holds the
        lock."""
        if lane.needs_threads == 1:
            return
        lane.worked += cost
        counted_for = now - lane.counted_since
        if counted_for < COUNT_WORK_FOR_S:
            return
        if lane.worked < ONE_THREAD_IS_ENOUGH * counted_for:
            lane.needs_threads = 1
            lane.work.notify_all()
        lane.counted_since, lane.worked = now, 0.0

    def _draw(self, entry: _Entry, began: float) -> float | OnTheBeat | None:
        try:
            return entry.drawn.draw()
        except BaseException:  # a panic in a library is no Exception
            if began - entry.error_logged_at >= ERROR_LOG_INTERVAL_S:
                entry.error_logged_at = began
                _LOGGER.exception("%s: drawing failed", entry.drawn.name)
            return AFTER_AN_ERROR_S

    def _drawn(
        self,
        entry: _Entry,
        began: float,
        due_in: float | OnTheBeat | None,
        cost: float,
    ) -> None:
        """entry's draw has ended: put it back on the list, or take it off. The
        caller holds the lock."""
        ended = self._clock()
        took = min(ended - began, HANG_AFTER_S)
        entry.average += SHARE_OF_ONE_DRAW * (min(cost, HANG_AFTER_S) - entry.average)
        entry.drawing_since = entry.drawing_on = None
        self._changed.notify_all()
        if due_in is None and entry.added_again:
            due_in = 0.0  # it was done before it was added again
        entry.added_again = False
        if due_in is None or not entry.wanted or self._stopped:
            if self._entries.get(entry.drawn) is entry:
                del self._entries[entry.drawn]
            if not self._entries:
                self._wake_all()
            return
        entry.ended = ended
        entry.on_the_beat = due_in if isinstance(due_in, OnTheBeat) else None
        if isinstance(due_in, OnTheBeat):
            due_in = self._beat_was_missed(entry, due_in)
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

    def _beat_was_missed(self, entry: _Entry, goes_by: OnTheBeat) -> float:
        """The seconds until entry is due, whose turn came again while it was drawn: once,
        however often that was. Or forever, as it waits for the beat. The caller holds
        the lock."""
        number = self._beat.number
        entry.waits_for_beat = not entry.has_its_turn(goes_by, number)
        if entry.waits_for_beat:
            return float("inf")
        entry.due_at_number = number
        return max(SHORTEST_PAUSE_S, entry.soonest(goes_by) - entry.ended)

    def _make_late(self, entry: _Entry, slow_at: float, now: float) -> None:
        """The caller holds the lock, and pushes entry."""
        still_slow = slow_at - entry.back_since < STILL_SLOW_WITHIN_S
        entry.late_for = (
            min(2 * entry.late_for, LATE_FOR_AT_MOST_S) if still_slow else LATE_FOR_S
        )
        entry.lane, entry.late_since = _LaneName.LATE, now

    def _make_room(self, lane: _Lane) -> None:
        """If lane is behind, give it a second thread, or make its costliest light late
        work, so that the others get their frames. The caller holds the lock."""
        now = self._clock()
        if self._behind_for(lane, now) < MAKE_ROOM_AFTER_S:
            return
        may_have_another = lane.needs_threads < self._most_threads(lane)
        late_enough = LATE_ENOUGH_FOR_TWO_S if may_have_another else LATE_ENOUGH_S
        if lane.late_by < late_enough:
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
        if may_have_another:
            self._start_second_thread(lane)
            return
        may_go = [entry for entry in waiting if entry.average >= WORTH_MOVING_S]
        if not may_go:
            return
        costliest = max(may_go, key=lambda entry: entry.average)
        self._make_late(costliest, now, now)
        self._push(costliest)
        lane.behind_since = None

    def _is_too_much(self, lane: _Lane) -> bool:
        """Whether the lights on lane would take its threads longer than there is, had
        each all its frames. There are pauses all the same: when many are due at once,
        those at 120 lose frames that no pause makes up for. The caller holds the
        lock."""
        asks = sum(
            entry.average / (entry.on_the_beat.half_beats * BEAT_S / 2)
            for entry in self._entries.values()
            if entry.on_the_beat is not None and entry.lane is lane.name
        )
        return asks > len(lane.threads)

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
        while True:
            with self._changed:
                if self._stopped or not self._entries:
                    self._watch = None
                    return
                for lane in self._lanes.values():
                    # Its thread could not be started when it got work.
                    if not lane.threads and self._has_work(lane):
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
