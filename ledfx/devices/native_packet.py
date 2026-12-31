"""Devices whose output is one native packet sender (ledfx_senders)."""

import logging
import re
import time
from collections.abc import Callable
from ipaddress import IPv4Address
from typing import Generic, Protocol

import numpy as np
from numpy.typing import NDArray
from typing_extensions import TypeVar, override

from ledfx.devices import NetworkedDevice
from ledfx.devices.output_supervisor import (
    OpenAttempt,
    OutputLost,
    OutputUnsupported,
)
from ledfx.errors import LedFxError
from ledfx.messages import BadValue
from ledfx.utils import BaseRegistry

_LOGGER = logging.getLogger(__name__)


class PacingSender(Protocol):
    """A sender that paces its own traffic from the time each frame is
    sent: UDP realtime and OSC repeat an unchanged frame only as a
    keepalive."""

    def send(self, frame: NDArray[np.generic], now: float) -> None: ...

    def close(self) -> None: ...


PacingSenderT = TypeVar("PacingSenderT", bound=PacingSender, default=PacingSender)


class PacedOutput(Generic[PacingSenderT]):
    """The output of a PacingSender: it sends each frame with the time."""

    def __init__(self, sender: PacingSenderT) -> None:
        self.sender = sender

    def send(self, frame: NDArray[np.generic]) -> None:
        self.sender.send(frame, now=time.monotonic())

    def close(self) -> None:
        self.sender.close()


class NativeSender(Protocol):
    """A native sender, or an adapter around one, that takes whole frames."""

    def send(self, frame: NDArray[np.generic], /) -> None: ...

    def close(self) -> None: ...


NativeSenderT = TypeVar("NativeSenderT", bound=NativeSender)


# Seconds with no failed send before a ConnectionlessOutput reports its
# peer reachable again. Longer than the OS goes between two reports about a
# host that is off. Linux, on a socket that asks for them (IP_RECVERR),
# reports one each time three ARP requests go unanswered: every 3.1 s as
# measured, and the sends between succeed.
QUIET_BEFORE_REACHABLE_S = 4.0
# Seconds in which every send failed before a ConnectionlessOutput gives
# up on its sender. A connected UDP socket keeps the source address it
# connected from: after the host's own address changes (a DHCP renew),
# every send fails until a new socket is made, which a reopen does.
FAILING_BEFORE_LOST_S = 10.0


# How Rust ends the text of the system's own errors, on every system and in every
# language: with the error's number.
SYSTEM_ERROR_NUMBER = re.compile(r" \(os error (\d+)\)$")


def refused_by_the_system(error: ValueError) -> OSError | None:
    """The system's error, if that is what a native sender raised as a ValueError:
    ledfx-senders does so for "invalid argument". None for the sender's own check
    of the frame, which has no number."""
    text = str(error)
    number = SYSTEM_ERROR_NUMBER.search(text)
    if number is None:
        return None
    return OSError(int(number[1]), text[: number.start()])


def reachability_clock() -> float:
    """The clock a ConnectionlessOutput times its quiet spell with."""
    return time.monotonic()


class PeerReports(Protocol):
    """Where a ConnectionlessOutput reports whether its peer takes frames:
    the device's OutputSupervisor."""

    def report_unreachable(self, reason: str | Exception) -> None: ...

    def report_reachable(self) -> None: ...


