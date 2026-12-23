"""The log records LedFx shows to its clients (#2183)."""

import asyncio
import copy
import logging
from collections import deque
from collections.abc import Callable, Generator
from contextlib import contextmanager

from typing_extensions import override

from ledfx.log_formatter import LogFormatter
from ledfx.loop_thread import assert_loop_thread, call_on_loop, on_loop_thread

# The log websocket's own module: its records would feed the websocket back.
_LOG_WEBSOCKET_LOGGER = "ledfx.api.log"


class LogQueue(logging.Handler):
    """A root-logger handler that keeps the latest INFO and higher records,
    and gives them and each new one to every reader.

    Every thread logs, but an asyncio queue belongs to its loop: a record
    logged off the loop is handed to the loop, which queues it. Once the
    loop has closed, call_on_loop drops it.

    The hand-off cannot log back into this handler: call_on_loop reports a
    dropped call at DEBUG, below this handler's INFO level.
    """

    def __init__(self, loop: asyncio.AbstractEventLoop, maxsize: int = 100) -> None:
        super().__init__(level=logging.INFO)
        self.setFormatter(LogFormatter())
        self._maxsize = maxsize
        self._latest: deque[logging.LogRecord] = deque(maxlen=maxsize)
        self._readers: set[asyncio.Queue[logging.LogRecord]] = set()
        self._followers: list[Callable[[logging.LogRecord], None]] = []
        self._loop = loop

    @contextmanager
    def reader(self) -> Generator[asyncio.Queue[logging.LogRecord], None, None]:
        """A queue with the latest records, which gets each new one while the
        block runs. Each reader has its own: one that falls behind loses its
        oldest records, and no other reader's. Loop only."""
        assert_loop_thread(self._loop)
        records: asyncio.Queue[logging.LogRecord] = asyncio.Queue(self._maxsize)
        for record in self._latest:
            records.put_nowait(record)
        self._readers.add(records)
        try:
            yield records
        finally:
            self._readers.remove(records)

    def follow(
        self, on_record: Callable[[logging.LogRecord], None]
    ) -> Callable[[], None]:
        """Call on_record with the latest records, and with each new one until
        the returned function is called. It must not log. Loop only."""
        assert_loop_thread(self._loop)
        for record in self._latest:
            on_record(record)
        self._followers.append(on_record)
        return lambda: self._followers.remove(on_record)

    def install(self) -> None:
        """Start receiving every record logged in this process."""
        logging.getLogger().addHandler(self)

    def remove(self) -> None:
        """Stop receiving records: the loop is going away, and an in-process
        restart installs the new core's LogQueue."""
        logging.getLogger().removeHandler(self)

    @override
    def emit(self, record: logging.LogRecord) -> None:
        """Safe from any thread."""
        if record.name == _LOG_WEBSOCKET_LOGGER:
            return
        sendable = self._sendable_copy(record)
        if on_loop_thread(self._loop):
            self._give_to_readers(sendable)
        else:
            call_on_loop(self._loop, self._give_to_readers, sendable)

    def _sendable_copy(self, record: logging.LogRecord) -> logging.LogRecord:
        """A copy of ``record`` with its message formatted and no arguments
        or exception, as logging's QueueHandler prepares one: the websocket
        sends its fields as JSON, and the logging thread may still change
        the objects the original refers to."""
        message = self.format(record)
        sendable = copy.copy(record)
        sendable.message = message
        sendable.msg = message
        sendable.args = None
        sendable.exc_info = None
        sendable.exc_text = None
        sendable.stack_info = None
        return sendable

    def _give_to_readers(self, record: logging.LogRecord) -> None:
        """Loop only."""
        self._latest.append(record)
        for records in self._readers:
            if records.full():
                records.get_nowait()
            records.put_nowait(record)
        for on_record in tuple(self._followers):
            on_record(record)
