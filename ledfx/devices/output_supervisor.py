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
open, a lost output, or report_unreachable (a peer that stopped taking
frames) clears it. Two checks report about a published output, its
own sends (report_unreachable) and the background prepare: the device
shows online only while neither finds it unreachable (PeerCheck). An
output opened after one was lost is published offline, and shown
online once a frame goes through it: a device still out of reach would
otherwise go online and offline again at every reopen. An output that
connected without asking the device while the device was offline (one
that prepares after publishing, or a reopen after a loss of a device
with a probe) stays offline until the background prepare or probe finds
that it answers: a frame can go through to a device that is off. An address lookup made outside an open (a
refresh) counts only while no output is published (report_lookup):
while one is, the frames it sends are the better evidence.

While the device is offline, trouble says why, in a sentence for people,
and since when. The sentence is the error's own (OutputError.told) or a
general one, and never quotes an error: a library's can hold a token.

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

A device can open its output before preparing it, from what its config
holds (OpenAttempt.prepare_after_publishing): once the output is
published, the supervisor prepares it in the background, with the same
backoff, warning about the first failure in a row only. A device with a
probe period (OutputHooks.probe_period) is probed again in the
background every period while its output is published, and at once
after a loss: a failed probe shows it offline until one answers, and a
probe that finds a change (a new LED count) reopens the output.

Trouble behind a published output, a failed send or background
prepare, is warned about at most once every RUN_CONTINUES_S, whichever
reports it first: a device that is switched off fails both, and the
log gets one warning, not one from each. That changes
neither the output nor online: the output's own sends say whether the
device answers. The background prepare stops when the output is
unpublished (unwanted, lost, out of date, or shut down).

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
from collections.abc import Awaitable, Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from typing import Generic, Protocol

import numpy as np
from numpy.typing import NDArray
from typing_extensions import TypeVar

from ledfx.log_records import Said
from ledfx.loop_thread import Generation, GenerationTicket, call_on_loop
from ledfx.messages import Message, Sentence, Told
from ledfx.trouble import (
    CONNECTION_LOST,
    NO_ANSWER,
    NOT_CONNECTED,
    Trouble,
    trouble_after_failure,
)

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


class OutputError(Exception):
    """Why an output does not work. The message is for the log, and can
    quote a library's error. told is one sentence for people: written
    here, never holding an error's text, which can have a token in it. An
    error without one is told in general terms (OutputSupervisor.trouble).
    """

    def __init__(self, message: str = "", *, told: Told | None = None) -> None:
        super().__init__(message)
        self.told = told


class OutputNotReady(OutputError):
    """The output cannot open yet: a timeout, a refused connection, an
    address that did not resolve. The supervisor tries again later."""


class OutputUnsupported(OutputError):
    """The output can never open with this config: a missing port, a
    mode the device does not support, refused credentials, a missing
    driver. The supervisor waits for a config change."""


class OutputLost(OutputError):
    """Raised by Output.send: an output that had opened stopped working
    for good (a closed connection, an unplugged port). The device reports
    it with report_lost; it is never an opening failure."""


class FrameDropped(Exception):
    """Raised by Output.send for a frame it did not send: one rendered for
    an earlier config, with another pixel count. Also for one that may never
    arrive, as with a server that had stopped reading (OpcTcpOutput). Not a
    failure: the frame does not count as one that went through."""


class PeerCheck(Enum):
    """What says whether a published output's device answers. Each
    reports for itself, and the device shows online only while none of
    them has found it unreachable."""

    # The output's own sends (report_unreachable, report_reachable): a
    # connectionless output whose sends fail.
    SENDS = "sends"
    # The background prepare and probe of the device behind its output
    # (OutputHooks.prepare_published, probe_published).
    PROBE = "probe"


