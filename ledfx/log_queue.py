"""The log records the log websocket shows (#2183)."""

import asyncio
import copy
import logging

from typing_extensions import override

from ledfx.loop_thread import call_on_loop, on_loop_thread

# The log websocket's own module: its records would feed the websocket back.
_LOG_WEBSOCKET_LOGGER = "ledfx.api.log"


class LogQueue(logging.Handler):
    """A root-logger handler that keeps the latest INFO and higher records
    in ``queue``, for the log websocket, dropping the oldest record when
    it is full.

    Every thread logs, but an asyncio queue belongs to its loop: a record
    logged off the loop is handed to the loop, which queues it. Once the
    loop has closed, call_on_loop drops it.

    The hand-off cannot log back into this handler: call_on_loop reports a
    dropped call at DEBUG, below this handler's INFO level.
    """

    def __init__(self, loop: asyncio.AbstractEventLoop, maxsize: int = 100) -> None:
        super().__init__(level=logging.INFO)
        self.queue: asyncio.Queue[logging.LogRecord] = asyncio.Queue(maxsize=maxsize)
        self._loop = loop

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
            self._put_dropping_oldest(sendable)
        else:
            call_on_loop(self._loop, self._put_dropping_oldest, sendable)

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

    def _put_dropping_oldest(self, record: logging.LogRecord) -> None:
        """Loop only."""
        if self.queue.full():
            self.queue.get_nowait()
        self.queue.put_nowait(record)
