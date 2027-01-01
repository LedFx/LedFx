"""The beat from the network of Beat This! Live, which runs on a thread of its own.

aubio-ledfx has the network (aubio.livebeat), and LedFx its weights, a file of 4 MB.
It is read when the first sound comes for the network, and never if nobody chose it.

The audio thread only hands each block over, when all else is done with it, and reads
the newest answer. It never waits. The network works with Python's lock released, so
neither the audio thread nor the drawing waits for it.
"""

import hashlib
import logging
import queue
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import aubio
import numpy as np

from ledfx.consts import LEDFX_ASSETS_PATH
from ledfx.messages import Message

_LOGGER = logging.getLogger(__name__)

# aubio-ledfx's scripts/livebeat/export_livebeat.py made it from the checkpoint of its
# authors, whose license is in ledfx/licenses/beat-this-live.txt.
WEIGHTS = Path(LEDFX_ASSETS_PATH) / "live-zero.bin"
WEIGHTS_SHA256 = "1b44b8e5a9f40f7ff85add1b9db01d613fb70a19852180ab56a9e9c3519bb384"

# An answer older than this says nothing about now: the other tracker counts meanwhile.
FRESH_S = 0.1
# After that, it counts again with its first beat once its answers were fresh for so
# long: the lights would jump with each change from one to the other.
STEADY_S = 2.0
# With more than this to catch up on, the computer slept: it starts anew.
MOST_WAITING_S = 5.0
# The thread ends when no sound came for so long, and starts with the next.
IDLE_S = 10.0
# The network takes 2 to 5 % of a core of a fast PC. Where it takes more than this share
# of the time, over LOAD_S, the computer is too slow for it.
MOST_LOAD = 0.5
LOAD_S = 5.0

# How even the last beats have to be to tell the next one early.
_SURE = 0.5


@dataclass(frozen=True, slots=True)
class Answer:
    """What the network knew after so many blocks."""

    blocks: int  # how many it had heard since it started anew
    count: int  # beats so far
    # From the last beat to the end of the last block. Below 0: the beat is ahead.
    since_beat_s: float
    position: float  # of the last block's end, in beats: its clock runs evenly
    period_s: float
    bpm: float
    confidence: float
    holds: bool = False  # in silence, where its beats are only assumed


_NOTHING_YET = Answer(0, 0, 0.0, 0.0, 0.0, 0.0, 0.0)


def read_weights() -> bytes:
    """The network's weights. A ValueError if they are damaged: aubio takes some damaged
    ones, and finds no beat with them."""
    weights = WEIGHTS.read_bytes()
    if hashlib.sha256(weights).hexdigest() != WEIGHTS_SHA256:
        raise ValueError(f"{WEIGHTS.name} is damaged")
    return weights


