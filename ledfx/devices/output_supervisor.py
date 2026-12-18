"""One output per device, opened and closed by a supervisor on the loop.

A device says whether it wants output (Device.activate/deactivate) and
when the output it has is out of date (a config or address change). It
never opens or closes the output itself. The supervisor compares what
is wanted with what is open, and runs one step at a time on the event
loop until they match:

- an open output that is no longer wanted, or was opened for an older
  config, is unpublished and closed;
- a wanted output that is missing is opened, and published only if the
  attempt is still current: nothing made it stale (an unwant, a config
  change, shutdown) while it opened. A stale attempt's output is closed,
  never published, and its failure is not counted; if output is still
  wanted, a new attempt starts at once.

The supervisor holds the device's output state: whether output is
wanted, the published output, and whether the device is online. The
device reads them through its supervisor, and keeps no copy. They sit
behind the supervisor's own lock, which it never holds while it calls
the device: reading them never waits for a frame being sent.

Online means the device answers. Publishing an output sets it; a failed
open, a lost output, or report_reachable(False) (a peer that stopped
taking frames) clears it. An address lookup made outside an open (a
refresh) counts only while no output is published (report_lookup):
while one is, the frames it sends are the better evidence.

Opening can fail:

- OutputNotReady: the device cannot be reached yet (a timeout, a refused
  connection, an address that did not resolve). It is offline, it still
  wants output, and the supervisor tries again after 1, 2, 4 ... up to
  60 seconds.
- OutputUnsupported: the config can never work (a missing port, refused
  credentials, a missing driver). The device is offline and is not tried
  again until its config changes.
- Anything else is a bug: logged with its traceback, and retried like
  OutputNotReady.

An output that stops working once open (report_lost) is closed and
reopened with the same backoff. The count of failures in a row is
cleared only once an output has stayed published for HEALTHY_AFTER_S
seconds, or by a change the user made (a config change, deactivate,
retry_now), so an output that opens and is lost again at once backs off
like one that never opens. The first failure in a row is logged as a
warning, and the ones after it at debug, so a device that stays
unreachable does not flood the log. An output lost within
RUN_CONTINUES_S of the count being cleared for a healthy output still
belongs to the same run, and is not warned about: a connection that
drops a little after HEALTHY_AFTER_S every time warns once, not once a
cycle. Only the loss is quiet: if the reopen after it fails, that is
warned about.

Frames are sent through sending(), which counts the sends in flight: an
output taken out of service closes only once the sends already using it
have finished. The last of them wakes the closing step; nothing polls.

The threading model is in docs/developer/threading_model.md. The public
methods are safe from any thread unless marked "Loop only"; the steps
run only on the loop.
"""

import asyncio
import logging
import threading
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Generic, Protocol

import numpy as np
from numpy.typing import NDArray
from typing_extensions import TypeVar

from ledfx.loop_thread import Generation, GenerationTicket, call_on_loop

_LOGGER = logging.getLogger(__name__)

# Seconds to wait before each new attempt to open a wanted output that
# failed: the last one repeats.
RETRY_DELAYS: tuple[float, ...] = (1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 60.0)
# Seconds an output stays published before its failures in a row are
# forgotten.
HEALTHY_AFTER_S = 5.0
# Seconds after the failures were forgotten for a healthy output during
# which a new failure continues their run: it is not warned about again.
RUN_CONTINUES_S = 60.0


class OutputNotReady(Exception):
    """The output cannot open yet: a timeout, a refused connection, an
    address that did not resolve. The supervisor tries again later."""


class OutputUnsupported(Exception):
    """The output can never open with this config: a missing port, a
    mode the device does not support, refused credentials, a missing
    driver. The supervisor waits for a config change."""


class OutputLost(Exception):
    """Raised by Output.send: an output that had opened stopped working
    for good (a closed connection, an unplugged port). The device reports
    it with report_lost; it is never an opening failure."""


class Output(Protocol):
    """What a device sends its frames through: a sender, a session, a
    port. It holds the device's encoding."""

    def send(self, frame: NDArray[np.generic], /) -> None:
        """Send one frame. Called from render threads, under the device's
        send lock. Raise OutputLost when the output stopped working."""
        ...

    def close(self) -> None:
        """Release what the output holds."""
        ...


