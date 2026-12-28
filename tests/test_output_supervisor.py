"""The output supervisor converges a device's output on what it wants."""

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import numpy as np
import pytest
from numpy.typing import NDArray
from typing_extensions import override

from ledfx.devices.output_supervisor import (
    RUN_CONTINUES_S,
    FrameDropped,
    OpenAttempt,
    OutputHooks,
    OutputNotReady,
    OutputSupervisor,
    OutputUnsupported,
)
from tests.test_utilities.clock import HandClock, set_wall_clock

FAST_RETRIES = (0.05, 0.1, 0.2)
# Long enough that no test sees an output stay healthy unless it waits.
SLOW_HEALTHY_S = 600.0


class FakeOutput:
    def __init__(self, number: int) -> None:
        self.number = number
        self.closed = False

    def send(self, frame: NDArray[np.generic]) -> None:
        pass

    def close(self) -> None:
        self.closed = True


class FakeDevice:
    """Records what the supervisor asks of a device. Each open waits for
    a test to allow it when gated, and can be made to fail."""

    def __init__(self) -> None:
        self.name = "fake"
        self.address: str | None = "192.0.2.1"
        self.opened: list[FakeOutput] = []
        self.closed: list[FakeOutput] = []
        self.announcements = 0
        self.open_errors: list[Exception] = []
        self.gate: asyncio.Event | None = None
        # Whether closing an output lets the loop run other work.
        self.close_yields = True
        self.open_started = asyncio.Event()
        self.steps_running = 0
        self.open_times: list[float] = []
        # What happened, in order: "open 1", "close 1".
        self.history: list[str] = []
        self.most_steps_at_once = 0
        # Raised by the next announcement, to stand for a bug in a hook.
        self.announcement_error: Exception | None = None
        # How many times an open in flight was asked to give up.
        self.interruptions = 0
        # Whether each open connects first, and has the supervisor prepare
        # the device once the output is published.
        self.prepare_after_publishing = False
        # Raised, in order, by the background prepares.
        self.prepare_errors: list[BaseException] = []
        # Loop time of each background prepare.
        self.prepare_times: list[float] = []
        # Set while a background prepare waits for it, when given.
        self.prepare_gate: asyncio.Event | None = None
        self.prepares_cancelled = 0
        # Seconds between probes behind a published output, if any.
        self.probe_period_s: float | None = None
        # Loop time of each probe behind a published output.
        self.probe_times: list[float] = []
        # Raised, in order, by the probes.
        self.probe_errors: list[BaseException] = []
        # If set, each probe waits for it.
        self.probe_gate: asyncio.Event | None = None

    def hooks(self) -> OutputHooks[FakeOutput]:
        return OutputHooks(
            device_name=self.device_name,
            address=self.shown_address,
            open_output=self.open_output,
            close_output=self.close_output,
            online_changed=self.online_changed,
            interrupt_open=self.interrupt_open,
            prepare_published=self.prepare_published,
            probe_period=self.probe_period,
            probe_published=self.probe_published,
        )

    def device_name(self) -> str:
        return self.name

    def shown_address(self) -> str | None:
        return self.address

    def _enter_step(self) -> None:
        self.steps_running += 1
        self.most_steps_at_once = max(self.most_steps_at_once, self.steps_running)

    async def open_output(self, attempt: OpenAttempt) -> FakeOutput:
        self._enter_step()
        try:
            self.open_times.append(asyncio.get_running_loop().time())
            self.open_started.set()
            if self.gate is not None:
                await self.gate.wait()
            if self.open_errors:
                raise self.open_errors.pop(0)
            if self.prepare_after_publishing:
                attempt.prepare_after_publishing()
            output = FakeOutput(len(self.opened) + 1)
            self.opened.append(output)
            self.history.append(f"open {output.number}")
            return output
        finally:
            self.steps_running -= 1

    async def close_output(self, output: FakeOutput) -> None:
        self._enter_step()
        try:
            if self.close_yields:
                await asyncio.sleep(0)
            output.closed = True
            self.closed.append(output)
            self.history.append(f"close {output.number}")
        finally:
            self.steps_running -= 1

    def online_changed(self) -> None:
        self.announcements += 1
        if self.announcement_error is not None:
            raise self.announcement_error

    def interrupt_open(self) -> None:
        self.interruptions += 1

    async def prepare_published(self, attempt: OpenAttempt) -> None:
        self.prepare_times.append(asyncio.get_running_loop().time())
        try:
            if self.prepare_gate is not None:
                await self.prepare_gate.wait()
        except asyncio.CancelledError:
            self.prepares_cancelled += 1
            raise
        if self.prepare_errors:
            raise self.prepare_errors.pop(0)

    def probe_period(self) -> float | None:
        return self.probe_period_s

    async def probe_published(self, attempt: OpenAttempt) -> None:
        self.probe_times.append(asyncio.get_running_loop().time())
        if self.probe_gate is not None:
            await self.probe_gate.wait()
        if self.probe_errors:
            raise self.probe_errors.pop(0)


class RecordedRetries:
    """Schedules a supervisor's retries as loop.call_later does, and
    records the delay each was scheduled after: a test checks the delays
    asked for, not how long a busy machine took to run them.

    The supervisor also schedules its healthy check (healthy_after)
    through it: that is recorded in healthy_checks, and the other waits
    in delays."""

    def __init__(self) -> None:
        self.delays: list[float] = []
        self.healthy_checks: list[float] = []
        self.timers: list[asyncio.TimerHandle] = []
        # The supervisor's healthy_after, which make_supervisor sets: a
        # wait that long is its healthy check. Tests give it a value no
        # other wait has.
        self.healthy_after: float | None = None

    def record(self, delay: float, timer: asyncio.TimerHandle) -> None:
        """Record a wait in delays and timers, or the healthy check in
        healthy_checks."""
        if delay == self.healthy_after:
            self.healthy_checks.append(delay)
        else:
            self.delays.append(delay)
            self.timers.append(timer)

    def call_later(
        self, delay: float, callback: Callable[[], None]
    ) -> asyncio.TimerHandle:
        timer = asyncio.get_running_loop().call_later(delay, callback)
        self.record(delay, timer)
        return timer


class HeldRetries(RecordedRetries):
    """Records each retry's delay as RecordedRetries does, but runs none
    until the test calls release(): a test can check the state between a
    failure and its retry without racing the retry."""

    # In effect never: release() runs a held retry.
    HOLD_S = 3600.0

    def __init__(self) -> None:
        super().__init__()
        self.held: list[tuple[asyncio.TimerHandle, Callable[[], None]]] = []

    @override
    def call_later(
        self, delay: float, callback: Callable[[], None]
    ) -> asyncio.TimerHandle:
        timer = asyncio.get_running_loop().call_later(self.HOLD_S, callback)
        self.record(delay, timer)
        self.held.append((timer, callback))
        return timer

    def release(self) -> None:
        """Run every held retry the supervisor has not cancelled."""
        held = self.held
        self.held = []
        for timer, callback in held:
            if not timer.cancelled():
                timer.cancel()
                callback()


def make_supervisor(
    device: FakeDevice,
    healthy_after: float = SLOW_HEALTHY_S,
    run_continues: float = RUN_CONTINUES_S,
    retry_delays: tuple[float, ...] = FAST_RETRIES,
    retries: RecordedRetries | None = None,
) -> OutputSupervisor[FakeOutput]:
    if retries is None:
        retries = RecordedRetries()
    retries.healthy_after = healthy_after
    return OutputSupervisor(
        asyncio.get_running_loop(),
        device.hooks(),
        retry_delays=retry_delays,
        healthy_after=healthy_after,
        run_continues=run_continues,
        call_later=retries.call_later,
    )