class Output(Protocol):
    """What a device sends its frames through: a sender, a session, a
    port. It holds the device's encoding."""

    def send(self, frame: NDArray[np.generic], /) -> None:
        """Send one frame. Called from render threads, under the device's
        send lock. Raise OutputLost when the output stopped working, and
        FrameDropped for a frame it does not send."""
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
    # Where the device is, for people to read, as the API shows it, or
    # None. Used in the reason it is offline (trouble).
    address: Callable[[], str | None]
    # Open an output for the attempt given: resolve, connect, handshake,
    # with blocking calls in the executor. Raise OutputNotReady or
    # OutputUnsupported.
    open_output: Callable[["OpenAttempt"], Awaitable[OutputT]]
    # Close an output open_output returned, published or not.
    close_output: Callable[[OutputT], Awaitable[None]]
    # Announce the device's new online state, or the new reason it is
    # offline (DevicesUpdatedEvent).
    online_changed: Callable[[], None]
    # The open in flight is no longer wanted: end it early if it can be
    # (a connect that would block for seconds), or let it finish, as its
    # result is dropped either way. Called once per open.
    interrupt_open: Callable[[], None]
    # Prepare the device behind an output already published, for the
    # attempt that opened it without preparing first
    # (OpenAttempt.prepare_after_publishing). Raise OutputNotReady to be
    # tried again after a backoff.
    prepare_published: Callable[["OpenAttempt"], Awaitable[None]]
    # Seconds between probes of the device behind its published output,
    # or None to prepare it only until that first succeeds.
    probe_period: Callable[[], float | None]
    # Probe the device behind its published output again, whether or not
    # it is prepared: the periodic probe. Raise OutputNotReady if it does
    # not answer.
    probe_published: Callable[["OpenAttempt"], Awaitable[None]]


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
        # Whether the device connected without preparing first: the
        # supervisor prepares it once the output is published.
        self.prepares_after_publishing = False

    def is_current(self) -> bool:
        """Whether what the attempt opens or finds may still be used."""
        return not self.stale and self.ticket.is_current()

    def prepare_after_publishing(self) -> None:
        """Called by the device while it opens: it connects from what its
        config already holds, without preparing first. Once the output is
        published, the supervisor prepares the device in the background
        (OutputHooks.prepare_published), retrying with backoff while the
        output stays published."""
        self.prepares_after_publishing = True


