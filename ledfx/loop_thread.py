"""Checks and hand-offs for code that must run on the main event loop.

The threading model they support is described in
docs/developer/threading_model.md. This module imports only the standard
library, so any LedFx module can use it without an import cycle.
"""

import asyncio
import functools
import logging
import sys
import threading
from collections.abc import Awaitable, Callable, Coroutine
from concurrent.futures import Future
from contextlib import AbstractContextManager
from types import CodeType
from typing import TypeVar, TypeVarTuple

_LOGGER = logging.getLogger(__name__)

_Args = TypeVarTuple("_Args")
_Result = TypeVar("_Result")
_Failure = TypeVar("_Failure", bound=Exception)

# Tasks started by start_on_loop that have not finished. asyncio keeps only
# a weak reference to a task, so these hold them until they are done.
_tasks_in_flight: set[asyncio.Task[object]] = set()

# Whether assert_loop_thread raises, or logs each place that calls off the loop.
# The tests ask for the first; the second follows the running core's config.
_raises = False
_dev_mode = False
_places_reported: set[tuple[str, int, CodeType]] = set()


def on_loop_thread(loop: asyncio.AbstractEventLoop) -> bool:
    """Whether the caller is running inside ``loop`` (one of its callbacks
    or tasks). Safe from any thread."""
    try:
        return asyncio.get_running_loop() is loop
    except RuntimeError:  # no loop runs on this thread
        return False


def raise_off_the_loop() -> None:
    """From now on assert_loop_thread raises, so that the tests fail on the
    mistake."""
    global _raises
    _raises = True


def raise_off_the_loop_in_dev_mode(dev_mode: bool) -> None:
    """In dev mode assert_loop_thread raises too, so that a developer sees the
    mistake at once. Each core says it when it starts: a restart in the same
    process can turn dev mode off."""
    global _dev_mode
    _dev_mode = dev_mode


def assert_loop_thread(loop: asyncio.AbstractEventLoop | None) -> None:
    """Report the caller if ``loop`` is running and it is not on it.

    Put it first in a method documented as "loop only". It does nothing
    while no loop runs (``loop`` is None, not started yet, stopped or
    closed): at startup, at shutdown and in tests without a loop, the
    thread that owns the object is the only caller. Safe from any thread.

    In the tests and in dev mode it raises RuntimeError.
    For users it logs an error with the stack, once for each method and place
    that calls it, and the call goes on: the change they asked for nearly
    always works, and refusing it would be the greater harm.
    """
    if loop is None or not loop.is_running():
        return
    if on_loop_thread(loop):
        return
    method = sys._getframe(1)
    message = (
        f"{method.f_code.co_qualname} must run on the event loop thread, "
        f"not on thread {threading.current_thread().name!r}"
    )
    if _raises or _dev_mode:
        raise RuntimeError(message)
    caller = method.f_back
    if caller is not None:
        # With the method: an executor calls all its work from one line.
        place = (caller.f_code.co_filename, caller.f_lineno, method.f_code)
        if place in _places_reported:
            return
        _places_reported.add(place)
    _LOGGER.error("%s", message, stack_info=True)


def off_the_loop(
    loop: asyncio.AbstractEventLoop,
    work: Callable[[*_Args], object],
    *args: *_Args,
    name: str,
) -> None:
    """Run ``work(*args)``, which can block for seconds, without holding
    ``loop`` up: on a daemon thread of its own, called name, if the caller is
    on it, otherwise right here. Safe from any thread.

    For a driver that may hang: LedFx's stop waits for all of the executor's
    work, but not for a daemon thread.
    """
    if not on_loop_thread(loop):
        work(*args)
        return
    threading.Thread(target=work, args=args, name=name, daemon=True).start()


async def on_a_daemon_thread(work: Callable[[], _Result], name: str) -> _Result:
    """``work()`` on a daemon thread of its own, awaited: asyncio.to_thread for
    a call that may never return. LedFx's stop waits for the executor's
    threads, but not for this one. A cancelled caller is free at once, and the
    thread ends by itself, if it does."""
    return await start_on_a_daemon_thread(asyncio.get_running_loop(), work, name)


def start_on_a_daemon_thread(
    loop: asyncio.AbstractEventLoop, work: Callable[[], _Result], name: str
) -> asyncio.Future[_Result]:
    """on_a_daemon_thread, for a caller that shares the outcome or doesn't wait
    for it here. Loop only."""
    done: asyncio.Future[_Result] = loop.create_future()

    def finish(outcome: Future[_Result]) -> None:
        if done.cancelled():
            return
        error = outcome.exception()
        if error is not None:
            done.set_exception(error)
        else:
            done.set_result(outcome.result())

    def run() -> None:
        outcome: Future[_Result] = Future()
        try:
            outcome.set_result(work())
        except Exception as exc:  # noqa: BLE001 - raised in the caller
            outcome.set_exception(exc)
        call_on_loop(loop, finish, outcome)

    threading.Thread(target=run, daemon=True, name=name).start()
    return done


