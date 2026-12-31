"""A connectionless (UDP) output reports whether its peer takes frames:
unreachable at the first send that fails, reachable again only after a
quiet spell with no failed send."""

import errno

import numpy as np
import pytest
from ledfx_senders import DDPSender
from numpy.typing import NDArray

from ledfx.devices.native_packet import ConnectionlessOutput, PacedOutput
from ledfx.devices.output_supervisor import OutputLost

QUIET_S = 2.0
LOST_S = 10.0
FRAME = np.zeros((2, 3))


class FakeClock:
    """A monotonic clock that moves only when a test moves it."""

    def __init__(self) -> None:
        self.now = 100.0

    def time(self) -> float:
        return self.now


class FlakySender:
    """A sender whose next sends raise the errors queued, in order."""

    def __init__(self) -> None:
        self.failures: list[OSError | ValueError] = []
        self.sent = 0

    def send(self, frame: NDArray[np.generic], /) -> None:
        if self.failures:
            raise self.failures.pop(0)
        self.sent += 1

    def close(self) -> None:
        pass


class FlakyPacingSender:
    """A pacing sender (UDP realtime, OSC) whose next sends raise the
    errors queued, in order."""

    def __init__(self) -> None:
        self.failures: list[OSError] = []

    def send(self, frame: NDArray[np.generic], now: float) -> None:
        if self.failures:
            raise self.failures.pop(0)

    def close(self) -> None:
        pass


class RecordedReports:
    """Stands in for the supervisor: records each report."""

    def __init__(self) -> None:
        self.reports: list[str] = []

    def report_unreachable(self, reason: str | Exception) -> None:
        self.reports.append(f"unreachable: {reason}")

    def report_reachable(self) -> None:
        self.reports.append("reachable")


def output_with(
    sender: FlakySender, reports: RecordedReports, clock: FakeClock
) -> ConnectionlessOutput[FlakySender]:
    return ConnectionlessOutput(
        sender,
        reports,
        "strip",
        clock=clock.time,
        quiet_before_reachable=QUIET_S,
        failing_before_lost=LOST_S,
    )


def send_for(
    output: ConnectionlessOutput[FlakySender], clock: FakeClock, seconds: float
) -> None:
    """Send a frame every 0.1 s for seconds."""
    for _ in range(round(seconds / 0.1)):
        clock.now += 0.1
        output.send(FRAME)


def test_a_peer_that_stops_answering_is_reported_once() -> None:
    sender, reports, clock = FlakySender(), RecordedReports(), FakeClock()
    output = output_with(sender, reports, clock)
    refused = ConnectionRefusedError(errno.ECONNREFUSED, "refused")
    sender.failures = [refused] * 5
    send_for(output, clock, 0.5)
    # The errno's number differs between platforms: the message shows it.
    assert reports.reports == [f"unreachable: {refused}"]


def test_errors_between_sends_that_succeed_keep_the_peer_unreachable() -> None:
    # A connected UDP socket gets one ICMP error per packet the peer
    # refuses, so failed sends come between ones that succeed.
    sender, reports, clock = FlakySender(), RecordedReports(), FakeClock()
    output = output_with(sender, reports, clock)
    refused = ConnectionRefusedError(errno.ECONNREFUSED, "refused")
    no_route = OSError(errno.EHOSTUNREACH, "no route to host")
    for error in [refused, no_route, refused]:
        sender.failures = [error]
        clock.now += 0.1
        output.send(FRAME)
        send_for(output, clock, 1.0)
    assert reports.reports == [f"unreachable: {refused}"]
    assert sender.sent > 0


def test_a_peer_is_reachable_again_after_a_quiet_spell() -> None:
    sender, reports, clock = FlakySender(), RecordedReports(), FakeClock()
    output = output_with(sender, reports, clock)
    no_route = OSError(errno.EHOSTUNREACH, "no route to host")
    sender.failures = [no_route]
    clock.now += 0.1
    output.send(FRAME)
    send_for(output, clock, QUIET_S - 0.2)
    assert reports.reports == [f"unreachable: {no_route}"]
    send_for(output, clock, 0.3)
    assert reports.reports == [f"unreachable: {no_route}", "reachable"]
    send_for(output, clock, 1.0)
    assert reports.reports[-1] == "reachable" and len(reports.reports) == 2


def test_a_host_that_is_off_stays_unreachable_between_the_oss_reports() -> None:
    # A host that is off answers no ARP request. Linux reports that once
    # for each round of three requests, 3.1 s apart as measured, and the
    # sends between succeed.
    sender, reports, clock = FlakySender(), RecordedReports(), FakeClock()
    output = ConnectionlessOutput(sender, reports, "strip", clock=clock.time)
    no_route = OSError(errno.EHOSTUNREACH, "no route to host")
    for _ in range(5):
        send_for(output, clock, 3.1)
        sender.failures = [no_route]
        output.send(FRAME)
    assert reports.reports == [f"unreachable: {no_route}"]


def test_a_sender_whose_every_send_fails_is_given_up_on() -> None:
    # A connected UDP socket keeps the source address it connected from:
    # after the host's own address changes, every send fails until a new
    # socket is made.
    sender, reports, clock = FlakySender(), RecordedReports(), FakeClock()
    output = output_with(sender, reports, clock)
    no_network = OSError(errno.ENETUNREACH, "network is unreachable")
    sender.failures = [no_network] * 3
    output.send(FRAME)
    clock.now += LOST_S - 0.1
    output.send(FRAME)
    assert reports.reports == [f"unreachable: {no_network}"]
    clock.now += 0.1
    with pytest.raises(OutputLost, match="every send failed for 10 s"):
        output.send(FRAME)


