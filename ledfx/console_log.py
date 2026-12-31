"""LedFx's log on the console, which a thread of its own writes.

A console can stop taking text: that of Windows does for as long as some of its text is
selected. Whoever writes to it then waits, so nothing that draws a light or answers a
page may do it.
"""

import logging
import threading
from collections import deque
from contextlib import suppress
from typing import TextIO

from typing_extensions import override

MOST_LINES_WAITING = 5_000
# How long the end of LedFx waits for a console that still has lines to take.
LAST_LINES_SECONDS = 2.0


def _stream_of_its_own(stream: TextIO) -> TextIO:
    """A second stream to where this one goes. A write that waits keeps the lock of its
    stream, and Python itself needs the one of sys.stderr to end."""
    try:
        return open(
            stream.fileno(),
            "w",
            encoding=stream.encoding,
            errors=stream.errors,
            closefd=False,
        )
    except (OSError, ValueError):  # it is no file, as in a test
        return stream


class ConsoleHandler(logging.Handler):
    """Makes each record into text on the thread that logs it, and never waits for the
    console. While too many lines wait, it leaves out the oldest, and says how many.

    Not Python's QueueListener with a StreamHandler: its stop() waits for as long as the
    console does, and so does logging.shutdown() for the lock of the StreamHandler.
    """

    def __init__(self, stream: TextIO, most_lines: int = MOST_LINES_WAITING) -> None:
        super().__init__()
        self._console = _stream_of_its_own(stream)
        # Each line with its number, counted from 1.
        self._waiting: deque[tuple[int, str]] = deque(maxlen=most_lines)
        self._logged = 0
        self._written = 0  # the number of the last line that the console took
        self._is_closed = False
        self._changed = threading.Condition()
        threading.Thread(
            target=self._write_lines, name="Console log", daemon=True
        ).start()

    @override
    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)
        except Exception:  # noqa: BLE001 - as every handler of Python does
            self.handleError(record)
            return
        with self._changed:
            self._logged += 1
            self._waiting.append((self._logged, line))
            self._changed.notify_all()

    @override
    def flush(self) -> None:
        """Wait until the console has every line logged so far, but not for long.
        Python calls it as LedFx ends, whether it is stopped or crashes."""
        with self._changed:
            last = self._logged
            self._changed.wait_for(
                lambda: self._written >= last, timeout=LAST_LINES_SECONDS
            )

    @override
    def close(self) -> None:
        with self._changed:
            self._is_closed = True
            self._changed.notify_all()
        super().close()

    def _write_lines(self) -> None:
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self._waiting or self._is_closed)
                if not self._waiting:
                    return
                number, line = self._waiting.popleft()
            left_out = number - self._written - 1
            if left_out:
                line = (
                    f"[Lines left out here: {left_out}. The console took no text for a"
                    f" while. ledfx.log has them.]\n{line}"
                )
            with suppress(OSError, ValueError):  # the console is gone
                self._console.write(f"{line}\n")
                self._console.flush()
            with self._changed:
                self._written = number
                self._changed.notify_all()