# What a device sends its frames through. A bare Device means
# Device[Output].
OutputT = TypeVar("OutputT", bound=Output, default=Output)


@dataclass(frozen=True)
class OutputHooks(Generic[OutputT]):
    """What a supervisor asks of its device: the device's own methods.
    Each is called on the loop, without the supervisor's lock."""

    # The device's name, for the log.
    device_name: Callable[[], str]
    # Open an output for the attempt given: resolve, connect, handshake,
    # with blocking calls in the executor. Raise OutputNotReady or
    # OutputUnsupported.
    open_output: Callable[["OpenAttempt"], Awaitable[OutputT]]
    # Close an output open_output returned, published or not.
    close_output: Callable[[OutputT], Awaitable[None]]
    # Announce the device's new online state (DevicesUpdatedEvent).
    online_changed: Callable[[], None]
    # The open in flight is no longer wanted: end it early if it can be
    # (a connect that would block for seconds), or let it finish, as its
    # result is dropped either way. Called once per open.
    interrupt_open: Callable[[], None]


@dataclass
class OpenedOutput(Generic[OutputT]):
    """An output and the config generation it was opened for."""

    output: OutputT
    ticket: GenerationTicket


class OpenAttempt:
    """One open in flight, for one config generation. It goes stale when
    output stops being wanted, the config changes or the supervisor shuts
    down before it finishes: then what it opens is closed unpublished, and
    its failure is not counted.

    The device is handed the attempt, and checks is_current() before
    work that is slow or that stores what it found (a zone start, a
    probed LED count). That is the one check of whether an open is still
    current. Work outside any open, such as a probe when a device is
    added, makes its own attempt from config_ticket()."""

    def __init__(self, ticket: GenerationTicket) -> None:
        self.ticket = ticket
        # Set under the supervisor's lock.
        self.stale = False

    def is_current(self) -> bool:
        """Whether what the attempt opens or finds may still be used."""
        return not self.stale and self.ticket.is_current()