# As ledfx-senders raises the "invalid argument" of Linux and that of Windows.
@pytest.mark.parametrize(
    ("number", "reason"),
    [(22, "Invalid argument"), (10022, "An invalid argument was supplied.")],
)
def test_an_invalid_argument_is_a_failed_send(number: int, reason: str) -> None:
    sender, reports, clock = FlakySender(), RecordedReports(), FakeClock()
    output = output_with(sender, reports, clock)
    invalid = ValueError(f"{reason} (os error {number})")
    sender.failures = [invalid]
    output.send(FRAME)
    unreachable = f"unreachable: {OSError(number, reason)}"
    assert reports.reports == [unreachable]
    send_for(output, clock, QUIET_S + 0.2)
    assert reports.reports == [unreachable, "reachable"]
    sender.failures = [invalid] * 2
    output.send(FRAME)
    clock.now += LOST_S
    with pytest.raises(OutputLost):
        output.send(FRAME)


@pytest.mark.parametrize("frame", [np.full((2, 3), np.nan), np.zeros((3, 3))])
def test_a_frame_that_the_sender_does_not_take_says_nothing_about_the_peer(
    frame: NDArray[np.float64],
) -> None:
    reports = RecordedReports()
    sender = DDPSender(6, destination="127.0.0.1")
    output = ConnectionlessOutput(sender, reports, "strip")
    try:
        with pytest.raises(ValueError):
            output.send(frame)
    finally:
        output.close()
    assert reports.reports == []


def test_a_send_that_succeeds_starts_the_failing_spell_again() -> None:
    sender, reports, clock = FlakySender(), RecordedReports(), FakeClock()
    output = output_with(sender, reports, clock)
    no_network = OSError(errno.ENETUNREACH, "network is unreachable")
    sender.failures = [no_network]
    output.send(FRAME)
    clock.now += LOST_S / 2
    output.send(FRAME)
    assert sender.sent == 1
    clock.now += 0.1
    sender.failures = [no_network] * 2
    output.send(FRAME)
    clock.now += LOST_S / 2
    # LOST_S since the first failure, but a send succeeded between: the
    # output is not given up on, and sends again.
    output.send(FRAME)
    output.send(FRAME)
    assert sender.sent == 2


def test_a_frame_that_a_pacing_sender_may_leave_out_does_not_count_as_sent() -> None:
    output = paced_output_with(FlakyPacingSender(), RecordedReports(), FakeClock())
    for frame in (FRAME, FRAME, FRAME + 1, FRAME + 1, FRAME):
        output.send(frame)
    assert output.frames_sent == 5
    assert output.frames_on_the_wire == 3


def test_a_failed_send_does_not_count_as_sent() -> None:
    sender = FlakySender()
    output = output_with(sender, RecordedReports(), FakeClock())
    sender.failures = [OSError(errno.ECONNREFUSED, "refused")]
    for _ in range(3):
        output.send(FRAME)
    assert output.frames_on_the_wire == 2


def paced_output_with(
    sender: FlakyPacingSender, reports: RecordedReports, clock: FakeClock
) -> ConnectionlessOutput[PacedOutput[FlakyPacingSender]]:
    return ConnectionlessOutput(
        PacedOutput(sender),
        reports,
        "strip",
        clock=clock.time,
        quiet_before_reachable=QUIET_S,
        failing_before_lost=LOST_S,
    )


def test_a_repeated_frame_a_pacing_sender_may_have_skipped_does_not_end_the_failing_spell() -> (
    None
):
    # A pacing sender sends nothing for a frame equal to the last one it
    # sent: that send says nothing about the peer.
    sender, reports, clock = FlakyPacingSender(), RecordedReports(), FakeClock()
    output = paced_output_with(sender, reports, clock)
    shown = np.full((2, 3), 7.0)
    output.send(shown)
    no_network = OSError(errno.ENETUNREACH, "network is unreachable")
    with pytest.raises(OutputLost, match="every send failed for 10 s"):
        for _ in range(11):
            sender.failures = [no_network]
            output.send(FRAME)
            clock.now += 0.5
            output.send(shown)
            clock.now += 0.5


def test_a_new_frame_through_a_pacing_sender_ends_the_failing_spell() -> None:
    sender, reports, clock = FlakyPacingSender(), RecordedReports(), FakeClock()
    output = paced_output_with(sender, reports, clock)
    output.send(np.full((2, 3), 7.0))
    no_network = OSError(errno.ENETUNREACH, "network is unreachable")
    for step in range(11):
        sender.failures = [no_network]
        output.send(FRAME)
        clock.now += 0.5
        output.send(np.full((2, 3), float(step)))
        clock.now += 0.5
    assert reports.reports == [f"unreachable: {no_network}"]


def test_a_quiet_spell_ends_the_failing_spell() -> None:
    # A repeated frame does not end it, but a quiet spell does: a failure
    # long after the peer answered again starts a new one.
    sender, reports, clock = FlakyPacingSender(), RecordedReports(), FakeClock()
    output = paced_output_with(sender, reports, clock)
    shown = np.full((2, 3), 7.0)
    output.send(shown)
    no_network = OSError(errno.ENETUNREACH, "network is unreachable")
    sender.failures = [no_network]
    output.send(shown)
    for _ in range(30):
        clock.now += 0.1
        output.send(shown)
    assert reports.reports[-1] == "reachable"
    clock.now += LOST_S
    sender.failures = [no_network]
    output.send(shown)
    assert reports.reports[-1] == f"unreachable: {no_network}"