class _Wakeup:
    """The future a wait (OutputSupervisor._wait) awaits, and the timer
    callback that completes it."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.woken: asyncio.Future[None] = loop.create_future()

    def wake(self) -> None:
        if not self.woken.done():
            self.woken.set_result(None)


class OutputSupervisor(Generic[OutputT]):
    """Keeps a device's output open while it is wanted. See the module
    docstring for the rules."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        hooks: OutputHooks[OutputT],
        retry_delays: Sequence[float] | None = None,
        healthy_after: float = HEALTHY_AFTER_S,
        run_continues: float = RUN_CONTINUES_S,
        call_later: Callable[[float, Callable[[], None]], asyncio.TimerHandle]
        | None = None,
    ) -> None:
        self._loop = loop
        self._hooks = hooks
        # Schedules each retry, and times each wait between background
        # prepares (_wait): loop.call_later, unless a test records or holds
        # the delays asked for.
        if call_later is None:
            call_later = loop.call_later
        self._call_later = call_later
        # RETRY_DELAYS, read here rather than bound as a default, so a test
        # can set it for the devices it builds.
        if retry_delays is None:
            retry_delays = RETRY_DELAYS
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
        # Why the device does not answer, and since when, or None while it
        # is online (see the module docstring).
        self._trouble: Trouble | None = None
        # The config generation _trouble is about: a failure with a newer
        # config is a new trouble.
        self._trouble_ticket: GenerationTicket | None = None
        # The checks that found the published output's device unreachable,
        # and have not found it reachable since, each with the reason to
        # give. The latest is last.
        self._unreachable_by: dict[PeerCheck, Told] = {}
        # Whether the device is offline because an address lookup failed:
        # a lookup that succeeds then shows it online again.
        self._offline_by_lookup = False
        # Why an output was lost, if no frame has gone through an output
        # since: the next output is published offline, and the first send
        # through it that completes shows the device online.
        self._lost_because: Told | None = None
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
        # The published output that counts as healthy once it has stayed
        # published for healthy_after, and the timer that checks it.
        self._healthy_candidate: OutputT | None = None
        self._healthy_timer: asyncio.TimerHandle | None = None
        # A loss reported, whose backoff is not scheduled yet: nothing
        # reopens until it is (_lost_on_loop).
        self._loss_pending = False
        # The background prepare of the published output, while it runs
        # (_keep_preparing).
        self._background_prepare: asyncio.Task[None] | None = None
        # Loop time of the last warning about a published output's trouble
        # (_warn_about_trouble), or None. Guarded by the lock.
        self._trouble_warned_at: float | None = None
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
            return self._trouble is None

    @property
    def trouble(self) -> Trouble | None:
        """Why the device is offline, for people, and since when; None
        exactly while it is online. A failure in a row keeps the time, and
        gives the latest reason; one with a new config starts a new time.
        Kept while output is not wanted, so it can be old."""
        with self._lock:
            return self._trouble

    @contextmanager
    def sending(self) -> Generator[OutputT | None, None, None]:
        """The published output to send one frame through, or None. Until
        the block ends, the output is not closed: send through it inside
        the block. An output that drops the frame raises FrameDropped,
        which ends the block there and goes no further: the frame does
        not count as one that went through. Safe from any thread."""
        opened = self.start_send()
        if opened is None:
            yield None
            return
        completed = False
        try:
            yield opened.output
            completed = True
        except FrameDropped:
            # Nothing was sent, and nothing failed.
            pass
        finally:
            self.finish_send(opened.output, completed)

    def start_send(self) -> OpenedOutput[OutputT] | None:
        """The published output, and the config it was opened for, kept
        open for one frame that another thread sends later; or None. Each
        one returned is ended with finish_send, sent or not: until then the
        output is not closed, also once output is no longer wanted. Safe
        from any thread."""
        with self._lock:
            opened = self._published()
            if opened is not None:
                self._sends_in_flight += 1
        return opened

    def finish_send(self, output: OutputT, completed: bool) -> None:
        """The frame start_send kept output open for has been sent
        (completed), or dropped. Safe from any thread."""
        self._send_finished(output, completed)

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

    def report_lost(
        self, output: OutputT, reason: str | Exception, *, told: Told | None = None
    ) -> None:
        """A send on output failed for good: take it out of service, and
        reopen with backoff. reason is for the log, told for people (see
        OutputError). A report about an output that is no longer the
        published one is ignored, as is one about an output that is about
        to close anyway: unwanted, or opened for an earlier config."""
        lost_because = told or self._with_address(
            CONNECTION_LOST,
            without=Message(
                "device_connection_lost", "The connection to the device was lost."
            ),
        )
        with self._lock:
            if self._published_output() is not output:
                return
            self._opened = None
            self._to_close.append(output)
            before = self._trouble
            if told is None:
                # The peer of a connectionless output did not answer, and
                # there was no connection to lose.
                lost_because = self._unreachable_by.get(PeerCheck.SENDS, lost_because)
            self._lost_because = lost_because
            self._failed_because(lost_because)
            # Set before the runner can see the output gone, so it cannot
            # reopen ahead of the backoff.
            self._loss_pending = True
            trouble_changed = self._trouble != before
        call_on_loop(self._loop, self._lost_on_loop, reason, trouble_changed)

    def report_unreachable(self, reason: str | Exception) -> None:
        """A send on the open output failed, and the output stays open (a
        connectionless output whose peer stopped taking frames): show the
        device offline. Warned about once with the output's other trouble
        (_warn_about_trouble). Safe from any thread."""
        self._warn_about_trouble(Said("cannot send: %s", reason), error=None)
        self._set_reachable(PeerCheck.SENDS, unreachable_because=self._no_answer())

    def report_reachable(self) -> None:
        """The open output's peer takes frames again: show the device
        online, unless the background probe finds it unreachable. Safe
        from any thread."""
        self._set_reachable(PeerCheck.SENDS, unreachable_because=None)

    def _set_reachable(
        self, check: PeerCheck, *, unreachable_because: Told | None
    ) -> None:
        """Record what check found: the reason to give people, or None if
        the device answers it. Show the device online only while no check
        finds it unreachable. Safe from any thread."""
        with self._lock:
            # Removed first, so that a new reason goes last.
            self._unreachable_by.pop(check, None)
            if unreachable_because is not None:
                self._unreachable_by[check] = unreachable_because
            self._offline_by_lookup = False
            if check is PeerCheck.SENDS:
                # The output reports for itself from here on.
                self._lost_because = None
            before = self._trouble
            self._show_published_state()
            if self._trouble == before:
                return
        call_on_loop(self._loop, self._hooks.online_changed)

    def _show_published_state(self) -> None:
        """Show the published output's device online if it answers: a frame
        went through its output if that was opened after a loss, and no
        check finds it unreachable. Otherwise offline, with the latest
        reason. The caller holds the lock."""
        if self._unreachable_by:
            self._failed_because(list(self._unreachable_by.values())[-1])
        elif self._lost_because is not None:
            self._failed_because(self._lost_because)
        else:
            self._trouble = None

    def _failed_because(self, reason: Told) -> None:
        """Show the device offline for reason, a sentence for people. The
        caller holds the lock."""
        ticket = self._config_generation.current()
        same_config = self._trouble_ticket is ticket
        previous = self._trouble if same_config else None
        self._trouble = trouble_after_failure(previous, reason)
        self._trouble_ticket = ticket

    def _with_address(self, sentence: Sentence, *, without: Message) -> Message:
        """The sentence with the device's address in it, or the other one for a
        device without an address. Never call it with the lock held: it asks
        the device."""
        address = self._hooks.address()
        return sentence(address=address) if address else without

    def _no_answer(self) -> Told:
        """The general reason a device is offline. Never call it with the
        lock held."""
        return self._with_address(
            NO_ANSWER,
            without=Message("device_not_answering", "No answer from the device."),
        )

    def _told(self, error: Exception) -> Told:
        """What to tell people about an open or a prepare that failed with
        error: never its text (see OutputError). Never call it with the
        lock held."""
        if isinstance(error, OutputError) and error.told is not None:
            return error.told
        if isinstance(error, OutputUnsupported):
            return Message(
                "device_settings_not_supported",
                "The device can't work with these settings.",
            )
        if isinstance(error, OutputNotReady):
            return self._no_answer()
        # A bug: nothing says that the device did not answer.
        return self._with_address(
            NOT_CONNECTED,
            without=Message(
                "device_not_connected", "LedFx could not connect to the device."
            ),
        )

    def report_lookup(self, found: bool, *, told: Told | None = None) -> None:
        """Whether an address lookup made outside an open (a refresh)
        found the device. While an output is published, its sends say
        whether the device answers, and the lookup changes nothing.
        Otherwise a failed lookup shows the device offline, and a lookup
        that succeeds shows online a device that wants no output, or that
        a failed lookup showed offline. told is what to tell people about
        a failed one (see OutputError)."""
        failed_because = told or self._no_answer()
        with self._lock:
            if self._opened is not None:
                return
            # Offline because its open failed: only a later open changes
            # that, whatever lookups say meanwhile.
            open_failure_stands = (
                self._wanted
                and self._trouble is not None
                and not self._offline_by_lookup
            )
            if open_failure_stands:
                return
            if found and self._wanted and not self._offline_by_lookup:
                # Online, and wanted: its open will say.
                return
            before = self._trouble
            self._offline_by_lookup = not found
            if found:
                self._trouble = None
            else:
                self._failed_because(failed_because)
            if self._trouble == before:
                return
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
        opened = self._published()
        return None if opened is None else opened.output

    def _published(self) -> OpenedOutput[OutputT] | None:
        """The output frames go to, with the config it was opened for. The
        caller holds the lock."""
        if not self._wanted or self._shutting_down:
            # The close is queued on the loop: no new send may start.
            return None
        opened = self._opened
        if opened is None or not opened.ticket.is_current():
            return None
        return opened

    def _send_finished(self, output: OutputT, completed: bool) -> None:
        """One send through output has finished, completed or not: wake
        the closing step if it waits for the last of them, and show the
        device online if this was the first frame to go through an output
        opened after a loss. Any thread."""
        with self._lock:
            self._sends_in_flight -= 1
            finished = None
            if self._sends_in_flight == 0:
                finished = self._sends_finished
                self._sends_finished = None
            opened = self._opened
            still_published = opened is not None and opened.output is output
            trouble_changed = False
            first_frame_through = (
                completed and still_published and self._lost_because is not None
            )
            if first_frame_through:
                self._lost_because = None
                # Still offline if the background probe finds it so.
                before = self._trouble
                self._show_published_state()
                trouble_changed = self._trouble != before
        if finished is not None:
            call_on_loop(self._loop, finished.set)
        if trouble_changed:
            call_on_loop(self._loop, self._hooks.online_changed)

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

    def _lost_on_loop(self, reason: str | Exception, trouble_changed: bool) -> None:
        with self._lock:
            self._loss_pending = False
        what = Said("output lost: %s", reason)
        if self._failures == 0 and self._run_continues():
            # The connection dropped again soon after counting healthy: the
            # same run of failures, so not warned about.
            self._loss_was_quiet = True
            _LOGGER.debug("Device %s: %s", self._hooks.device_name(), what)
        else:
            self._log_failure(what, error=None)
        self._schedule_retry()
        if trouble_changed:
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
            # The output closing was the published one, or a stale one
            # opened while none was: either way none is published now.
            await self._stop_background_prepare()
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
        # A device may change its own config while it opens, and its calls
        # in the executor may finish without this task ever waiting: what
        # config_changed queued then would run only after this open has
        # failed, and take its failure for one of the config before. Let
        # it run first. No output is open here for a cancel to lose.
        await asyncio.sleep(0)
        with self._lock:
            overtaken = not attempt.is_current()
            if overtaken:
                self._opening = None
        if overtaken:
            # What ran just now changed what is wanted: look again, without
            # connecting to the device for nothing.
            self._dirty = True
            return
        try:
            output = await self._hooks.open_output(attempt)
        except Exception as error:  # noqa: BLE001 - every failure is retried
            reason = self._told(error)
            trouble_changed = False
            with self._lock:
                self._opening = None
                current = attempt.is_current()
                if current:
                    before = self._trouble
                    self._failed_because(reason)
                    self._offline_by_lookup = False
                    trouble_changed = self._trouble != before
            if current:
                self._open_failed(attempt.ticket, error)
            else:
                _LOGGER.debug(
                    "Device %s: a stale open failed: %s",
                    self._hooks.device_name(),
                    error,
                )
            # The same failure again changes nothing to announce.
            announce = current and trouble_changed
        else:
            trouble_changed = False
            published_online = False
            after_a_loss = False
            # Read before the lock: the hook is the device's.
            probed = self._hooks.probe_period() is not None
            with self._lock:
                self._opening = None
                current = attempt.is_current()
                if current:
                    self._opened = OpenedOutput(output, attempt.ticket)
                    # Each check reports afresh about the new output.
                    self._unreachable_by.clear()
                    after_a_loss = self._lost_because is not None
                    # After a loss, online once a frame goes through, or
                    # once the probe answers if the device has one.
                    before = self._trouble
                    asks_in_the_background = attempt.prepares_after_publishing or (
                        after_a_loss and probed
                    )
                    if before is not None and asks_in_the_background:
                        # Connected without asking the device, which did not
                        # answer: a frame can go through to a device that is
                        # off. Offline until the prepare or the probe at once
                        # finds that it answers.
                        self._unreachable_by[PeerCheck.PROBE] = before.told
                    self._show_published_state()
                    published_online = self._trouble is None
                    trouble_changed = self._trouble != before
                    self._offline_by_lookup = False
                else:
                    # Closed in the next step, never published.
                    self._to_close.append(output)
            if current:
                self._loss_was_quiet = False
                self._check_healthy_later(output)
                self._start_background_prepare(attempt, after_a_loss)
            # Published offline after a loss while already offline for the
            # same reason: no change to announce until a frame goes
            # through (_send_finished).
            announce = current and (published_online or trouble_changed)
        if announce:
            self._hooks.online_changed()
        # Whatever happened, look again: a stale result is waiting to close,
        # or what is wanted changed while the output opened.
        self._dirty = True

    def _start_background_prepare(
        self, attempt: OpenAttempt, after_a_loss: bool
    ) -> None:
        """Prepare the device behind the output attempt just published, if
        it connected first, and probe it every probe period, if the device
        has one: at once, for an output opened after a loss. Loop only."""
        probe_period = self._hooks.probe_period()
        if probe_period is None and not attempt.prepares_after_publishing:
            return
        probe_at_once = after_a_loss and probe_period is not None
        self._background_prepare = self._loop.create_task(
            self._keep_preparing(attempt, probe_period, probe_at_once)
        )

    async def _keep_preparing(
        self, attempt: OpenAttempt, probe_period: float | None, probe_at_once: bool
    ) -> None:
        """Prepare the device behind its published output until that
        succeeds, backing off between tries as a failed open does; then,
        if probe_period is given, probe it again every probe_period
        seconds, and from the start if probe_at_once. A failure shows the
        device offline, and the success after it online again; the output
        stays published throughout. The first failure in a row is warned
        about (_warn_about_trouble) and the rest log at debug; a failure
        other than OutputNotReady is a bug, logged with its traceback, and
        retried too. Cancelled when the output is unpublished. Loop
        only."""
        failures = 0
        probe_again = probe_at_once
        while attempt.is_current():
            try:
                if probe_again:
                    await self._hooks.probe_published(attempt)
                else:
                    await self._hooks.prepare_published(attempt)
            except OutputNotReady as reason:
                bug = None
                what = Said("preparing it failed: %s", reason)
                told = self._told(reason)
            except Exception as error:  # noqa: BLE001 - a bug, retried
                bug = error
                what = Said("preparing it failed")
                told = self._told(error)
            else:
                # It answers: again, or for the first time since it was
                # published offline.
                self._set_reachable(PeerCheck.PROBE, unreachable_because=None)
                if probe_period is None:
                    return
                failures = 0
                probe_again = True
                await self._wait(probe_period)
                continue
            if not attempt.is_current():
                # Failed for being superseded: the output is closing.
                return
            # A failed probe left the device needing preparing: it is
            # prepared again, with backoff, until it answers.
            probe_again = False
            # Its output may still take frames, but nothing says the device
            # answers (a UDP send to a device that is off succeeds).
            self._set_reachable(PeerCheck.PROBE, unreachable_because=told)
            if failures == 0:
                self._warn_about_trouble(what, error=bug)
            else:
                _LOGGER.debug(
                    "Device %s: %s", self._hooks.device_name(), what, exc_info=bug
                )
            delay = self._retry_delays[min(failures, len(self._retry_delays) - 1)]
            failures += 1
            await self._wait(delay)

    async def _wait(self, delay: float) -> None:
        """Wait delay seconds, timed by the scheduler the supervisor was
        given (call_later). Loop only."""
        wakeup = _Wakeup(self._loop)
        timer = self._call_later(delay, wakeup.wake)
        try:
            await wakeup.woken
        finally:
            timer.cancel()

    def _warn_about_trouble(self, what: Said, error: Exception | None) -> None:
        """Log trouble behind a published output: a send that failed
        (report_unreachable), or the first failure of a background
        prepare. One device that stops answering trips both, and every
        re-want starts a new background prepare, so this warns only if
        no such trouble was warned about in the last run_continues
        seconds, whichever reported it; otherwise it logs at debug. error,
        if given, is a bug: logged with its traceback. Safe from any
        thread."""
        now = self._loop.time()
        with self._lock:
            last_warning = self._trouble_warned_at
            warn = last_warning is None or now - last_warning >= self._run_continues_s
            if warn:
                self._trouble_warned_at = now
        _LOGGER.log(
            logging.WARNING if warn else logging.DEBUG,
            "Device %s: %s",
            self._hooks.device_name(),
            what,
            exc_info=error,
        )

    async def _stop_background_prepare(self) -> None:
        """Cancel the background prepare, if one runs, and wait for it to
        end. Loop only."""
        background_prepare = self._background_prepare
        self._background_prepare = None
        if background_prepare is None:
            return
        background_prepare.cancel()
        # Waits without raising its cancellation here.
        await asyncio.wait({background_prepare})

    def _check_healthy_later(self, output: OutputT) -> None:
        """Forget the failures before output if it is still published
        healthy_after seconds from now. Through the injected scheduler,
        as retries are. Loop only."""
        if self._healthy_timer is not None:
            # A newer output: the one it checked is no longer published.
            self._healthy_timer.cancel()
        self._healthy_candidate = output
        self._healthy_timer = self._call_later(
            self._healthy_after, self._healthy_after_passed
        )

    def _healthy_after_passed(self) -> None:
        """The healthy_after timer ran out: check the output it watched."""
        output = self._healthy_candidate
        self._healthy_candidate = None
        self._healthy_timer = None
        if output is not None:
            self._forget_failures_if_still_open(output)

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
            Said("opening its output failed: %s", error),
            error=None if expected else error,
        )
        self._schedule_retry()

    def _log_failure(self, what: Said, error: Exception | None) -> None:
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
