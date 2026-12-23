"""An event loop running on a thread of its own, for threading tests."""

import asyncio
import threading
from collections.abc import Generator
from contextlib import contextmanager


class LoopInThread:
    """An event loop and the thread that runs it."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name="test loop")


@contextmanager
def loop_running_in_another_thread() -> Generator[LoopInThread, None, None]:
    """Run a new event loop on its own thread until the block ends."""
    running = LoopInThread()
    started = threading.Event()
    running.loop.call_soon(started.set)
    running.thread.start()
    try:
        # Inside the try: a loop that starts too late is still stopped and
        # its thread joined, so it cannot keep pytest from exiting.
        assert started.wait(timeout=5), "the test loop did not start"
        yield running
    finally:
        running.loop.call_soon_threadsafe(running.loop.stop)
        running.thread.join(timeout=5)
        running.loop.close()
