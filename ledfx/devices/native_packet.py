"""Devices whose output is one native packet sender (ledfx_senders)."""

import logging
import time
from ipaddress import IPv4Address
from typing import Generic, Protocol

import numpy as np
from numpy.typing import NDArray
from typing_extensions import TypeVar, override

from ledfx.devices import NetworkedDevice
from ledfx.devices.output_supervisor import OpenAttempt, OutputUnsupported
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


class FrameSender(Protocol):
    """A native sender, or an adapter around one, that takes whole frames."""

    def send(self, frame: NDArray[np.generic], /) -> None: ...

    def close(self) -> None: ...


FrameSenderT = TypeVar("FrameSenderT", bound=FrameSender)


class PeerReports(Protocol):
    """Where a ConnectionlessOutput reports whether its peer takes frames:
    the device's OutputSupervisor."""

    def report_unreachable(self, reason: str) -> None: ...

    def report_reachable(self) -> None: ...


class ConnectionlessOutput(Generic[FrameSenderT]):
    """The output of a sender over UDP, which has no connection to lose: a
    failed send means only that the device cannot be reached now. It keeps
    sending, and reports each change: unreachable at the first send that
    fails (the supervisor shows the device offline, and warns), and
    reachable at the first one that succeeds again. Nothing is reported
    for the failures in between."""

    def __init__(
        self,
        sender: FrameSenderT,
        peer_reports: PeerReports,
        device_name: str,
    ) -> None:
        self.sender = sender
        self._peer_reports = peer_reports
        self._device_name = device_name
        # Whether the last send failed.
        self.failing = False

    def send(self, frame: NDArray[np.generic]) -> None:
        try:
            self.sender.send(frame)
        except OSError as error:
            if not self.failing:
                self.failing = True
                self._peer_reports.report_unreachable(str(error))
            return
        if self.failing:
            _LOGGER.info("Device %s: sending again", self._device_name)
            self.failing = False
            self._peer_reports.report_reachable()

    def close(self) -> None:
        self.sender.close()


@BaseRegistry.no_registration
class NativePacketDevice(NetworkedDevice[ConnectionlessOutput[FrameSenderT]]):
    """A networked device whose output is a native packet sender over UDP.

    A subclass checks the config the sender is built from
    (_validate_configuration) and builds the sender (_make_sender); the
    base sends through it as a ConnectionlessOutput. A config update that
    fails the check is rejected, and the running output kept; a stored
    config that fails it opens nothing (OutputUnsupported) until it
    changes.
    """

    def _validate_configuration(self) -> None:
        """Raise ValueError if the config cannot build a sender. Called
        with device_lock held."""

    def _make_sender(self, destination: IPv4Address) -> FrameSenderT:
        """Build the sender for destination. Called with device_lock held,
        after _validate_configuration."""
        raise NotImplementedError

    @override
    def config_updated(self, config: NetworkedDevice.Config) -> None:
        super().config_updated(config)
        if self._output_changed():
            self._validate_configuration()

    @override
    async def _connect_to(
        self, destination: IPv4Address, attempt: OpenAttempt
    ) -> ConnectionlessOutput[FrameSenderT]:
        # Built from the config under device_lock: a config update changes
        # it under the same lock.
        with self.device_lock:
            try:
                self._validate_configuration()
                sender = self._make_sender(destination)
            except ValueError as error:
                # A config that can never build a sender (one stored before
                # the check): retrying it would fail the same way.
                raise OutputUnsupported(str(error)) from error
        return ConnectionlessOutput(sender, self._supervisor, self.name)