class LiveBeat:
    """The network, its thread, and its newest answer. hand_over(), start_anew() and the
    properties are for the audio thread."""

    def __init__(
        self, hop: int, rate: int, hold_s: float, on_problem: Callable[[], None]
    ) -> None:
        # Why it can't run, for people. on_problem is called when there is one, on the
        # network's thread.
        self.problem: Message | None = None
        self._on_problem = on_problem
        # For how long the beat goes on through silence. It can change at any time.
        self.hold_s = hold_s
        self._hop = hop
        self._rate = rate
        self._block_s = hop / rate
        # A block and the start that it belongs to, or None, which only wakes the
        # thread.
        self._waiting: queue.SimpleQueue[tuple[int, np.ndarray] | None] = (
            queue.SimpleQueue()
        )
        self._lock = threading.Lock()  # guards the two below
        self._runs = False
        self._closed = False
        self._failed = False
        # For the network's thread, and for the next one when that has ended: the start
        # whose blocks the network hears, and how many it has heard.
        self._tracker: aubio.livebeat | None = None
        self._hears = -1
        self._heard = 0
        # Which start the blocks belong to: an answer from before it doesn't count.
        self._start = 0
        self._answer: tuple[int, Answer] = (0, _NOTHING_YET)
        self._handed_over = 0
        self._load = 0.0
        self._count = 0  # the beats that hear() has told
        self._told_early = False
        self._away = 0  # blocks until it may count again
        self.since_beat_s = 0.0

    def hand_over(self, block: np.ndarray) -> None:
        """Give the network a block. It gets a copy."""
        if self._failed or self._closed:
            return
        if (self._handed_over - self.answer.blocks) * self._block_s > MOST_WAITING_S:
            self.start_anew()  # the thread skips what is from before
        self._handed_over += 1
        self._waiting.put((self._start, block.copy()))
        with self._lock:
            if self._runs:
                return
            self._runs = True
        threading.Thread(target=self._run, name="Live beat", daemon=True).start()

    def start_anew(self) -> None:
        """Forget the music so far."""
        self._start += 1
        self._handed_over = 0
        self._count = 0
        self._told_early = False

    def close(self) -> None:
        self._closed = True
        self._waiting.put(None)

    @property
    def answer(self) -> Answer:
        start, answer = self._answer
        return answer if start == self._start else _NOTHING_YET

    def is_fresh(self) -> bool:
        """Whether the newest answer is new enough to go by."""
        late = (self._handed_over - self.answer.blocks) * self._block_s
        return not self._failed and self.answer.blocks > 0 and late <= FRESH_S

    def hear(self, advance_s: float) -> bool | None:
        """Whether a beat is due, advance_s before its time, in the block that will be
        handed over next. None while there is no fresh answer: then the other tracker
        counts. Once for each block."""
        if not self.is_fresh():
            if self._handed_over * self._block_s > FRESH_S:  # not just the start
                self._away = round(STEADY_S / self._block_s)
                self._told_early = False
            return None
        answer = self.answer
        if self._away:
            self._away = max(1, self._away - 1)
            if self._away > 1 or answer.count == self._count:
                self._count = answer.count
                return None
            self._away = 0
        behind = self._handed_over - answer.blocks + 1
        self.since_beat_s = max(0.0, answer.since_beat_s + behind * self._block_s)
        period = answer.period_s
        if answer.count != self._count:
            self._count = answer.count
            told, self._told_early = self._told_early, False
            return not told and self.since_beat_s <= FRESH_S
        if advance_s <= 0 or not (answer.holds or answer.confidence >= _SURE):
            return False
        if self.since_beat_s > 1.25 * period:
            self._told_early = False  # the beat that was told didn't come
        elif not self._told_early and self.since_beat_s + advance_s >= period:
            self._told_early = True
            return True
        return False

    def phase(self, advance_s: float) -> float | None:
        """How far into the beat the music is, 0 to 1, or None before a tempo is known.
        By the network's clock, which runs on through a missed or an extra beat."""
        answer = self.answer
        if answer.period_s <= 0:
            return None
        behind = self._handed_over - answer.blocks + 1
        since = behind * self._block_s + advance_s
        return (answer.position + since / answer.period_s) % 1.0

    def _run(self) -> None:
        try:
            self._listen()
        except Exception:
            _LOGGER.exception("The live beat network failed: going on with beatnn.")
            self._give_up(
                Message(
                    "live_beat_failed",
                    "Beat This! Live doesn't work here, so LedFx uses beatnn instead.",
                )
            )

    def _give_up(self, problem: Message) -> None:
        self._failed = True
        self.problem = problem
        if not self._closed:
            self._on_problem()

    def _listen(self) -> None:
        tracker = self._tracker
        if tracker is None:
            tracker = aubio.livebeat(read_weights(), self._hop, self._rate)
            self._tracker = tracker
            _LOGGER.info("The live beat network runs.")
        hold_s = None
        while not self._closed:
            try:
                item = self._waiting.get(timeout=IDLE_S)
            except queue.Empty:
                with self._lock:
                    if self._waiting.empty():
                        self._runs = False
                        return
                continue
            if item is None:
                continue
            start, block = item
            if start != self._start:
                continue
            if start != self._hears:
                tracker.reset()
                self._hears, self._heard = start, 0
            if hold_s != self.hold_s:
                hold_s = self.hold_s
                tracker.set_hold_s(hold_s)
            began = time.perf_counter()
            tracker(block)
            took = time.perf_counter() - began
            self._heard += 1
            self._answer = (
                start,
                Answer(
                    blocks=self._heard,
                    count=tracker.get_count(),
                    since_beat_s=self._since(
                        self._heard * self._hop, tracker.get_last()
                    ),
                    position=tracker.get_position(),
                    period_s=tracker.get_period_s(),
                    bpm=tracker.get_bpm(),
                    confidence=tracker.get_confidence(),
                    holds=tracker.is_holding(),
                ),
            )
            if self._is_too_slow(took):
                _LOGGER.warning(
                    "This computer is too slow for the live beat network:"
                    " going on with beatnn."
                )
                self._give_up(
                    Message(
                        "live_beat_too_slow",
                        "This computer is too slow for Beat This! Live, so LedFx uses "
                        "beatnn instead.",
                    )
                )
                return

    def _since(self, now: int, beat: int) -> float:
        """Seconds from a beat to now, both in samples. The beat's time wraps after
        2**32 of them, a day and a half, and it can be ahead."""
        samples = (now - beat + 2**31) % 2**32 - 2**31
        return samples / self._rate

    def _is_too_slow(self, took: float) -> bool:
        share = self._block_s / LOAD_S
        self._load += share * (took / self._block_s - self._load)
        return self._load > MOST_LOAD
