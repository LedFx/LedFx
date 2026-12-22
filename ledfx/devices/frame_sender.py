"""The thread that sends a device's frames, for a device whose sends can
wait (Device.SENDS_CAN_WAIT): a serial line, a TCP connection, a DTLS stream,
a strip's driver.

The thread that draws hands each frame over and goes on at once. The sender
keeps one frame: a newer one replaces a frame not sent yet, so a slow light
shows the newest picture as often as it can, and the drawing never waits for
it. See docs/developer/threading_model.md.
"""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Generic

import numpy as np
from numpy.typing import NDArray

from ledfx.devices.output_supervisor import OpenedOutput, OutputT

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class WaitingFrame(Generic[OutputT]):
    """A frame handed over, and the output kept open for it
    (OutputSupervisor.start_send)."""

    frame: NDArray[np.generic]
    opened: OpenedOutput[OutputT]


class FrameSender(Generic[OutputT]):
    """One thread that sends the frames handed to it, the newest first.

    send sends a frame through its output and ends the send it was kept open
    for; drop only ends it. Neither may raise. Its lock is a leaf: nothing is
    sent while it is held."""

    def __init__(
        self,
        name: str,
        send: Callable[[WaitingFrame[OutputT]], None],
        drop: Callable[[WaitingFrame[OutputT]], None],
    ) -> None:
        self._send = send
        self._drop = drop
        self._changed = threading.Condition()
        self._waiting: WaitingFrame[OutputT] | None = None
        # Set by finish: send what waits, then end. A frame handed over from
        # then on is dropped.
        self._finishing = False
        # Set while a frame is being sent.
        self._sending = False
        # A daemon: a send that hangs in a driver can't keep LedFx running.
        self._thread = threading.Thread(
            name=f"Sender: {name}", target=self._run, daemon=True
        )
        self._thread.start()

    def hand_over(self, waiting: WaitingFrame[OutputT]) -> None:
        """Send waiting next, in place of a frame not sent yet; or drop it
        after finish, so that it can't take the place of the last, black
        frame. Safe from any thread, and never waits for a send."""
        with self._changed:
            if self._finishing:
                dropped = waiting
            else:
                dropped, self._waiting = self._waiting, waiting
                self._changed.notify()
        if dropped is not None:
            self._drop(dropped)

    def finish(self, last: WaitingFrame[OutputT] | None = None) -> None:
        """Send the frame that waits, often the black one, then end; or last
        in place of it: no frame handed over can come after last. Safe
        from any thread, and returns at once: the output does not close
        before that frame has been sent (start_send)."""
        dropped = None
        with self._changed:
            if last is not None:
                if self._finishing:
                    dropped = last
                else:
                    dropped, self._waiting = self._waiting, last
            self._finishing = True
            self._changed.notify()
        if dropped is not None:
            self._drop(dropped)

    def wait_until_sent(self, timeout: float) -> bool:
        """Wait, at most timeout seconds, until every frame handed over has
        been sent or dropped. Returns whether it has. For tests."""
        with self._changed:
            return self._changed.wait_for(
                lambda: self._waiting is None and not self._sending, timeout
            )

    def join(self, timeout: float) -> bool:
        """Wait, at most timeout seconds, for the thread to end after
        finish. Returns whether it has. For tests and shutdown."""
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _run(self) -> None:
        while True:
            with self._changed:
                while self._waiting is None and not self._finishing:
                    self._changed.wait()
                waiting, self._waiting = self._waiting, None
                if waiting is None:
                    return
                self._sending = True
            try:
                self._send(waiting)
            finally:
                with self._changed:
                    self._sending = False
                    self._changed.notify_all()