def call_on_loop(
    loop: asyncio.AbstractEventLoop,
    callback: Callable[[*_Args], object],
    *args: *_Args,
) -> bool:
    """Hand ``callback(*args)`` to ``loop``, which runs it on its own
    thread. Safe from any thread. Returns whether the call was queued.

    The call is always queued, even when the caller is already on the
    loop: it never runs inside the caller, so a caller holding a lock or
    iterating a list cannot be re-entered, and calls run in the order
    they were made. A loop that has not started yet runs the call once it
    starts. From another thread the loop has to be woken, which costs a
    system call; on the loop it is awake.

    If the loop is closed (shutdown), the call is dropped, logged at debug
    and False is returned: a foreign thread such as paho's must not die on
    the error.
    """
    try:
        if on_loop_thread(loop):
            loop.call_soon(callback, *args)
        else:
            loop.call_soon_threadsafe(callback, *args)
    except RuntimeError:  # the loop closed during shutdown
        _LOGGER.debug("Event loop closed; dropped %r", callback)
        return False
    return True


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
    the call is logged at debug. That includes a loop that closes after
    the check here, which refuses the hand-off.
    """
    if loop.is_closed():
        _LOGGER.debug("Event loop closed; did not start %r", coroutine)
        coroutine.close()
        return
    handed_to_the_loop = call_on_loop(loop, _start_task, loop, coroutine)
    if not handed_to_the_loop:
        coroutine.close()


def log_failure_of(task: asyncio.Task[object]) -> None:
    """Log what ``task`` raises, at error with its coroutine's name, as soon
    as it ends. For a task its owner keeps to cancel it but never awaits;
    start_on_loop does the same for one that nobody keeps. Loop only."""
    task.add_done_callback(_log_failure)


def _log_failure(task: asyncio.Task[object]) -> None:
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        _LOGGER.error("%r failed", task.get_coro(), exc_info=error)


def _start_task(
    loop: asyncio.AbstractEventLoop,
    coroutine: Coroutine[object, object, object],
) -> None:
    """Loop only.

    The task is let go of in two ways, as neither covers every task:
    - it lets go of itself as its body ends (_run_then_let_go): a task
      that stops its own loop, as LedFxCore.async_stop does, never gets
      the loop iteration in which done callbacks run;
    - a done callback lets go of it: a task cancelled before its first
      step never enters its body.
    """
    task = loop.create_task(_run_then_let_go(coroutine))
    _tasks_in_flight.add(task)
    task.add_done_callback(functools.partial(_let_go, coroutine))


def _let_go(
    coroutine: Coroutine[object, object, object], task: asyncio.Task[None]
) -> None:
    """The done callback of each task start_on_loop starts. Closes the
    coroutine too, in case the task was cancelled before it started it;
    closing a finished coroutine does nothing."""
    _tasks_in_flight.discard(task)
    coroutine.close()


async def _run_then_let_go(coroutine: Coroutine[object, object, object]) -> None:
    """The body of each task start_on_loop starts: runs ``coroutine``, logs
    what it raises (not a cancellation), and lets go of the task as it ends.
    A KeyboardInterrupt or SystemExit it raises ends the loop's run, as it
    does from any callback.
    """
    this_task = asyncio.current_task()
    try:
        await coroutine
    except Exception:
        _LOGGER.exception("%r failed", coroutine)
    except (KeyboardInterrupt, SystemExit) as interrupt:
        # Raised out of the task, it would end the loop's run, but leave
        # an exception on the task that nothing retrieves: asyncio logs
        # "Task exception was never retrieved" for it. Raised from a
        # callback it ends the run alone.
        asyncio.get_running_loop().call_soon(_raise_interrupt, interrupt)
    finally:
        _tasks_in_flight.discard(this_task)


def _raise_interrupt(interrupt: KeyboardInterrupt | SystemExit) -> None:
    """Loop only. Ends the run of the loop with the interrupt, as one
    raised by any callback does."""
    raise interrupt


async def wait_despite_cancel(work: asyncio.Future[_Result]) -> None:
    """Wait until ``work`` has finished, even if the waiter is cancelled
    meanwhile: it then ends cancelled, but only once ``work`` is done.
    Loop only.

    For work the waiter must not leave running: a call in the executor,
    which a cancel cannot cut short, or a task that awaits one. At shutdown
    the core cancels every task still running, and what a task does after
    its cancel (closing a sender) must not run under such a call.

    ``work`` is not cancelled, and what it raises is not raised here: read
    its result() or exception().
    """
    cancelled = False
    while not work.done():
        try:
            # asyncio.wait never cancels the work, nor raises its error.
            await asyncio.wait({work})
        except asyncio.CancelledError:
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError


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

    ``work`` is the blocking part, already off the loop: a
    ``loop.run_in_executor(executor, blocking_call)`` future, or a coroutine
    such as ``look_up`` in ledfx/devices/addresses.py. It is awaited without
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
