"""Sending to lights while nothing draws for them.

Many lights show something of their own again when no frame comes for a while. A
WLED does so after its realtime timeout: 2.5 s unless its owner set another, from
0.1 s on, and 1 s over UDP Realtime, where LedFx names it.
"""

import asyncio
from collections.abc import Callable

from ledfx.loop_thread import assert_loop_thread

# Beats every timeout of 0.3 s or more, and a packet or two may be lost before one
# of 1 s is over. A light that is drawn for gets 60 frames a second, not 4.
RESEND_S = 0.25


class Repeater:
    """Calls send every RESEND_S seconds between start and stop. Loop only."""

    def __init__(
        self, loop: asyncio.AbstractEventLoop, send: Callable[[], None]
    ) -> None:
        self._loop = loop
        self._send = send
        self._timer: asyncio.TimerHandle | None = None

    def start(self) -> None:
        """Does nothing when it runs."""
        assert_loop_thread(self._loop)
        if self._timer is None:
            self._wait()

    def stop(self) -> None:
        assert_loop_thread(self._loop)
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _wait(self) -> None:
        self._timer = self._loop.call_later(RESEND_S, self._send_and_wait)

    def _send_and_wait(self) -> None:
        # First, so that send can stop it, and an error in it doesn't.
        self._wait()
        self._send()