class ConnectionlessOutput(Generic[NativeSenderT]):
    """The output of a sender over UDP, which has no connection to lose: a
    failed send means only that the device cannot be reached now. It keeps
    sending, and reports each change: unreachable at the first send that
    fails (the supervisor shows the device offline, and warns), and
    reachable again once quiet_before_reachable seconds pass with no send
    failing. A connected UDP socket gets one ICMP error for each packet the
    peer refuses, and one every few seconds about a host that is off, so
    failed sends come between ones that succeed: reporting reachable at the
    first success would flap.

    Once every send has failed for failing_before_lost seconds, with none
    succeeding between, it raises OutputLost: the supervisor closes it and
    opens a new one, with a new sender and socket. A send that may have
    sent nothing (a repeated frame through a PacedOutput) is not one that
    succeeded; a quiet spell ends the failing one too."""

    def __init__(
        self,
        sender: NativeSenderT,
        peer_reports: PeerReports,
        device_name: str,
        *,
        clock: Callable[[], float] | None = None,
        quiet_before_reachable: float | None = None,
        failing_before_lost: float | None = None,
    ) -> None:
        self.sender = sender
        self._peer_reports = peer_reports
        self._device_name = device_name
        # reachability_clock, read here rather than bound as a default, so
        # a device test can set it.
        if clock is None:
            clock = reachability_clock
        self._clock = clock
        # QUIET_BEFORE_REACHABLE_S, read here rather than bound as a
        # default, so a device test can shorten it.
        if quiet_before_reachable is None:
            quiet_before_reachable = QUIET_BEFORE_REACHABLE_S
        self._quiet_before_reachable = quiet_before_reachable
        # FAILING_BEFORE_LOST_S, read here for the same reason.
        if failing_before_lost is None:
            failing_before_lost = FAILING_BEFORE_LOST_S
        self._failing_before_lost = failing_before_lost
        # How many frames it was given, whether they arrived or not
        # (SessionWatch).
        self.frames_sent = 0
        # How many of them certainly went out: without those that a sender may
        # have left out because they repeat the one before.
        self.frames_on_the_wire = 0
        # Whether the peer was reported unreachable, and not reachable
        # since.
        self.failing = False
        # Whether it raised OutputLost, as every send failed for so long.
        self.gave_up = False
        # Clock time of the last send that failed while failing.
        self._last_failure_at = 0.0
        # Clock time of the first failed send since the last one that
        # succeeded; None while the last send succeeded.
        self._every_send_failing_since: float | None = None
        # A PacedOutput's sender sends nothing for a frame equal to the
        # last one it sent (UDP realtime's minimised traffic, OSC), except
        # as a keepalive only it knows the time of.
        self._sender_skips_repeats = isinstance(sender, PacedOutput)
        # The last frame sent without an error, while the sender skips
        # repeats: None once a repeat of it failed
        # (_forget_repeat_that_failed).
        self._last_frame_sent: NDArray[np.generic] | None = None

    def send(self, frame: NDArray[np.generic]) -> None:
        self.frames_sent += 1
        try:
            self._send_or_raise_os_error(frame)
        except OSError as error:
            failed_at = self._clock()
            self._last_failure_at = failed_at
            if self._every_send_failing_since is None:
                self._every_send_failing_since = failed_at
            if not self.failing:
                self.failing = True
                self._peer_reports.report_unreachable(error)
            failing_for = failed_at - self._every_send_failing_since
            if failing_for >= self._failing_before_lost:
                self.gave_up = True
                raise OutputLost(
                    f"every send failed for {failing_for:.0f} s: {error}"
                ) from error
            self._forget_repeat_that_failed(frame)
            return
        if self._remember_frame_sent(frame):
            self.frames_on_the_wire += 1
            self._every_send_failing_since = None
        if not self.failing:
            return
        if self._clock() - self._last_failure_at >= self._quiet_before_reachable:
            _LOGGER.info("Device %s: sending again", self._device_name)
            self.failing = False
            # No send failed for the whole quiet spell.
            self._every_send_failing_since = None
            self._peer_reports.report_reachable()

    def _send_or_raise_os_error(self, frame: NDArray[np.generic]) -> None:
        """Send the frame. Raises OSError for every error of the system, and
        ValueError only for a frame that the sender doesn't take."""
        try:
            self.sender.send(frame)
        except ValueError as error:
            system_error = refused_by_the_system(error)
            if system_error is None:
                raise
            raise system_error from error

    def _forget_repeat_that_failed(self, frame: NDArray[np.generic]) -> None:
        """After the send of frame failed: if it repeated the last frame
        sent, the sender tried it as a keepalive. That is still due, so
        the sender cannot skip the next frame, even the same one."""
        last_frame_sent = self._last_frame_sent
        if last_frame_sent is not None and np.array_equal(frame, last_frame_sent):
            self._last_frame_sent = None

    def _remember_frame_sent(self, frame: NDArray[np.generic]) -> bool:
        """Remember frame, whose send raised nothing, as the last one sent,
        and return whether the send certainly reached the network: not a
        frame a sender that skips repeats may have skipped."""
        if not self._sender_skips_repeats:
            return True
        last_frame_sent = self._last_frame_sent
        self._last_frame_sent = frame.copy()
        if last_frame_sent is None:
            return True
        return not np.array_equal(frame, last_frame_sent)

    def close(self) -> None:
        self.sender.close()


@BaseRegistry.no_registration
class NativePacketDevice(NetworkedDevice[ConnectionlessOutput[NativeSenderT]]):
    """A networked device whose output is a native packet sender over UDP.

    A subclass checks the config the sender is built from
    (_validate_configuration) and builds the sender (_make_sender); the
    base sends through it as a ConnectionlessOutput. A config update that
    fails the check is rejected, and the running output kept; a stored
    config that fails it opens nothing (OutputUnsupported) until it
    changes.
    """

    # A UDP send never waits.
    SENDS_CAN_WAIT = False

    @property
    @override
    def stays_black(self) -> bool:
        # What receives the packets may be a WLED, or anything else with a timeout.
        return False

    def _validate_configuration(self) -> None:
        """Raise ValueError if the config cannot build a sender. Called
        with device_lock held."""

    def _make_sender(self, destination: IPv4Address) -> NativeSenderT:
        """Build the sender for destination. Called with device_lock held,
        after _validate_configuration."""
        raise NotImplementedError

    def _quiet_before_reachable(self) -> float:
        """Seconds with no failed send before the device shows online
        again. Called with device_lock held, after _make_sender."""
        return QUIET_BEFORE_REACHABLE_S

    @override
    def config_updated(self, config: NetworkedDevice.Config) -> None:
        super().config_updated(config)
        if self._output_changed():
            self._validate_configuration()

    @override
    async def _connect_to(
        self, destination: IPv4Address, attempt: OpenAttempt
    ) -> ConnectionlessOutput[NativeSenderT]:
        # Built from the config under device_lock: a config update changes
        # it under the same lock.
        with self.device_lock:
            try:
                self._validate_configuration()
                sender = self._make_sender(destination)
                quiet_before_reachable = self._quiet_before_reachable()
            except ValueError as error:
                # A config that can never build a sender (one stored before
                # the check): retrying it would fail the same way.
                told = error.told if isinstance(error, (BadValue, LedFxError)) else None
                raise OutputUnsupported(str(error), told=told) from error
        return ConnectionlessOutput(
            sender,
            self._supervisor,
            self.name,
            quiet_before_reachable=quiet_before_reachable,
        )
