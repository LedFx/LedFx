"""LedFx's log as it sets it up at the start, for a test."""

import io
import logging
import sys
import threading
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from ledfx.__main__ import setup_logging

# setup_logging changes the level of these.
_QUIET = ("aiohttp.access", "zeroconf", "lifx", "PIL", "urllib3")


@contextmanager
def logging_set_up(
    loglevel: int, folder: Path, console: io.StringIO
) -> Generator[None, None, None]:
    root = logging.getLogger()
    loggers = [root, *map(logging.getLogger, _QUIET)]
    levels = [logger.level for logger in loggers]
    handlers = list(root.handlers)
    with (
        patch.object(sys, "stderr", console),
        patch.object(sys, "excepthook", sys.excepthook),
        patch.object(threading, "excepthook", threading.excepthook),
    ):
        setup_logging(loglevel, str(folder))
        try:
            yield
        finally:
            for handler in set(root.handlers) - set(handlers):
                root.removeHandler(handler)
                handler.close()
            for logger, level in zip(loggers, levels, strict=True):
                logger.setLevel(level)


def shown_on(console: io.StringIO) -> str:
    """What the console shows once it has all that was logged."""
    for handler in logging.getLogger().handlers:
        handler.flush()
    return console.getvalue()