class OutputSupervisor(Generic[OutputT]):
    """Keeps a device's output open while it is wanted. See the module
    docstring for the rules."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        hooks: OutputHooks[OutputT],
        retry_delays: Sequence[float] = RETRY_DELAYS,
        healthy_after: float = HEALTHY_AFTER_S,
        run_continues: float = RUN_CONTINUES_S,
        call_later: Callable[[float, Callable[[], None]], asyncio.TimerHandle]
        | None = None,
    ) -> None:
        self._loop = loop
        self._hooks = hooks
        # Schedules each retry: loop.call_later, unless a test records the
        # delays asked for.
        if call_later is None:
            call_later = loop.call_later
        self._call_later = call_later
        self._retry_delays = tuple(retry_delays)
        self._healthy_after = healthy_after
        self._run_continues_s = run_continues
        # Guards the state below. A leaf: nothing else is locked while it
        # is held, and the device is never called under it.
        self._lock = threading.Lock()
        # Desired state.
        self._wanted = False
        # Advanced by config_changed: an output opened for an earlier
        # config is stale.
        self._config_generation = Generation()
        self._shutting_down = False
        # Actual state.
        self._opened: OpenedOutput[OutputT] | None = None
        # Whether the device answers (see the module docstring).
        self._online = True
        # Whether the device is offline because an address lookup failed:
        # a lookup that succeeds then shows it online again.
        self._offline_by_lookup = False
        # Frames being sent (sending()), and the event the closing step
        # waits on until they have finished, while it waits.
        self._sends_in_flight = 0
        self._sends_finished: asyncio.Event | None = None
        # Outputs taken out of service that still need closing.
        self._to_close: list[OutputT] = []
        # The open in flight, if one is.
        self._opening: OpenAttempt | None = None
        # Loop-only state.
        self._dirty = False
        # The task working through the steps, while there are any.
        self._runner: asyncio.Task[None] | None = None
        # Failures in a row: opens that failed, and outputs lost.
        self._failures = 0
        # Loop time at which failures were last forgotten because an output
        # stayed healthy, or None (see RUN_CONTINUES_S).
        self._failures_forgotten_at: float | None = None
        # Whether the last output lost was not warned about, being within
        # RUN_CONTINUES_S: a reopen that then fails is warned about.
        self._loss_was_quiet = False
        self._retry: asyncio.TimerHandle | None = None
        # A loss reported, whose backoff is not scheduled yet: nothing
        # reopens until it is (_lost_on_loop).
        self._loss_pending = False
        # The config generation that raised OutputUnsupported.
        self._unsupported_ticket: GenerationTicket | None = None

    @property
    def wanted(self) -> bool:
        with self._lock:
            return self._wanted

    @property
    def output(self) -> OutputT | None:
        """The published output, if it was opened for the current config.
        An output opened for an older config gets no frames while its
        replacement opens: they were rendered for the new config."""
        with self._lock:
            return self._published_output()

    @property
    def online(self) -> bool:
        with self._lock:
            return self._online

    @contextmanager
    def sending(self) -> Iterator[OutputT | None]:
        """The published output to send one frame through, or None. Until
        the block ends, the output is not closed: send through it inside
        the block. Safe from any thread."""
        with self._lock:
            output = self._published_output()
            if output is not None:
                self._sends_in_flight += 1
        if output is None:
            yield None
            return
        try:
            yield output
        finally:
            self._send_finished()

    def want(self) -> None:
        """Open the output, now or once it can. Does nothing once the
        supervisor is shutting down."""
        with self._lock:
            if self._shutting_down:
                return
            self._wanted = True
        self._nudge()

    def unwant(self) -> None:
        """Close the output, and stop retrying."""
        with self._lock:
            self._wanted = False
            self._mark_attempt_stale()
        call_on_loop(self._loop, self._forget_failures)
        self._nudge()

    def config_changed(self) -> None:
        """The open output is out of date: open a new one for the current
        config."""
        with self._lock:
            self._config_generation.next()
            self._mark_attempt_stale()
        call_on_loop(self._loop, self._forget_failures)
        self._nudge()

    def config_ticket(self) -> GenerationTicket:
        """The current config generation: work started for this config,
        such as an address lookup, is stale once it is no longer current."""
        with self._lock:
            return self._config_generation.current()

    def retry_now(self) -> None:
        """Try a wanted output that is failing again now, without waiting
        out the backoff. For a retry the user asked for (a refresh); never
        call it from inside an open, which would retry without backoff."""
        call_on_loop(self._loop, self._forget_failures)
        self._nudge()

    def report_lost(self, output: OutputT, reason: str) -> None:
        """A send on output failed for good: take it out of service, and
        reopen with backoff. A report about an output that is no longer
        the published one is ignored."""
        with self._lock:
            opened = self._opened
            if opened is None or opened.output is not output:
                return
            self._opened = None
            self._to_close.append(output)
            self._online = False
            # Set before the runner can see the output gone, so it cannot
            # reopen ahead of the backoff.
            self._loss_pending = True
        call_on_loop(self._loop, self._lost_on_loop, reason)

    def report_reachable(self, reachable: bool) -> None:
        """Whether the open output's peer answers: a connectionless output
        whose sends fail, or succeed again. The output stays open either
        way; the device shows online or offline."""
        with self._lock:
            self._offline_by_lookup = False
            if reachable == self._online:
                return
            self._online = reachable
        call_on_loop(self._loop, self._hooks.online_changed)

    def report_lookup(self, found: bool) -> None:
        """Whether an address lookup made outside an open (a refresh)
        found the device. While an output is published, its sends say
        whether the device answers, and the lookup changes nothing.
        Otherwise a failed lookup shows the device offline, and a lookup
        that succeeds shows online a device that wants no output, or that
        a failed lookup showed offline."""
        with self._lock:
            if self._opened is not None:
                return
            # Offline because its open failed: only a later open changes
            # that, whatever lookups say meanwhile.
            open_failure_stands = (
                self._wanted and not self._online and not self._offline_by_lookup
            )
            if open_failure_stands:
                return
            if found:
                if self._wanted and not self._offline_by_lookup:
                    # Online, and wanted: its open will say.
                    return
                self._offline_by_lookup = False
            else:
                self._offline_by_lookup = True
            if found == self._online:
                return
            self._online = found
        call_on_loop(self._loop, self._hooks.online_changed)

    async def shutdown(self, timeout: float) -> None:
        """Close the output and wait for the supervisor to finish, at most
        timeout seconds. Loop only."""
        with self._lock:
            self._wanted = False
            self._shutting_down = True
            self._mark_attempt_stale()
        self._forget_failures()
        self._nudge_on_loop()
        if not await self.wait_until_idle(timeout):
            _LOGGER.warning(
                "Device %s: output did not close within %s s",
                self._hooks.device_name(),
                timeout,
            )

    async def wait_until_idle(self, timeout: float) -> bool:
        """Wait, at most timeout seconds in all, until the supervisor has
        nothing left to do now (a retry may still be scheduled). Returns
        whether it got there. Loop only."""
        try:
            async with asyncio.timeout(timeout):
                # A nudge from another thread may still be queued: let it
                # start.
                await asyncio.sleep(0)
                while self._runner is not None:
                    # Waits for the runner without cancelling it.
                    await asyncio.wait({self._runner})
                    # Let a nudge queued meanwhile start its runner.
                    await asyncio.sleep(0)
        except TimeoutError:
            return False
        return True

    def _published_output(self) -> OutputT | None:
        """The output frames go to (see output). The caller holds the
        lock."""
        if not self._wanted or self._shutting_down:
            # The close is queued on the loop: no new send may start.
            return None
        opened = self._opened
        if opened is None or not opened.ticket.is_current():
            return None
        return opened.output

    def _send_finished(self) -> None:
        """One send through the published output has finished: wake the
        closing step if it waits for the last of them. Any thread."""
        with self._lock:
            self._sends_in_flight -= 1
            finished = None
            if self._sends_in_flight == 0:
                finished = self._sends_finished
                self._sends_finished = None
        if finished is not None:
            call_on_loop(self._loop, finished.set)

    def _mark_attempt_stale(self) -> None:
        """The open in flight, if any, is no longer what is wanted: mark
        it stale, and the first time, ask the device to interrupt it (on
        the loop, after the caller lets go of the lock). The caller holds
        the lock."""
        attempt = self._opening
        if attempt is not None and not attempt.stale:
            attempt.stale = True
            call_on_loop(self._loop, self._hooks.interrupt_open)

    def _nudge(self) -> None:
        """Compare wanted with open, and act on any difference."""
        call_on_loop(self._loop, self._nudge_on_loop)

    def _nudge_on_loop(self) -> None:
        self._dirty = True
        if self._runner is None:
            self._runner = self._loop.create_task(self._run())
            self._runner.add_done_callback(self._runner_finished)

    def _runner_finished(self, runner: asyncio.Task[None]) -> None:
        """Let the next nudge start a new runner, and log a bug in a hook
        (open_output, online_changed): the runner stops, and the next
        nudge recovers."""
        if self._runner is runner:
            # Set by _run's finally already, unless the task never ran.
            self._runner = None
        if runner.cancelled():
            return
        error = runner.exception()
        if error is not None:
            _LOGGER.error(
                "Device %s: output supervisor failed",
                self._hooks.device_name(),
                exc_info=error,
            )

    def _forget_failures(self) -> None:
        """A change the user made: start afresh, warning about the next
        failure. Loop only."""
        self._failures = 0
        self._failures_forgotten_at = None
        self._loss_was_quiet = False
        self._unsupported_ticket = None
        if self._retry is not None:
            self._retry.cancel()
            self._retry = None

    def _lost_on_loop(self, reason: str) -> None:
        with self._lock:
            self._loss_pending = False
        what = f"output lost: {reason}"
        if self._failures == 0 and self._run_continues():
            # The connection dropped again soon after counting healthy: the
            # same run of failures, so not warned about.
            self._loss_was_quiet = True
            _LOGGER.debug("Device %s: %s", self._hooks.device_name(), what)
        else:
            self._log_failure(what, error=None)
        self._schedule_retry()
        self._hooks.online_changed()
        self._nudge_on_loop()

    async def _run(self) -> None:
        try:
            while self._dirty:
                self._dirty = False
                await self._step()
        finally:
            self._runner = None

    async def _step(self) -> None:
        """One change towards what is wanted. Sets _dirty when another
        step is needed."""
        attempt = None
        with self._lock:
            to_close = self._to_close
            self._to_close = []
            opened = self._opened
            wanted = self._wanted and not self._shutting_down
            if opened is not None and (not wanted or not opened.ticket.is_current()):
                self._opened = None
                to_close.append(opened.output)
            ticket = self._config_generation.current()
            should_open = (
                not to_close
                and wanted
                and self._opened is None
                and self._retry is None
                and not self._loss_pending
                and ticket is not self._unsupported_ticket
            )
            if should_open:
                # Started under the lock, so a change from here on makes
                # it stale.
                attempt = OpenAttempt(ticket)
                self._opening = attempt
        if to_close:
            await self._wait_for_sends()
            for output in to_close:
                await self._close(output)
            self._dirty = True
            return
        if attempt is not None:
            await self._open(attempt)

    async def _wait_for_sends(self) -> None:
        """Wait for the frames already being sent when an output was
        unpublished: it must not close under them. Frames sent from now on
        find it unpublished. The last send to finish wakes this. Loop
        only."""
        with self._lock:
            if self._sends_in_flight == 0:
                return
            finished = asyncio.Event()
            self._sends_finished = finished
        await finished.wait()

    async def _open(self, attempt: OpenAttempt) -> None:
        """Open an output for attempt, and publish it if the attempt is
        still current."""
        try:
            output = await self._hooks.open_output(attempt)
        except Exception as error:  # noqa: BLE001 - every failure is retried
            with self._lock:
                self._opening = None
                current = attempt.is_current()
                if current:
                    self._online = False
                    self._offline_by_lookup = False
            if current:
                self._open_failed(attempt.ticket, error)
            else:
                _LOGGER.debug(
                    "Device %s: a stale open failed: %s",
                    self._hooks.device_name(),
                    error,
                )
        else:
            with self._lock:
                self._opening = None
                current = attempt.is_current()
                if current:
                    self._opened = OpenedOutput(output, attempt.ticket)
                    self._online = True
                    self._offline_by_lookup = False
                else:
                    # Closed in the next step, never published.
                    self._to_close.append(output)
            if current:
                self._loss_was_quiet = False
                self._loop.call_later(
                    self._healthy_after, self._forget_failures_if_still_open, output
                )
        if current:
            self._hooks.online_changed()
        # Whatever happened, look again: a stale result is waiting to close,
        # or what is wanted changed while the output opened.
        self._dirty = True

    def _forget_failures_if_still_open(self, output: OutputT) -> None:
        """output has stayed published for healthy_after seconds: the
        failures before it no longer count towards the backoff."""
        with self._lock:
            opened = self._opened
            still_open = opened is not None and opened.output is output
        if still_open and self._failures > 0:
            self._failures = 0
            self._failures_forgotten_at = self._loop.time()

    def _open_failed(self, ticket: GenerationTicket, error: Exception) -> None:
        """Retry unless the config can never work. Loop only."""
        if isinstance(error, OutputUnsupported):
            _LOGGER.warning(
                "Device %s: output unsupported until its config changes: %s",
                self._hooks.device_name(),
                error,
            )
            self._unsupported_ticket = ticket
            return
        expected = isinstance(error, OutputNotReady)
        self._log_failure(
            f"opening its output failed: {error}", error=None if expected else error
        )
        self._schedule_retry()

    def _log_failure(self, what: str, error: Exception | None) -> None:
        """Warn about the first failure in a row only: the ones after it
        log at debug, except the first failed reopen after a loss that was
        not warned about. error, if given, is a bug: logged with its
        traceback. Loop only."""
        warn = self._failures == 0 or self._loss_was_quiet
        self._loss_was_quiet = False
        _LOGGER.log(
            logging.WARNING if warn else logging.DEBUG,
            "Device %s: %s",
            self._hooks.device_name(),
            what,
            exc_info=error,
        )

    def _run_continues(self) -> bool:
        """Whether a failure now continues the run whose count was cleared
        for a healthy output (RUN_CONTINUES_S). Loop only."""
        forgotten_at = self._failures_forgotten_at
        if forgotten_at is None:
            return False
        return self._loop.time() - forgotten_at < self._run_continues_s

    def _schedule_retry(self) -> None:
        if self._retry is not None:
            return
        last = len(self._retry_delays) - 1
        delay = self._retry_delays[min(self._failures, last)]
        self._failures += 1
        self._retry = self._call_later(delay, self._retry_due)

    def _retry_due(self) -> None:
        self._retry = None
        self._nudge_on_loop()

    async def _close(self, output: OutputT) -> None:
        try:
            await self._hooks.close_output(output)
        except Exception:
            _LOGGER.exception(
                "Device %s: closing its output failed", self._hooks.device_name()
            )
