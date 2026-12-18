"""Bookkeeping for the signal handlers LedFx installs while it runs."""

import asyncio
import signal
from collections.abc import Callable, Sequence
from types import FrameType

# What signal.getsignal returns and signal.signal takes.
SignalHandler = Callable[[int, FrameType | None], None] | int | signal.Handlers | None


class InstalledSignalHandler:
    """A handler LedFx installed for signum, and the handler it replaced.

    loop is the event loop it was installed on with add_signal_handler, or
    None for one installed with signal.signal.
    """

    def __init__(
        self,
        signum: signal.Signals,
        previous: SignalHandler,
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> None:
        self.signum = signum
        self.previous = previous
        self.loop = loop

    def restore(self) -> None:
        """Put the replaced handler back."""
        if self.loop is not None:
            self.loop.remove_signal_handler(self.signum)
        if self.previous is not None:
            signal.signal(self.signum, self.previous)


def restore_all(installed: Sequence[InstalledSignalHandler]) -> None:
    """Restore installed handlers, the last installed first."""
    for handler in reversed(installed):
        handler.restore()


class RunOnLoop:
    """A signal.signal handler that runs callback on the loop.

    Python runs signal handlers on the main thread, between two bytecodes;
    call_soon_threadsafe hands the work to the loop instead. For event loops
    without add_signal_handler (Windows).
    """

    def __init__(
        self, loop: asyncio.AbstractEventLoop, callback: Callable[[], None]
    ) -> None:
        self.loop = loop
        self.callback = callback

    def handle(self, received: int, frame: FrameType | None) -> None:
        self.loop.call_soon_threadsafe(self.callback)
