"""Checks and hand-offs for code that must run on the main event loop.

The threading model they support is described in
docs/developer/threading_model.md. This module imports only the standard
library, so any LedFx module can use it without an import cycle.
"""

import asyncio
import logging
import threading
from collections.abc import Callable
from typing import TypeVarTuple

_LOGGER = logging.getLogger(__name__)

_Args = TypeVarTuple("_Args")


def on_loop_thread(loop: asyncio.AbstractEventLoop) -> bool:
    """Whether the caller is running inside ``loop`` (one of its callbacks
    or tasks). Safe from any thread."""
    try:
        return asyncio.get_running_loop() is loop
    except RuntimeError:  # no loop runs on this thread
        return False


def assert_loop_thread(loop: asyncio.AbstractEventLoop | None) -> None:
    """Raise RuntimeError if ``loop`` is running and the caller is not on it.

    Put it first in a method documented as "loop only". It does nothing
    while no loop runs (``loop`` is None, not started yet, stopped or
    closed): at startup, at shutdown and in tests without a loop, the
    thread that owns the object is the only caller. Safe from any thread.
    """
    if loop is None or not loop.is_running():
        return
    if on_loop_thread(loop):
        return
    raise RuntimeError(
        "This must run on the event loop thread, "
        f"not on thread {threading.current_thread().name!r}"
    )


def call_on_loop(
    loop: asyncio.AbstractEventLoop,
    callback: Callable[[*_Args], object],
    *args: *_Args,
) -> None:
    """Hand ``callback(*args)`` to ``loop``, which runs it on its own
    thread. Safe from any thread.

    The call is always queued with call_soon_threadsafe, even when the
    caller is already on the loop: it never runs inside the caller, so a
    caller holding a lock or iterating a list cannot be re-entered, and
    calls run in the order they were made. A loop that has not started
    yet runs the call once it starts.

    If the loop is closed (shutdown), the call is dropped and logged at
    debug: a foreign thread such as paho's must not die on the error.
    """
    try:
        loop.call_soon_threadsafe(callback, *args)
    except RuntimeError:  # the loop closed during shutdown
        _LOGGER.debug("Event loop closed; dropped %r", callback)