async def settle(supervisor: OutputSupervisor[FakeOutput]) -> None:
    """Wait until the supervisor has nothing left to do right now."""
    for _ in range(50):
        await asyncio.sleep(0)
    assert await supervisor.wait_until_idle(timeout=1)


async def wait_for_opens(device: FakeDevice, count: int) -> None:
    """Wait until the supervisor has tried to open count times."""
    async with asyncio.timeout(3):
        while len(device.open_times) < count:
            await asyncio.sleep(0.005)


async def wait_for_prepares(device: FakeDevice, count: int) -> None:
    """Wait until the supervisor has prepared in the background count
    times."""
    async with asyncio.timeout(3):
        while len(device.prepare_times) < count:
            await asyncio.sleep(0.005)


def other_tasks() -> set[asyncio.Task[object]]:
    """The tasks still pending on the loop, but the test's own."""
    return asyncio.all_tasks() - {asyncio.current_task()}


async def test_wanted_output_opens_and_unwanted_output_closes() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)

    supervisor.want()
    await settle(supervisor)
    first = device.opened[0]
    assert supervisor.output is first
    assert supervisor.online and device.announcements == 1

    supervisor.unwant()
    await settle(supervisor)
    assert supervisor.output is None
    assert first.closed and len(device.opened) == 1


@pytest.mark.parametrize("change", ["unwant", "config_changed", "shutdown"])
async def test_an_open_that_goes_stale_is_interrupted_once(change: str) -> None:
    device = FakeDevice()
    device.gate = asyncio.Event()
    supervisor = make_supervisor(device)
    supervisor.want()
    await device.open_started.wait()
    supervisor.want()  # still current: not interrupted
    await asyncio.sleep(0)
    assert device.interruptions == 0
    shutting_down: asyncio.Task[None] | None = None
    if change == "unwant":
        supervisor.unwant()
        supervisor.unwant()
    elif change == "config_changed":
        supervisor.config_changed()
        supervisor.config_changed()
    else:
        shutting_down = asyncio.create_task(supervisor.shutdown(1))
    for _ in range(5):
        await asyncio.sleep(0)
    assert device.interruptions == 1
    device.gate.set()
    if shutting_down is not None:
        await shutting_down
    await settle(supervisor)
    assert device.opened[0].closed


async def test_a_nudge_storm_runs_one_step_at_a_time() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    with ThreadPoolExecutor(max_workers=8) as pool:
        for _ in range(200):
            pool.submit(supervisor.want)
            pool.submit(supervisor.retry_now)
    await settle(supervisor)
    assert len(device.opened) == 1
    assert device.most_steps_at_once == 1


async def test_open_and_close_never_overlap() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    for _ in range(20):
        supervisor.want()
        supervisor.config_changed()
        supervisor.unwant()
        supervisor.want()
    await settle(supervisor)
    assert device.most_steps_at_once == 1
    assert len(device.opened) - len(device.closed) == 1
    assert supervisor.output is device.opened[-1]


async def let_the_gated_open_finish(
    device: FakeDevice, supervisor: OutputSupervisor[FakeOutput]
) -> None:
    await asyncio.sleep(0)
    assert device.gate is not None
    device.gate.set()
    await settle(supervisor)


async def test_an_open_overtaken_by_a_config_change_is_closed_not_published() -> None:
    device = FakeDevice()
    device.gate = asyncio.Event()
    supervisor = make_supervisor(device)
    supervisor.want()
    await device.open_started.wait()

    supervisor.config_changed()
    await let_the_gated_open_finish(device, supervisor)

    assert device.opened[0].closed
    # Opened again for the new config, and only that one is published.
    assert supervisor.output is device.opened[1] and not device.opened[1].closed


async def test_an_open_overtaken_by_unwant_is_closed_not_published() -> None:
    device = FakeDevice()
    device.gate = asyncio.Event()
    supervisor = make_supervisor(device)
    supervisor.want()
    await device.open_started.wait()

    supervisor.unwant()
    await let_the_gated_open_finish(device, supervisor)

    assert device.opened[0].closed
    assert supervisor.output is None and len(device.opened) == 1


async def test_config_change_replaces_the_open_output() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    old = device.opened[0]

    supervisor.config_changed()
    await settle(supervisor)
    assert old.closed and supervisor.output is device.opened[1]


async def test_the_healthy_check_is_scheduled_through_the_injected_scheduler() -> None:
    device = FakeDevice()
    retries = RecordedRetries()
    supervisor = make_supervisor(device, retries=retries)
    supervisor.want()
    await wait_for_opens(device, 1)
    await settle(supervisor)
    # Once it has stayed published this long, the failures before it are
    # forgotten.
    assert retries.healthy_checks == [SLOW_HEALTHY_S]
    assert retries.delays == []


async def test_not_ready_retries_with_growing_capped_delays() -> None:
    device = FakeDevice()
    device.open_errors = [OutputNotReady("refused")] * 4
    retries = RecordedRetries()
    supervisor = make_supervisor(device, retries=retries)
    supervisor.want()
    await wait_for_opens(device, 5)
    await settle(supervisor)
    # The delays asked for, not the wall-clock gaps (a timer can run up to
    # one clock tick early): the last delay repeats instead of doubling
    # again (0.4 s).
    assert retries.delays == [0.05, 0.1, 0.2, 0.2]
    assert supervisor.output is device.opened[0]
    assert supervisor.online and len(device.open_times) == 5


async def test_a_config_change_resets_the_backoff() -> None:
    device = FakeDevice()
    device.open_errors = [OutputNotReady("refused")] * 2
    retries = RecordedRetries()
    supervisor = make_supervisor(device, retries=retries)
    supervisor.want()
    await wait_for_opens(device, 3)
    await settle(supervisor)
    assert supervisor.output is not None

    device.open_errors = [OutputNotReady("refused")]
    supervisor.config_changed()
    await wait_for_opens(device, 5)
    await settle(supervisor)
    # Back to the first delay (0.05 s), not the third (0.2 s).
    assert retries.delays == [0.05, 0.1, 0.05]
    assert supervisor.output is device.opened[-1]


async def lose_each_output(
    device: FakeDevice, supervisor: OutputSupervisor[FakeOutput], count: int
) -> None:
    """Report each of the next count outputs lost as soon as it opens."""
    for _ in range(count):
        await wait_for_opens(device, len(device.open_times) + 1)
        await settle(supervisor)
        supervisor.report_lost(device.opened[-1], "send failed")


async def test_outputs_lost_again_and_again_back_off() -> None:
    # An output that opens and is lost at once is retried like one that
    # never opens: 0.05, 0.1, then 0.2 s apart.
    device = FakeDevice()
    retries = RecordedRetries()
    supervisor = make_supervisor(device, retries=retries)
    supervisor.want()
    await lose_each_output(device, supervisor, 3)
    await wait_for_opens(device, 4)
    assert retries.delays == list(FAST_RETRIES)


async def test_only_the_first_loss_in_a_row_is_a_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    with caplog.at_level(logging.DEBUG, logger="ledfx.devices.output_supervisor"):
        supervisor.want()
        await lose_each_output(device, supervisor, 3)
        await wait_for_opens(device, 4)
    losses = [record.levelno for record in caplog.records if "lost" in record.message]
    assert losses == [logging.WARNING, logging.DEBUG, logging.DEBUG]


