"""Notices that PortAudio's stream sends no more blocks, or has ended.

PortAudio doesn't tell. When a sound server dies, the stream even goes on saying
that it is active. So the audio thread counts its blocks, and the loop looks at
the count now and then. It counts these looks, not the time: after the computer
slept, a clock would say that the last block came long ago.
"""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass

from ledfx.configuration.models import AudioConfig

_LOGGER = logging.getLogger(__name__)

STALL_CHECK_SECONDS = 2.5
# So many checks in a row without a new block are a stall.
STALL_CHECKS = 2
# Each try without a block after it doubles the wait for the next, up to this.
STALL_RETRY_MAX_SECONDS = 60.0

_MOST_CHECKS = int(STALL_RETRY_MAX_SECONDS / STALL_CHECK_SECONDS)


@dataclass(frozen=True)
class SeenInput:
    """What there is to see of the input at one moment."""

    # Which choice of an input it is: its number, or its config until its turn comes.
    chosen: AudioConfig | int
    stream: object | None  # None: it is closed
    blocks: int  # how many came until now, from any stream
    ended: bool
    # Whether something is wrong if no block came: not while nothing listens, say.
    should_send: bool


class StallWatch:
    """Calls reopen on the loop with what it saw, when the input has stalled. It
    begins with each stream that opens, and goes on until that is closed; after a
    stall also then, as the stream may have failed to open again. Loop only."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        see: Callable[[], SeenInput | None],
        reopen: Callable[[SeenInput], None],
    ) -> None:
        """see returns None when there is nothing to watch."""
        self._loop = loop
        self._see = see
        self._reopen = reopen
        self._timer: asyncio.TimerHandle | None = None
        self._chosen: AudioConfig | int | None = None
        self._blocks = 0
        self._forget()

    def _forget(self) -> None:
        """It works, or it is another input."""
        self._stalled = False
        self._missed = 0  # checks in a row without a new block
        self._patience = STALL_CHECKS  # so many of them until the next try

    def start(self) -> None:
        """A stream has opened: it gets the whole wait."""
        self.stop()
        self._missed = 0
        if self._see() is None:
            self._forget()
        else:
            self._wait()

    def stop(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _wait(self) -> None:
        self._timer = self._loop.call_later(STALL_CHECK_SECONDS, self._check)

    def _check(self) -> None:
        self._timer = None
        seen = self._see()
        if seen is None:
            self._forget()
            return
        if seen.chosen != self._chosen:
            self._chosen = seen.chosen
            did_not_open = self._stalled and seen.stream is None
            self._forget()
            # An input chosen meanwhile, which is not there either.
            self._stalled = did_not_open
        if seen.stream is None and not self._stalled:
            return
        self._wait()
        has_new_blocks = seen.blocks != self._blocks
        self._blocks = seen.blocks
        if has_new_blocks and seen.stream is not None and not seen.ended:
            if self._stalled:
                _LOGGER.info("The audio input sends sound again.")
            self._forget()
        elif seen.should_send:
            self._missed += 1
            if self._missed >= self._patience:
                self._try_again(seen)

    def _try_again(self, seen: SeenInput) -> None:
        if not self._stalled:
            _LOGGER.warning("The audio input stopped sending. LedFx opens it again.")
        self._stalled = True
        self._missed = 0
        self._reopen(seen)

    def tried(self) -> None:
        """A reopening had its turn and was not skipped: the next one waits
        longer."""
        self._patience = min(2 * self._patience, _MOST_CHECKS)
        _LOGGER.debug("The next try is after %s checks", self._patience)
