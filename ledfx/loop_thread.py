"""Checks and hand-offs for code that must run on the main event loop.

The threading model they support is described in
docs/developer/threading_model.md. This module imports only the standard
library, so any LedFx module can use it without an import cycle.
"""

import asyncio
import logging
import threading
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import AbstractContextManager
from typing import TypeVar, TypeVarTuple

_LOGGER = logging.getLogger(__name__)

_Args = TypeVarTuple("_Args")
_Result = TypeVar("_Result")
_Failure = TypeVar("_Failure", bound=Exception)

# Tasks started by start_on_loop that have not finished. asyncio keeps only
# a weak reference to a task, so these hold them until they are done.
_tasks_in_flight: set[asyncio.Task[object]] = set()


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


class Generation:
    """Tells work started earlier that it has been superseded.

    The owner calls next() whenever it changes in a way that makes earlier
    work stale (a new sender, a deactivation, a new address). Work keeps the
    ticket of the generation it started in, and applies its result only
    while that ticket is_current(). Reading and advancing are each a single
    assignment, so both are safe from any thread; when the check must agree
    with other state, make both under the owner's lock.
    """

    def __init__(self) -> None:
        self._latest = GenerationTicket(self)

    def next(self) -> "GenerationTicket":
        """Start a new generation: every earlier ticket stops being current.
        Returns the ticket this call created, even if another caller has
        started a newer generation since."""
        new_ticket = GenerationTicket(self)
        self._latest = new_ticket
        return new_ticket

    def current(self) -> "GenerationTicket":
        """The ticket of the generation in progress, without advancing it."""
        return self._latest


class GenerationTicket:
    """One generation of a Generation, held by work started in it."""

    def __init__(self, generation: Generation) -> None:
        self._generation = generation

    def is_current(self) -> bool:
        """Whether no newer generation has started since this one."""
        return self._generation.current() is self


def start_on_loop(
    loop: asyncio.AbstractEventLoop,
    coroutine: Coroutine[object, object, object],
) -> None:
    """Run ``coroutine`` as a task on ``loop``, and forget it. Safe from any
    thread.

    The task is started through call_on_loop, so it never starts inside the
    caller. It is kept until it finishes (asyncio itself keeps only a weak
    reference to a task), and an exception it raises is logged at error
    with the coroutine's name; a cancelled task is not logged. Its result is
    dropped: a caller that needs the result or the exception awaits the
    coroutine itself instead.

    If the loop has closed (shutdown), the coroutine is closed unrun and
    the call is logged at debug.
    """
    if loop.is_closed():
        _LOGGER.debug("Event loop closed; did not start %r", coroutine)
        coroutine.close()
        return
    call_on_loop(loop, _start_task, loop, coroutine)


def _start_task(
    loop: asyncio.AbstractEventLoop,
    coroutine: Coroutine[object, object, object],
) -> None:
    """Loop only."""
    task = loop.create_task(coroutine)
    _tasks_in_flight.add(task)
    task.add_done_callback(_task_finished)


def _task_finished(task: asyncio.Task[object]) -> None:
    """Loop only: the task is done."""
    _tasks_in_flight.discard(task)
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        _LOGGER.error("%r failed", task.get_coro(), exc_info=error)


async def apply_if_current(
    work: Awaitable[_Result],
    *,
    lock: AbstractContextManager[object, bool | None],
    is_current: Callable[[], bool],
    apply: Callable[[_Result], None],
    failure: type[_Failure],
    on_failure: Callable[[_Failure], None],
    discard: Callable[[_Result], None] | None = None,
) -> bool:
    """Await blocking work off the loop, then apply its outcome only if
    nothing superseded it meanwhile. Returns whether the result was applied.

    ``work`` is the blocking part, already handed to the executor: a
    ``loop.run_in_executor(executor, blocking_call)`` future, or a coroutine
    that awaits one (``resolve_destination``). It is awaited without
    ``lock``, so no render thread or other caller waits on the network or
    the disk.

    Then, holding ``lock`` (the owner's lock over the state the outcome
    changes), ``is_current()`` says whether the outcome is still wanted:
    typically ``ticket.is_current`` for the GenerationTicket the work
    started in. The check and the change happen under the one lock, so
    nothing can supersede the outcome between them.

    - The work returned and is still current: ``apply(result)``, True.
    - The work raised ``failure`` and is still current:
      ``on_failure(error)``, False.
    - Otherwise the outcome is stale: it is dropped, False. A stale
      result is handed to ``discard``, when given, after the lock is
      released, so a result that holds a resource (an open socket or
      sender) can be closed. A stale failure is only dropped.

    Any other exception from the work, and every exception from ``apply``,
    ``on_failure`` or ``discard``, propagates: a ``failure`` raised by
    ``apply`` is a bug in applying, not a failed lookup, so it is not
    reported as one.
    """
    try:
        result = await work
    except failure as error:
        with lock:
            if is_current():
                on_failure(error)
        return False
    with lock:
        still_current = is_current()
        if still_current:
            apply(result)
    if not still_current and discard is not None:
        discard(result)
    return still_current