async def test_a_failed_reopen_after_a_quiet_loss_warns(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The window keeps a connection that keeps dropping quiet, but only the
    # loss itself: if the device then stays down, that is news.
    device = FakeDevice()
    device.open_errors = [OutputNotReady("starting up")]
    supervisor = make_supervisor(device, healthy_after=0.05, run_continues=60.0)
    with caplog.at_level(logging.DEBUG, logger="ledfx.devices.output_supervisor"):
        supervisor.want()
        await wait_for_opens(device, 2)
        await settle(supervisor)
        await asyncio.sleep(0.1)  # longer than healthy_after
        device.open_errors = [OutputNotReady("down"), OutputNotReady("still down")]
        supervisor.report_lost(device.opened[-1], "connection reset")
        await wait_for_opens(device, 5)
    logged = [(record.levelno, record.message) for record in caplog.records]
    assert logged == [
        (logging.WARNING, "Device fake: opening its output failed: starting up"),
        (logging.DEBUG, "Device fake: output lost: connection reset"),
        (logging.WARNING, "Device fake: opening its output failed: down"),
        (logging.DEBUG, "Device fake: opening its output failed: still down"),
    ]


async def test_an_output_that_stays_open_resets_the_backoff() -> None:
    device = FakeDevice()
    device.open_errors = [OutputNotReady("refused")] * 2
    retries = RecordedRetries()
    # Unlike any retry delay, so the healthy check is told apart.
    supervisor = make_supervisor(device, healthy_after=0.08, retries=retries)
    supervisor.want()
    await wait_for_opens(device, 3)
    await settle(supervisor)
    await asyncio.sleep(0.1)  # longer than healthy_after

    supervisor.report_lost(device.opened[-1], "send failed")
    await wait_for_opens(device, 4)
    # Back to the first delay (0.05 s), not the third (0.2 s).
    assert retries.delays == [0.05, 0.1, 0.05]


async def test_not_ready_keeps_the_device_wanted_while_offline() -> None:
    device = FakeDevice()
    device.gate = asyncio.Event()
    device.open_errors = [OutputNotReady("dns")]
    # Held, so the retry cannot open before the checks below.
    supervisor = make_supervisor(device, retries=HeldRetries())
    supervisor.want()
    device.gate.set()
    await settle(supervisor)
    assert supervisor.wanted and not supervisor.online
    assert supervisor.output is None


async def test_unexpected_errors_are_logged_and_retried(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = FakeDevice()
    device.open_errors = [RuntimeError("bug")]
    supervisor = make_supervisor(device)
    with caplog.at_level(logging.WARNING):
        supervisor.want()
        await wait_for_opens(device, 2)
        await settle(supervisor)
    assert "opening its output failed" in caplog.text
    assert caplog.records[0].exc_info is not None
    assert supervisor.output is device.opened[0]


async def test_unsupported_waits_for_a_config_change() -> None:
    device = FakeDevice()
    device.open_errors = [OutputUnsupported("no direct mode")]
    supervisor = make_supervisor(device)
    supervisor.want()
    await asyncio.sleep(0.3)  # longer than any retry delay
    await settle(supervisor)
    supervisor.want()
    await settle(supervisor)
    assert len(device.open_times) == 1 and not supervisor.online

    supervisor.config_changed()
    await settle(supervisor)
    assert supervisor.output is device.opened[0]


class SelfChangingDevice(FakeDevice):
    """Finds a new setting while its first output opens, and stores it, as
    a Hue bridge does with its zone: that open is out of date. Nothing it
    does lets the loop run other work, as when each call in the executor
    has finished by the time it is awaited."""

    def __init__(self) -> None:
        super().__init__()
        self.close_yields = False
        self.supervisor: OutputSupervisor[FakeOutput] | None = None

    @override
    async def open_output(self, attempt: OpenAttempt) -> FakeOutput:
        if not self.open_times:
            assert self.supervisor is not None
            self.supervisor.config_changed()
        return await super().open_output(attempt)

    @override
    def interrupt_open(self) -> None:
        super().interrupt_open()
        self.history.append("interrupt")


async def test_a_refusal_after_the_device_stored_a_setting_stands() -> None:
    device = SelfChangingDevice()
    device.open_errors = [
        OutputNotReady("out of date"),
        OutputUnsupported("refused the credentials"),
    ]
    supervisor = make_supervisor(device)
    device.supervisor = supervisor
    supervisor.want()
    await settle(supervisor)
    # The one that went out of date, and the one that was refused.
    assert len(device.open_times) == 2
    assert device.opened == [] and not supervisor.online

    supervisor.config_changed()
    await settle(supervisor)
    assert supervisor.output is device.opened[0]


async def test_a_failure_after_the_device_stored_a_setting_backs_off() -> None:
    device = SelfChangingDevice()
    device.open_errors = [OutputNotReady("out of date"), OutputNotReady("no answer")]
    retries = HeldRetries()
    supervisor = make_supervisor(device, retries=retries)
    device.supervisor = supervisor
    supervisor.want()
    await settle(supervisor)
    assert len(device.open_times) == 2
    assert retries.delays == [FAST_RETRIES[0]]

    retries.release()
    await settle(supervisor)
    assert supervisor.output is device.opened[0]


async def test_an_open_is_not_interrupted_for_the_one_before_it() -> None:
    device = SelfChangingDevice()
    supervisor = make_supervisor(device)
    device.supervisor = supervisor
    supervisor.want()
    await settle(supervisor)
    assert device.history == ["open 1", "close 1", "interrupt", "open 2"]
    assert supervisor.output is device.opened[1]


@pytest.mark.parametrize(
    ("change", "opens"),
    [
        pytest.param(OutputSupervisor.unwant, 0, id="unwanted"),
        pytest.param(OutputSupervisor.config_changed, 1, id="config changed"),
    ],
)
async def test_an_open_out_of_date_before_it_starts_does_not_connect(
    change: Callable[[OutputSupervisor[FakeOutput]], None], opens: int
) -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.want()
    # One round of the loop starts the supervisor's task. In the next it
    # begins the open, which lets the loop run before it asks the device.
    for _ in range(2):
        await asyncio.sleep(0)
    assert device.open_times == []
    change(supervisor)
    await settle(supervisor)
    assert len(device.open_times) == opens


async def test_unwant_stops_retrying_and_want_starts_afresh() -> None:
    device = FakeDevice()
    device.open_errors = [OutputNotReady("refused")]
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    supervisor.unwant()
    await asyncio.sleep(0.3)  # longer than any retry delay
    await settle(supervisor)
    assert device.opened == [] and len(device.open_times) == 1

    supervisor.want()
    await settle(supervisor)
    assert supervisor.output is device.opened[0]


async def test_a_loss_reported_behind_a_queued_runner_still_backs_off() -> None:
    device = FakeDevice()
    retries = HeldRetries()
    supervisor = make_supervisor(device, retries=retries)
    supervisor.want()
    await wait_for_opens(device, 1)
    await settle(supervisor)
    # A close that never waits: nothing else runs between it and the
    # runner's next step.
    device.close_yields = False
    # A nudge starts a runner, queued on the loop before the loss is.
    supervisor.want()
    await asyncio.sleep(0)
    supervisor.report_lost(device.opened[-1], "send failed")
    await settle(supervisor)
    # The reopen waits for its backoff, held here.
    assert len(device.open_times) == 1
    retries.release()
    await wait_for_opens(device, 2)


async def test_a_lost_output_is_closed_and_reopened() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    lost = device.opened[0]

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(supervisor.report_lost, lost, "send failed")
    assert supervisor.output is None and not supervisor.online
    await wait_for_opens(device, 2)
    await settle(supervisor)
    assert lost.closed and supervisor.output is device.opened[1]
    # Online again once a frame goes through the new output.
    assert not supervisor.online
    with supervisor.sending() as output:
        assert output is device.opened[1]
    assert supervisor.online


async def test_a_report_about_an_old_output_is_ignored() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    old = device.opened[0]
    supervisor.config_changed()
    await settle(supervisor)

    supervisor.report_lost(old, "late report")
    await settle(supervisor)
    assert supervisor.output is device.opened[1] and supervisor.online
    assert len(device.opened) == 2


async def test_a_loss_of_an_output_already_out_of_date_is_ignored() -> None:
    """A send still under way when the config changes can fail on the old
    output: the new one opens at once, and the device stays online."""
    device = FakeDevice()
    retries = RecordedRetries()
    supervisor = make_supervisor(device, retries=retries)
    supervisor.want()
    await settle(supervisor)
    old = device.opened[0]
    supervisor.config_changed()
    supervisor.report_lost(old, "send failed")
    await settle(supervisor)
    assert old.closed and supervisor.output is device.opened[1]
    assert supervisor.online and retries.delays == []


async def test_a_loss_of_an_output_no_longer_wanted_is_ignored() -> None:
    """The next want opens at once, not after a backoff."""
    device = FakeDevice()
    retries = RecordedRetries()
    supervisor = make_supervisor(device, retries=retries)
    supervisor.want()
    await settle(supervisor)
    stopped = device.opened[0]
    supervisor.unwant()
    supervisor.report_lost(stopped, "send failed")
    await settle(supervisor)
    assert stopped.closed
    supervisor.want()
    await settle(supervisor)
    assert supervisor.output is device.opened[1]
    assert supervisor.online and retries.delays == []


async def test_shutdown_closes_and_never_reopens() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)

    await supervisor.shutdown(timeout=1)
    assert device.opened[0].closed and supervisor.output is None
    supervisor.want()
    await settle(supervisor)
    assert len(device.opened) == 1
    # Not wanted either: nothing would ever open it.
    assert not supervisor.wanted


async def test_shutdown_gives_up_after_its_timeout(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = FakeDevice()
    device.gate = asyncio.Event()
    supervisor = make_supervisor(device)
    supervisor.want()
    await device.open_started.wait()
    await supervisor.shutdown(timeout=0.01)
    assert "did not close" in caplog.text
    device.gate.set()
    await settle(supervisor)
    assert device.opened[0].closed and supervisor.output is None


async def test_a_hook_bug_is_logged_and_the_next_nudge_recovers(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    device.announcement_error = RuntimeError("bug")
    supervisor.want()
    await settle(supervisor)
    assert "output supervisor failed" in caplog.text
    device.announcement_error = None

    supervisor.unwant()
    await settle(supervisor)
    assert device.opened[0].closed and supervisor.output is None


async def test_an_out_of_date_output_closes_before_its_replacement_opens() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    supervisor.config_changed()
    await settle(supervisor)
    assert device.history == ["open 1", "close 1", "open 2"]


async def test_an_out_of_date_output_gets_no_frames() -> None:
    # Frames rendered for the new config would not fit it.
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    device.gate = asyncio.Event()
    supervisor.config_changed()
    assert supervisor.output is None
    device.gate.set()
    await settle(supervisor)
    assert supervisor.output is device.opened[1]


async def test_retry_now_skips_the_wait() -> None:
    device = FakeDevice()
    device.open_errors = [OutputNotReady("refused")] * 3
    retries = RecordedRetries()
    supervisor = make_supervisor(device, retries=retries)
    supervisor.want()
    await wait_for_opens(device, 3)
    await settle(supervisor)
    # The next attempt would wait 0.2 s.
    supervisor.retry_now()
    await settle(supervisor)
    assert supervisor.output is device.opened[0]
    # It opened without waiting: the retry scheduled was cancelled.
    assert retries.delays == [0.05, 0.1, 0.2]
    assert retries.timers[-1].cancelled()


async def test_the_config_ticket_goes_stale_on_a_config_change() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    ticket = supervisor.config_ticket()
    assert ticket.is_current()
    supervisor.config_changed()
    assert not ticket.is_current()


async def test_only_the_first_failure_in_a_row_is_a_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A port in use fails every retry: one warning, then debug lines.
    device = FakeDevice()
    device.open_errors = [OSError("address in use")] * 3
    supervisor = make_supervisor(device)
    with caplog.at_level(logging.DEBUG, logger="ledfx.devices.output_supervisor"):
        supervisor.want()
        await wait_for_opens(device, 4)
        await settle(supervisor)
    failures = [record for record in caplog.records if "failed" in record.message]
    assert [record.levelno for record in failures] == [
        logging.WARNING,
        logging.DEBUG,
        logging.DEBUG,
    ]
    assert supervisor.output is device.opened[0]


async def test_reachability_shows_online_and_keeps_the_output_open() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    output = device.opened[0]
    announced = device.announcements

    supervisor.report_unreachable("host unreachable")
    supervisor.report_unreachable("host unreachable")
    await settle(supervisor)
    assert not supervisor.online and device.announcements == announced + 1
    # The output stays open and published: only the peer is silent.
    assert supervisor.output is output and not output.closed

    supervisor.report_reachable()
    await settle(supervisor)
    assert supervisor.online and device.announcements == announced + 2


async def test_a_new_output_starts_online() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    supervisor.report_unreachable("host unreachable")
    supervisor.config_changed()
    await settle(supervisor)
    assert supervisor.online


async def test_an_expected_failure_is_logged_without_a_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = FakeDevice()
    device.open_errors = [OutputNotReady("refused")]
    supervisor = make_supervisor(device)
    with caplog.at_level(logging.WARNING):
        supervisor.want()
        await settle(supervisor)
    failures = [record for record in caplog.records if "failed" in record.message]
    assert len(failures) == 1 and failures[0].exc_info is None


async def test_status_reads_do_not_wait_for_a_frame_being_sent() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    sending = threading.Event()
    sent = threading.Event()

    def send_slowly() -> None:
        with supervisor.sending():
            sending.set()
            sent.wait(2)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(send_slowly)
        assert sending.wait(1)
        started = time.monotonic()
        try:
            assert supervisor.online and supervisor.wanted
            assert supervisor.output is device.opened[0]
        finally:
            sent.set()
    assert time.monotonic() - started < 0.5


async def test_an_output_closes_only_after_the_frame_being_sent() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    output = device.opened[0]
    sending = threading.Event()
    closed_during_send: list[bool] = []

    def send_slowly() -> None:
        with supervisor.sending() as sending_to:
            assert sending_to is output
            sending.set()
            time.sleep(0.1)
            closed_during_send.append(output.closed)

    with ThreadPoolExecutor(max_workers=1) as pool:
        send = pool.submit(send_slowly)
        assert sending.wait(1)
        supervisor.unwant()
        await settle(supervisor)
        send.result(timeout=1)
    assert closed_during_send == [False] and output.closed


async def test_a_send_after_the_output_is_unpublished_gets_none() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    supervisor.unwant()
    await settle(supervisor)
    with supervisor.sending() as sending_to:
        assert sending_to is None
    assert device.opened[0].closed


async def test_an_open_unwanted_and_wanted_again_is_not_published() -> None:
    # Its result belongs to a wish that was withdrawn: a new open starts.
    device = FakeDevice()
    device.gate = asyncio.Event()
    supervisor = make_supervisor(device)
    supervisor.want()
    await device.open_started.wait()
    supervisor.unwant()
    supervisor.want()
    device.gate.set()
    await wait_for_opens(device, 2)
    await settle(supervisor)
    assert device.opened[0].closed
    assert supervisor.output is device.opened[1]


async def test_a_stale_open_that_fails_is_not_counted(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = FakeDevice()
    device.gate = asyncio.Event()
    device.open_errors = [OutputNotReady("gave up")]
    retries = RecordedRetries()
    supervisor = make_supervisor(device, retries=retries)
    with caplog.at_level(logging.DEBUG, logger="ledfx.devices.output_supervisor"):
        supervisor.want()
        await device.open_started.wait()
        supervisor.config_changed()
        device.gate.set()
        await wait_for_opens(device, 2)
        await settle(supervisor)
    # No warning, and the next open started at once, not after a delay.
    assert not [
        record for record in caplog.records if record.levelno >= logging.WARNING
    ]
    assert retries.delays == []
    assert supervisor.output is device.opened[0] and supervisor.online


async def test_a_lookup_leaves_a_published_output_online() -> None:
    # The frames the output sends say whether the device answers.
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    supervisor.report_lookup(found=False)
    await settle(supervisor)
    assert supervisor.online


async def test_a_failed_lookup_shows_an_unopened_device_offline_until_one_succeeds() -> (
    None
):
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.report_lookup(found=False)
    await settle(supervisor)
    assert not supervisor.online
    supervisor.report_lookup(found=True)
    await settle(supervisor)
    assert supervisor.online
    # The same while the device is wanted and its open is still in flight:
    # nothing is published yet, so the lookups are the news of the device.
    device.gate = asyncio.Event()
    supervisor.want()
    await device.open_started.wait()
    supervisor.report_lookup(found=False)
    assert not supervisor.online
    supervisor.report_lookup(found=True)
    assert supervisor.online
    device.gate.set()
    await settle(supervisor)
    assert supervisor.output is device.opened[0]


async def test_a_good_lookup_clears_only_an_offline_a_lookup_set() -> None:
    device = FakeDevice()
    device.open_errors = [OutputNotReady("refused")]
    # Held, so the retry cannot open before the checks below.
    supervisor = make_supervisor(device, retries=HeldRetries())
    supervisor.want()
    await settle(supervisor)
    assert not supervisor.online
    # The address resolves, but the device still refuses: offline stays.
    supervisor.report_lookup(found=True)
    await settle(supervisor)
    assert not supervisor.online
    # Before the open is retried, a lookup fails and then succeeds: the
    # device was already offline because its open failed, and nothing
    # since says it answers.
    supervisor.report_lookup(found=False)
    supervisor.report_lookup(found=True)
    assert not supervisor.online


async def test_no_send_starts_once_output_is_no_longer_wanted() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    assert supervisor.output is device.opened[0]
    # Before the loop runs the close, a send is already refused.
    supervisor.unwant()
    with supervisor.sending() as output:
        assert output is None
    assert supervisor.output is None
    await settle(supervisor)


async def test_a_good_lookup_clears_an_offline_a_failed_lookup_set() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.report_lookup(found=False)
    await settle(supervisor)
    assert not supervisor.online
    supervisor.report_lookup(found=True)
    assert supervisor.online


async def test_an_output_lost_soon_after_it_counted_healthy_is_not_warned_again(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A connection that drops a little after the healthy time, every time,
    # is one run of failures, not a new one each time.
    device = FakeDevice()
    supervisor = make_supervisor(device, healthy_after=0.05)
    with caplog.at_level(logging.DEBUG, logger="ledfx.devices.output_supervisor"):
        supervisor.want()
        for opens in range(1, 4):
            await wait_for_opens(device, opens)
            await settle(supervisor)
            await asyncio.sleep(0.1)  # longer than healthy_after
            supervisor.report_lost(device.opened[-1], "connection reset")
        await wait_for_opens(device, 4)
    losses = [record.levelno for record in caplog.records if "lost" in record.message]
    assert losses == [logging.WARNING, logging.DEBUG, logging.DEBUG]


async def test_an_output_that_connects_first_is_prepared_once_published() -> None:
    device = FakeDevice()
    device.prepare_after_publishing = True
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    assert supervisor.output is device.opened[0]
    assert len(device.prepare_times) == 1
    assert supervisor.online


@pytest.mark.parametrize("change", ["new settings", "lost"])
async def test_an_offline_device_reopened_without_asking_it_stays_offline(
    change: str,
) -> None:
    # A WLED that does not answer, given new settings or reopened after a
    # loss: its new output connects without asking the device, and a UDP
    # frame goes through to a device that is off. It is online once the
    # prepare finds that it answers.
    device = FakeDevice()
    device.prepare_after_publishing = True
    device.prepare_errors = [OutputNotReady("off", told="It does not answer")]
    retries = HeldRetries()
    supervisor = make_supervisor(device, retries=retries)
    supervisor.want()
    await wait_for_prepares(device, 1)
    await settle(supervisor)
    assert reason_of(supervisor) == "It does not answer"
    device.prepare_gate = asyncio.Event()
    if change == "new settings":
        supervisor.config_changed()
    else:
        supervisor.report_lost(device.opened[0], "gone")
        await settle(supervisor)
        retries.release()
    await wait_for_opens(device, 2)
    await wait_for_prepares(device, 2)
    await settle(supervisor)
    with supervisor.sending() as output:
        assert output is device.opened[1]
    assert not supervisor.online
    device.prepare_gate.set()
    await settle(supervisor)
    assert supervisor.online


async def test_an_output_that_prepared_first_is_not_prepared_again() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    assert supervisor.output is device.opened[0]
    assert device.prepare_times == []


async def test_a_failing_background_prepare_backs_off_and_warns_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = FakeDevice()
    device.prepare_after_publishing = True
    device.prepare_errors = [OutputNotReady("no answer")] * 3
    retries = RecordedRetries()
    supervisor = make_supervisor(device, retries=retries)
    with caplog.at_level(logging.DEBUG):
        supervisor.want()
        await wait_for_prepares(device, 4)
        await settle(supervisor)
    # Waited through the injected scheduler, as a failed open's retry is.
    assert retries.delays == list(FAST_RETRIES)
    warnings = [
        record for record in caplog.records if record.levelno == logging.WARNING
    ]
    assert [record.getMessage() for record in warnings] == [
        "Device fake: preparing it failed: no answer"
    ]
    # The output stayed published throughout. The device showed offline
    # from the first failure, and online again once a prepare succeeded.
    assert supervisor.output is device.opened[0] and len(device.opened) == 1
    assert supervisor.online and device.announcements == 3


async def test_a_bug_in_the_background_prepare_is_logged_with_its_traceback_and_retried(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = FakeDevice()
    device.prepare_after_publishing = True
    device.prepare_errors = [TypeError("list indices must be integers")]
    supervisor = make_supervisor(device)
    with caplog.at_level(logging.WARNING):
        supervisor.want()
        await wait_for_prepares(device, 2)
        await settle(supervisor)
    [record] = caplog.records
    assert record.exc_info and record.exc_info[0] is TypeError
    assert supervisor.output is device.opened[0] and supervisor.online


@pytest.mark.parametrize("change", ["unwant", "lost", "shutdown"])
async def test_the_background_prepare_stops_with_its_output(change: str) -> None:
    device = FakeDevice()
    device.prepare_after_publishing = True
    device.prepare_errors = [OutputNotReady("no answer")]
    # A backoff no test waits out.
    supervisor = make_supervisor(device, retry_delays=(60.0,))
    supervisor.want()
    await wait_for_prepares(device, 1)
    await settle(supervisor)
    if change == "unwant":
        supervisor.unwant()
    elif change == "lost":
        device.open_errors = [OutputNotReady("gone")] * 5
        supervisor.report_lost(device.opened[0], "gone")
    else:
        await supervisor.shutdown(1)
    await settle(supervisor)
    assert device.opened[0].closed
    # Nothing is left waiting out the backoff to prepare again; a lost
    # output only waits to reopen.
    assert other_tasks() == set()
    assert len(device.prepare_times) == 1


async def test_a_background_prepare_in_flight_is_cancelled_when_unwanted() -> None:
    device = FakeDevice()
    device.prepare_after_publishing = True
    device.prepare_gate = asyncio.Event()
    supervisor = make_supervisor(device)
    supervisor.want()
    await wait_for_prepares(device, 1)
    supervisor.unwant()
    await settle(supervisor)
    assert device.prepares_cancelled == 1
    assert device.opened[0].closed
    assert other_tasks() == set()


def warnings_in(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING
    ]


async def test_a_failed_send_after_a_failed_background_prepare_is_not_warned_again(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A powered-off device: its probe fails first, then its sends.
    device = FakeDevice()
    device.prepare_after_publishing = True
    device.prepare_errors = [OutputNotReady("no answer")]
    supervisor = make_supervisor(device, retry_delays=(60.0,))
    with caplog.at_level(logging.WARNING):
        supervisor.want()
        await wait_for_prepares(device, 1)
        await settle(supervisor)
        supervisor.report_unreachable("host unreachable")
        await settle(supervisor)
    assert warnings_in(caplog) == ["Device fake: preparing it failed: no answer"]
    assert not supervisor.online
    await supervisor.shutdown(1)


async def test_a_failed_background_prepare_after_a_failed_send_is_not_warned_again(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = FakeDevice()
    device.prepare_after_publishing = True
    device.prepare_gate = asyncio.Event()
    device.prepare_errors = [OutputNotReady("no answer")]
    supervisor = make_supervisor(device, retry_delays=(60.0,))
    with caplog.at_level(logging.WARNING):
        supervisor.want()
        await wait_for_prepares(device, 1)
        supervisor.report_unreachable("host unreachable")
        device.prepare_gate.set()
        await settle(supervisor)
    assert warnings_in(caplog) == ["Device fake: cannot send: host unreachable"]
    await supervisor.shutdown(1)


async def test_a_background_prepare_that_keeps_failing_is_warned_once_across_re_wants(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = FakeDevice()
    device.prepare_after_publishing = True
    device.prepare_errors = [OutputNotReady("no answer")] * 3
    supervisor = make_supervisor(device, retry_delays=(60.0,))
    with caplog.at_level(logging.WARNING):
        for wanted_times in range(1, 4):
            supervisor.want()
            await wait_for_prepares(device, wanted_times)
            await settle(supervisor)
            supervisor.unwant()
            await settle(supervisor)
    assert warnings_in(caplog) == ["Device fake: preparing it failed: no answer"]


async def test_trouble_after_a_quiet_spell_is_warned_about_again(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device, run_continues=0.05)
    supervisor.want()
    await settle(supervisor)
    with caplog.at_level(logging.WARNING):
        supervisor.report_unreachable("first")
        supervisor.report_reachable()
        supervisor.report_unreachable("within the spell")
        supervisor.report_reachable()
        await asyncio.sleep(0.06)
        supervisor.report_unreachable("after it")
        await settle(supervisor)
    assert warnings_in(caplog) == [
        "Device fake: cannot send: first",
        "Device fake: cannot send: after it",
    ]


async def lose_and_reopen(
    device: FakeDevice, supervisor: OutputSupervisor[FakeOutput]
) -> FakeOutput:
    """Open an output, report it lost, and wait for its replacement."""
    supervisor.want()
    await wait_for_opens(device, 1)
    await settle(supervisor)
    supervisor.report_lost(device.opened[-1], "every send failed")
    await wait_for_opens(device, 2)
    await settle(supervisor)
    return device.opened[-1]


async def test_a_reopen_after_a_loss_is_online_once_a_frame_goes_through() -> None:
    # A device still out of reach fails the first send on its new output:
    # shown online at the reopen, it would go online and offline again on
    # every reopen.
    device = FakeDevice()
    supervisor = make_supervisor(device)
    reopened = await lose_and_reopen(device, supervisor)
    announced_before_any_send = device.announcements
    assert supervisor.output is reopened and not supervisor.online
    with supervisor.sending() as output:
        assert output is reopened
    assert supervisor.online
    await asyncio.sleep(0)
    assert device.announcements == announced_before_any_send + 1


async def test_a_dropped_frame_does_not_show_a_reopen_online() -> None:
    # An output drops a frame rendered for an earlier pixel count: nothing
    # went through it, so nothing says the device answers yet.
    device = FakeDevice()
    supervisor = make_supervisor(device)
    await lose_and_reopen(device, supervisor)
    with supervisor.sending():
        raise FrameDropped("rendered for 2 pixels")
    assert not supervisor.online
    with supervisor.sending():
        pass
    assert supervisor.online


async def test_a_reopen_after_a_loss_announces_going_offline() -> None:
    # Unwanted after the loss, the device was shown online again by a
    # lookup; wanted again, its new output is published offline, and that
    # change is announced like any other.
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    device.open_errors = [OutputNotReady("gone")]
    supervisor.report_lost(device.opened[0], "every send failed")
    supervisor.unwant()
    await settle(supervisor)
    supervisor.report_lookup(found=True)
    await settle(supervisor)
    assert supervisor.online
    announced = device.announcements

    device.open_errors = []
    supervisor.want()
    await settle(supervisor)
    assert supervisor.output is device.opened[1] and not supervisor.online
    assert device.announcements == announced + 1


async def test_a_failing_probe_keeps_the_device_offline_while_sends_succeed() -> None:
    device = FakeDevice()
    device.prepare_after_publishing = True
    device.prepare_errors = [OutputNotReady("no answer")]
    supervisor = make_supervisor(device, retry_delays=(60.0,))
    supervisor.want()
    await wait_for_prepares(device, 1)
    await settle(supervisor)
    assert not supervisor.online
    # The sends had failed, and take frames again: the probe still finds
    # the device unreachable.
    supervisor.report_unreachable("host unreachable")
    supervisor.report_reachable()
    await settle(supervisor)
    assert not supervisor.online


async def test_failing_sends_keep_the_device_offline_when_the_probe_answers() -> None:
    device = FakeDevice()
    device.prepare_after_publishing = True
    device.prepare_errors = [OutputNotReady("no answer")]
    device.prepare_gate = asyncio.Event()
    supervisor = make_supervisor(device, retry_delays=(0.05,))
    supervisor.want()
    await wait_for_prepares(device, 1)
    supervisor.report_unreachable("host unreachable")
    device.prepare_gate.set()
    # The first prepare fails, the retry answers.
    await wait_for_prepares(device, 2)
    await settle(supervisor)
    assert not supervisor.online
    supervisor.report_reachable()
    await settle(supervisor)
    assert supervisor.online


async def test_a_reopen_after_a_loss_stays_offline_while_its_sends_fail() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    await lose_and_reopen(device, supervisor)
    announced_before_any_send = device.announcements
    with supervisor.sending():
        # A connectionless output reports its own failed send.
        supervisor.report_unreachable("network is unreachable")
    assert not supervisor.online
    await asyncio.sleep(0)
    # Told once, for the new reason: it did not go online in between.
    assert device.announcements == announced_before_any_send + 1


async def wait_for_probes(device: FakeDevice, count: int) -> None:
    """Wait until the supervisor has probed behind the output count
    times."""
    async with asyncio.timeout(3):
        while len(device.probe_times) < count:
            await asyncio.sleep(0.005)


async def test_a_device_with_a_probe_period_is_probed_while_published() -> None:
    device = FakeDevice()
    device.probe_period_s = 60.0
    # The periods are waited through the scheduler, held here: the test
    # lets each one pass.
    periods = HeldRetries()
    supervisor = make_supervisor(device, retries=periods)
    supervisor.want()
    await wait_for_prepares(device, 1)
    await settle(supervisor)
    # Not probed before the first period: the first round only prepares,
    # which a device already prepared skips.
    assert device.probe_times == []
    assert periods.delays == [60.0]
    for probes in (1, 2):
        periods.release()
        await wait_for_probes(device, probes)
    assert periods.delays == [60.0, 60.0, 60.0]
    assert supervisor.output is device.opened[0] and supervisor.online

    supervisor.unwant()
    await settle(supervisor)
    # The period being waited was cancelled with the probing.
    periods.release()
    await asyncio.sleep(0)
    assert len(device.probe_times) == 2
    assert other_tasks() == set()


async def test_a_failed_probe_shows_the_device_offline_until_one_answers(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = FakeDevice()
    device.probe_period_s = 0.05
    device.probe_errors = [OutputNotReady("no answer")]
    supervisor = make_supervisor(device)
    with caplog.at_level(logging.WARNING):
        supervisor.want()
        await wait_for_prepares(device, 1)
        # Holds the prepare that follows the failed probe.
        device.prepare_gate = asyncio.Event()
        await wait_for_prepares(device, 2)
        assert not supervisor.online
        device.prepare_gate.set()
        await asyncio.sleep(0.01)
    assert supervisor.online
    assert supervisor.output is device.opened[0] and len(device.opened) == 1
    assert [record.getMessage() for record in caplog.records] == [
        "Device fake: preparing it failed: no answer"
    ]
    await supervisor.shutdown(1)


async def test_a_reopen_after_a_loss_is_online_once_the_probe_answers() -> None:
    # A WLED that answered until the loss: still prepared, its reopen
    # connects without asking it, and a UDP frame goes through to a device
    # that is off. Its probe says whether it answers.
    device = FakeDevice()
    device.probe_period_s = 60.0
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    assert supervisor.online
    device.probe_gate = asyncio.Event()
    supervisor.report_lost(device.opened[0], "every send failed")
    await wait_for_opens(device, 2)
    await wait_for_probes(device, 1)
    await settle(supervisor)
    with supervisor.sending() as output:
        assert output is device.opened[1]
    assert not supervisor.online
    device.probe_gate.set()
    await settle(supervisor)
    assert supervisor.online


async def test_a_reopen_after_a_loss_is_probed_at_once() -> None:
    device = FakeDevice()
    device.probe_period_s = 60.0
    supervisor = make_supervisor(device)
    await lose_and_reopen(device, supervisor)
    await wait_for_probes(device, 1)
    reopened_at = device.open_times[-1]
    assert device.probe_times[0] - reopened_at < 1.0
    assert len(device.probe_times) == 1
    await supervisor.shutdown(1)


async def test_a_device_without_a_probe_period_is_not_probed_after_a_loss() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    await lose_and_reopen(device, supervisor)
    assert device.probe_times == [] and device.prepare_times == []
    assert other_tasks() == set()


# What a library's error can hold, and a person must never be shown.
SECRET_ERROR = "GET http://192.0.2.9/api/secret-token/state failed"


def reason_of(supervisor: OutputSupervisor[FakeOutput]) -> str:
    """Why the device is offline, checked to hold no error's text."""
    trouble = supervisor.trouble
    assert trouble is not None and not supervisor.online
    assert "secret-token" not in trouble.reason and "192.0.2.9" not in trouble.reason
    return trouble.reason


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (OutputNotReady(SECRET_ERROR), "No answer from 192.0.2.1."),
        (OutputUnsupported(SECRET_ERROR), "The device can't work with these settings."),
        (RuntimeError(SECRET_ERROR), "LedFx could not connect to 192.0.2.1."),
        (
            OutputNotReady(SECRET_ERROR, told="Press the button on the bridge"),
            "Press the button on the bridge",
        ),
        (
            OutputUnsupported(SECRET_ERROR, told="No serial port is chosen."),
            "No serial port is chosen.",
        ),
    ],
)
async def test_a_failed_open_says_why(error: Exception, reason: str) -> None:
    device = FakeDevice()
    device.open_errors = [error]
    supervisor = make_supervisor(device, retry_delays=(60.0,))
    assert supervisor.trouble is None
    supervisor.want()
    await settle(supervisor)
    assert reason_of(supervisor) == reason
    supervisor.config_changed()
    await settle(supervisor)
    assert supervisor.online and supervisor.trouble is None


async def test_a_device_without_an_address_has_a_reason_too() -> None:
    device = FakeDevice()
    device.address = None
    device.open_errors = [OutputNotReady(SECRET_ERROR)]
    supervisor = make_supervisor(device, retry_delays=(60.0,))
    supervisor.want()
    await settle(supervisor)
    assert reason_of(supervisor) == "No answer from the device."


async def test_a_lost_output_says_why_until_a_frame_goes_through() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    supervisor.report_lost(device.opened[0], SECRET_ERROR)
    lost = supervisor.trouble
    assert reason_of(supervisor) == "The connection to 192.0.2.1 was lost."
    await wait_for_opens(device, 2)
    await settle(supervisor)
    # Reopened, but nothing says yet that the device answers.
    assert supervisor.trouble == lost
    with supervisor.sending():
        pass
    assert supervisor.trouble is None


async def test_a_failed_send_and_a_failed_lookup_say_why() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.report_lookup(found=False)
    assert reason_of(supervisor) == "No answer from 192.0.2.1."
    supervisor.report_lookup(found=False, told="Its address could not be found")
    assert reason_of(supervisor) == "Its address could not be found"
    supervisor.report_lookup(found=True)
    assert supervisor.trouble is None
    supervisor.want()
    await settle(supervisor)
    supervisor.report_unreachable(SECRET_ERROR)
    assert reason_of(supervisor) == "No answer from 192.0.2.1."
    supervisor.report_reachable()
    assert supervisor.trouble is None


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (OutputNotReady(SECRET_ERROR), "No answer from 192.0.2.1."),
        (RuntimeError(SECRET_ERROR), "LedFx could not connect to 192.0.2.1."),
    ],
)
async def test_a_failed_background_prepare_says_why(
    error: Exception, reason: str
) -> None:
    device = FakeDevice()
    device.prepare_after_publishing = True
    device.prepare_errors = [error]
    supervisor = make_supervisor(device, retry_delays=(60.0,))
    supervisor.want()
    await wait_for_prepares(device, 1)
    await settle(supervisor)
    assert reason_of(supervisor) == reason


async def test_when_one_check_recovers_the_reason_of_the_other_shows() -> None:
    device = FakeDevice()
    device.prepare_after_publishing = True
    device.prepare_errors = [OutputNotReady("401", told="It wants a new token")]
    supervisor = make_supervisor(device, retry_delays=(60.0,))
    supervisor.want()
    await wait_for_prepares(device, 1)
    await settle(supervisor)
    probe_failed = supervisor.trouble
    assert probe_failed is not None
    supervisor.report_unreachable("host unreachable")
    assert reason_of(supervisor) == "No answer from 192.0.2.1."
    supervisor.report_reachable()
    assert supervisor.trouble == probe_failed


async def test_a_retry_that_fails_keeps_the_time_and_takes_the_latest_reason() -> None:
    device = FakeDevice()
    device.open_errors = [OutputNotReady("off"), OutputNotReady("x", told="Busy")]
    supervisor = make_supervisor(device, retry_delays=(0.01, 60.0))
    supervisor.want()
    await wait_for_opens(device, 1)
    first = supervisor.trouble
    await wait_for_opens(device, 2)
    await settle(supervisor)
    latest = supervisor.trouble
    assert first is not None and latest is not None
    assert latest.reason == "Busy" and latest.since == first.since


async def test_a_failure_with_new_settings_starts_a_new_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Otherwise the new address would seem to have failed since before it
    was set."""
    clock = HandClock()
    set_wall_clock(monkeypatch, "ledfx.trouble", clock)
    device = FakeDevice()
    device.open_errors = [OutputNotReady("off"), OutputNotReady("off")]
    supervisor = make_supervisor(device, retry_delays=(60.0,))
    supervisor.want()
    await settle(supervisor)
    before = supervisor.trouble
    device.address = "192.0.2.2"
    clock.now += 1
    supervisor.config_changed()
    await settle(supervisor)
    after = supervisor.trouble
    assert before is not None and after is not None
    assert after.reason == "No answer from 192.0.2.2." and after.since > before.since


async def test_a_new_reason_is_announced_once_while_the_device_stays_offline() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)

    async def announced_by_a_failed_lookup(told: str) -> int:
        before = device.announcements
        supervisor.report_lookup(found=False, told=told)
        await asyncio.sleep(0)
        return device.announcements - before

    assert await announced_by_a_failed_lookup("No such name") == 1
    assert await announced_by_a_failed_lookup("No such name") == 0
    assert await announced_by_a_failed_lookup("No network") == 1

    supervisor.want()
    await settle(supervisor)
    before = device.announcements
    for _ in range(3):
        supervisor.report_unreachable("network is unreachable")
    await asyncio.sleep(0)
    assert device.announcements == before + 1


async def test_a_peer_that_never_answers_keeps_one_reason_over_every_reopen() -> None:
    # Its sends fail until the output is lost, and again on the next one.
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    supervisor.report_unreachable("network is unreachable")
    await asyncio.sleep(0)
    unanswered = supervisor.trouble
    assert reason_of(supervisor) == "No answer from 192.0.2.1."
    before = device.announcements
    supervisor.report_lost(device.opened[0], "every send failed for 10 s")
    await wait_for_opens(device, 2)
    await settle(supervisor)
    assert supervisor.trouble == unanswered
    supervisor.report_unreachable("network is unreachable")
    await asyncio.sleep(0)
    assert supervisor.trouble == unanswered
    assert device.announcements == before


async def test_a_loss_with_its_own_reason_is_announced_while_offline() -> None:
    device = FakeDevice()
    supervisor = make_supervisor(device)
    supervisor.want()
    await settle(supervisor)
    supervisor.report_unreachable("network is unreachable")
    await asyncio.sleep(0)
    before = device.announcements
    supervisor.report_lost(device.opened[0], "refused", told="It wants a new token")
    await asyncio.sleep(0)
    assert reason_of(supervisor) == "It wants a new token"
    assert device.announcements == before + 1


async def test_a_reopen_that_changes_the_reason_is_announced() -> None:
    device = FakeDevice()
    retries = HeldRetries()
    supervisor = make_supervisor(device, retries=retries)
    supervisor.want()
    await settle(supervisor)
    supervisor.report_lost(device.opened[0], "reset")
    await settle(supervisor)
    device.open_errors = [OutputNotReady("off", told="It is starting")]
    retries.release()
    await settle(supervisor)
    assert reason_of(supervisor) == "It is starting"
    before = device.announcements
    retries.release()
    await settle(supervisor)
    # Open again, but no frame went through yet.
    assert reason_of(supervisor) == "The connection to 192.0.2.1 was lost."
    assert device.announcements == before + 1


async def test_an_open_that_fails_again_for_the_same_reason_is_not_announced() -> None:
    device = FakeDevice()
    device.open_errors = [OutputNotReady("off", told="It is starting")] * 3
    retries = HeldRetries()
    supervisor = make_supervisor(device, retries=retries)
    before = device.announcements
    supervisor.want()
    await settle(supervisor)
    assert reason_of(supervisor) == "It is starting"
    assert device.announcements == before + 1
    for _ in range(2):
        retries.release()
        await settle(supervisor)
    assert len(device.open_errors) == 0
    assert device.announcements == before + 1


async def test_an_open_that_fails_for_a_new_reason_is_announced_once() -> None:
    device = FakeDevice()
    device.open_errors = [
        OutputNotReady("off", told="It is starting"),
        OutputNotReady("off", told="It is starting"),
        OutputNotReady("off", told="It is busy"),
        OutputNotReady("off", told="It is busy"),
    ]
    retries = HeldRetries()
    supervisor = make_supervisor(device, retries=retries)
    before = device.announcements
    supervisor.want()
    await settle(supervisor)
    first = supervisor.trouble
    assert first is not None
    counts = [device.announcements - before]
    for _ in range(3):
        retries.release()
        await settle(supervisor)
        counts.append(device.announcements - before)
    assert reason_of(supervisor) == "It is busy"
    assert supervisor.trouble is not None
    assert supervisor.trouble.since == first.since
    assert counts == [1, 1, 2, 2]


async def test_the_first_frame_after_a_loss_keeps_a_reason_found_meanwhile() -> None:
    # The probe of the reopened output finds the device offline before a
    # frame goes through: that frame changes nothing to announce.
    device = FakeDevice()
    device.probe_period_s = 60.0
    device.probe_errors = [OutputNotReady("off", told="It is starting")]
    supervisor = make_supervisor(device)
    await lose_and_reopen(device, supervisor)
    await wait_for_probes(device, 1)
    await settle(supervisor)
    trouble = supervisor.trouble
    assert reason_of(supervisor) == "It is starting"
    before = device.announcements
    with supervisor.sending():
        pass
    await asyncio.sleep(0)
    assert supervisor.trouble == trouble
    assert device.announcements == before


async def test_the_first_frame_after_a_loss_as_the_settings_change_is_announced() -> (
    None
):
    # The frame went through for the earlier settings: the device is still
    # offline, now with the new settings, so its trouble starts again.
    device = FakeDevice()
    device.probe_period_s = 60.0
    device.probe_errors = [OutputNotReady("off", told="It is starting")]
    supervisor = make_supervisor(device)
    await lose_and_reopen(device, supervisor)
    await wait_for_probes(device, 1)
    await settle(supervisor)
    trouble = supervisor.trouble
    assert trouble is not None
    # Windows' clock can move in 15.6 ms steps.
    while datetime.now(UTC) <= trouble.since:
        await asyncio.sleep(0.001)
    before = device.announcements
    with supervisor.sending():
        supervisor.config_changed()
    await asyncio.sleep(0)
    assert supervisor.trouble is not None
    assert supervisor.trouble.reason == "It is starting"
    assert supervisor.trouble.since > trouble.since
    assert device.announcements == before + 1


async def test_a_device_switched_off_keeps_its_trouble() -> None:
    device = FakeDevice()
    device.open_errors = [OutputNotReady("off")]
    supervisor = make_supervisor(device, retry_delays=(60.0,))
    supervisor.want()
    await settle(supervisor)
    trouble = supervisor.trouble
    supervisor.unwant()
    await settle(supervisor)
    assert trouble is not None and supervisor.trouble == trouble
    assert not supervisor.online
