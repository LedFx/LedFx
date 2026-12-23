"""A device that forgets its session (its power was cut, or something else
took it over) takes frames and shows none of them. SessionWatch notices, and
the output is opened again."""

import asyncio
import logging
import threading
import time
from collections.abc import AsyncGenerator, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AsyncExitStack, asynccontextmanager
from unittest.mock import patch

import numpy as np
import pytest
import xled
from typing_extensions import override

from ledfx.devices import Device
from ledfx.devices.govee import Govee
from ledfx.devices.nanoleaf import NanoleafDevice
from ledfx.devices.output_supervisor import OutputT
from ledfx.devices.session_watch import SessionAnswer, SessionWatch
from ledfx.devices.twinkly import TwinklyDevice
from ledfx.devices.twinkly_squares import (
    TwinklySquaresDevice,
    ask_for_real_time,
    controller,
    start_real_time,
)
from tests.test_govee_lifecycle import (
    STREAMING_ON,
    FakeGoveeSocket,
    FakeSockets,
    govee,
    govee_sockets,
)
from tests.test_utilities.device_context import device_context, device_context_parts
from tests.test_utilities.device_output import (
    settle,
    udp_receiver,
    use_fast_retries,
)
from tests.test_utilities.fake_nanoleaf import (
    EXTERNAL_CONTROL,
    TOKEN,
    CaptureNanoleafSenders,
    FakeNanoleaf,
    running_nanoleaf,
)
from tests.test_utilities.fake_twinkly import FakeTwinkly, FakeUDPClients

STREAMS = SessionAnswer.STREAMS
FORGOT = SessionAnswer.FORGOT
SILENT = SessionAnswer.NO_ANSWER
STOPPED = SessionAnswer.STOPPED
MAY_STREAM = SessionAnswer.MAY_STREAM
GIVEN_AWAY = SessionAnswer.GIVEN_AWAY
UNCLEAR = SessionAnswer.UNCLEAR
# Seconds between two questions. Several frames go out in that time, also
# on Windows, which can sleep in steps of 16 ms: none would look like a
# paused LedFx.
FAST_CHECKS_S = 0.08
# Seconds a test waits to see that nothing happens: many checks.
MANY_CHECKS_S = 0.6
# The same for a ScriptedDevice, which has a new frame whenever it is asked.
SCRIPTED_CHECKS_S = 0.005
MANY_SCRIPTED_CHECKS_S = 0.1


@pytest.fixture(autouse=True)
def fast_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ask, and retry, several times a second."""
    monkeypatch.setattr("ledfx.devices.session_watch.CHECK_PERIOD_S", FAST_CHECKS_S)
    monkeypatch.setattr("ledfx.devices.session_watch.ASK_AGAIN_S", FAST_CHECKS_S)
    use_fast_retries(monkeypatch)


@pytest.fixture(autouse=True)
def log_every_step(caplog: pytest.LogCaptureFixture) -> None:
    """So that a failure shows each request and retry: a retry that fails is
    logged at debug only."""
    caplog.set_level(logging.DEBUG)


async def wait_until(condition: Callable[[], bool]) -> None:
    # Long, for a slow machine: to open a Twinkly again took 5 seconds on
    # Windows with Python 3.11 on CI.
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.005)


@asynccontextmanager
async def streaming(device: Device[OutputT]) -> AsyncGenerator[None, None]:
    """Send device frames, as a virtual that runs does."""

    async def send_frames() -> None:
        while True:
            device.flush(np.full((device.pixel_count, 3), 9, dtype=np.uint8))
            await asyncio.sleep(0.005)

    frames = asyncio.create_task(send_frames())
    try:
        yield
    finally:
        frames.cancel()


class ScriptedDevice:
    """Answers a SessionWatch as told: the last answer repeats."""

    def __init__(self, *answers: SessionAnswer) -> None:
        self.answers = list(answers)
        self.asked = 0
        self.frames = 0
        self.sends_frames = True
        self.sends_fail = False
        self.forgotten = 0

    async def ask(self) -> SessionAnswer:
        self.asked += 1
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    def frames_sent(self) -> int:
        self.frames += self.sends_frames
        return self.frames

    def report(self) -> None:
        self.forgotten += 1


@asynccontextmanager
async def watching(
    device: ScriptedDevice, *, check_period_s: float = SCRIPTED_CHECKS_S
) -> AsyncGenerator[None, None]:
    with (
        patch("ledfx.devices.session_watch.CHECK_PERIOD_S", check_period_s),
        patch("ledfx.devices.session_watch.ASK_AGAIN_S", SCRIPTED_CHECKS_S),
    ):
        watch = SessionWatch(
            asyncio.get_running_loop(),
            "lamp",
            device.ask,
            device.frames_sent,
            device.report,
            unanswered_when_away=2,
            sends_fail=lambda: device.sends_fail,
        )
        try:
            yield
        finally:
            await watch.stop()


@pytest.mark.parametrize(
    "answers",
    [
        pytest.param([STREAMS, FORGOT], id="it says so"),
        pytest.param([STREAMS, SILENT, SILENT, STOPPED], id="it stopped while away"),
        pytest.param([MAY_STREAM, SILENT, SILENT, MAY_STREAM], id="it cannot tell"),
        pytest.param([SILENT, SILENT, STOPPED], id="away from the start"),
        pytest.param([SILENT, SILENT, UNCLEAR, STOPPED], id="unclear at first"),
        pytest.param(
            [STREAMS, STOPPED, STREAMS, SILENT, SILENT, STOPPED],
            id="another app gave it back",
        ),
    ],
)
async def test_a_forgotten_session_is_reported_once(
    answers: list[SessionAnswer],
) -> None:
    device = ScriptedDevice(*answers)
    async with watching(device):
        await wait_until(lambda: device.forgotten > 0)
        await asyncio.sleep(MANY_SCRIPTED_CHECKS_S)
    assert device.forgotten == 1


@pytest.mark.parametrize(
    "answers",
    [
        pytest.param([STREAMS], id="it streams"),
        pytest.param([STREAMS, SILENT, SILENT, SILENT, STREAMS], id="only away"),
        pytest.param([STREAMS, STOPPED], id="another app has it"),
        pytest.param([STREAMS, SILENT, STOPPED], id="one answer lost"),
        pytest.param([STREAMS, STOPPED, SILENT, SILENT, STOPPED], id="had it, away"),
        pytest.param([STREAMS, STOPPED, SILENT, SILENT, FORGOT], id="had it, power"),
        pytest.param([STREAMS, SILENT, SILENT, GIVEN_AWAY], id="turned off while away"),
        pytest.param(
            [MAY_STREAM, GIVEN_AWAY, SILENT, SILENT, MAY_STREAM], id="was turned off"
        ),
        pytest.param([SILENT, SILENT, UNCLEAR], id="away, then unclear"),
        pytest.param([SILENT, UNCLEAR, SILENT, STOPPED], id="lost, unclear, lost"),
        pytest.param(
            [STOPPED, UNCLEAR, SILENT, SILENT, STOPPED], id="had it, then unclear"
        ),
        pytest.param([SILENT], id="it never answers"),
        pytest.param([MAY_STREAM], id="it never says that it streams"),
    ],
)
async def test_a_session_that_may_still_run_is_left_alone(
    answers: list[SessionAnswer],
) -> None:
    device = ScriptedDevice(*answers)
    async with watching(device):
        await wait_until(lambda: device.asked > len(answers) + 5)
    assert device.forgotten == 0


async def test_a_device_that_gets_no_frames_is_not_asked() -> None:
    """LedFx is paused: a Twinkly goes back to its own effects, and opening
    its output again would only have it do so once more."""
    device = ScriptedDevice(STREAMS)
    async with watching(device):
        await wait_until(lambda: device.asked > 0)
        device.sends_frames = False
        await asyncio.sleep(MANY_SCRIPTED_CHECKS_S)
        asked = device.asked
        device.answers = [STOPPED]
        await asyncio.sleep(MANY_SCRIPTED_CHECKS_S)
        assert (device.asked, device.forgotten) == (asked, 0)
        device.sends_frames = True
        await wait_until(lambda: device.forgotten == 1)


async def test_a_pause_right_after_opening_is_a_pause() -> None:
    device = ScriptedDevice(STOPPED)
    device.sends_frames = False
    async with watching(device):
        await asyncio.sleep(MANY_SCRIPTED_CHECKS_S)
        assert device.asked == 0
        device.sends_frames = True
        await wait_until(lambda: device.forgotten == 1)


async def test_a_pause_is_remembered_after_an_unclear_answer() -> None:
    device = ScriptedDevice(UNCLEAR, STOPPED)
    device.sends_frames = False
    async with watching(device):
        await asyncio.sleep(MANY_SCRIPTED_CHECKS_S)
        device.sends_frames = True
        await wait_until(lambda: device.forgotten == 1)


async def test_frames_that_could_not_be_sent_are_a_pause() -> None:
    """A light that refuses them for good is not asked, and so not started
    again each time."""
    device = ScriptedDevice(STREAMS)
    async with watching(device):
        await wait_until(lambda: device.asked > 0)
        device.sends_fail = True
        await asyncio.sleep(MANY_SCRIPTED_CHECKS_S)
        asked = device.asked
        device.answers = [STOPPED]
        await asyncio.sleep(MANY_SCRIPTED_CHECKS_S)
        assert (device.asked, device.forgotten) == (asked, 0)
        device.sends_fail = False
        await wait_until(lambda: device.forgotten == 1)


async def test_a_pause_that_begins_between_two_questions_is_a_pause() -> None:
    """Else a Twinkly is asked while it gets no frames, and one that left
    real-time mode for that seems to be taken over."""
    device = ScriptedDevice(STOPPED)
    device.sends_frames = False
    async with watching(device, check_period_s=0.3):
        await asyncio.sleep(0)
        device.frames += 1  # the last one before the pause
        await asyncio.sleep(0.4)
        assert device.asked == 0
        device.sends_frames = True
        await wait_until(lambda: device.forgotten == 1)


async def test_a_new_output_is_not_asked_before_a_whole_period() -> None:
    """So a device that says each time that it forgot is not opened again,
    with a login, every second."""
    device = ScriptedDevice(FORGOT)
    async with watching(device, check_period_s=60):
        await asyncio.sleep(MANY_SCRIPTED_CHECKS_S)
    assert (device.asked, device.forgotten) == (0, 0)


async def test_a_stopped_watch_asks_no_more() -> None:
    device = ScriptedDevice(STREAMS)
    async with watching(device):
        await wait_until(lambda: device.asked > 2)
    asked = device.asked
    await asyncio.sleep(MANY_SCRIPTED_CHECKS_S)
    assert device.asked == asked


@asynccontextmanager
async def running_panel(
    model: str = "NL29", effect_status: int = 200
) -> AsyncGenerator[tuple[FakeNanoleaf, NanoleafDevice], None]:
    """A panel that streams over UDP, and its device."""
    capture = CaptureNanoleafSenders()
    async with running_nanoleaf({"model": model}) as panel:
        panel.effect_status = effect_status
        config = NanoleafDevice.Config.model_validate(
            {
                "name": "panels",
                "ip_address": "127.0.0.1",
                "port": panel.port,
                "auth_token": TOKEN,
                "model": model,
                "pixel_layout": [{"panelId": 7}],
                "pixel_count": 1,
            }
        )
        device = NanoleafDevice(device_context(), config)
        with patch("ledfx.devices.nanoleaf.NanoleafSender", side_effect=capture.sender):
            device.activate()
            await settle(device)
            async with streaming(device):
                yield panel, device
            await device.async_shutdown()


@pytest.mark.parametrize("model", ["NL22", "NL29"])
async def test_a_nanoleaf_that_was_off_is_asked_for_external_control_again(
    model: str,
) -> None:
    async with running_panel(model) as (panel, device):
        await wait_until(lambda: panel.effect_reads > 1)
        assert len(panel.commands) == 1
        panel.selected_effect = "Northern Lights"
        await be_away(panel)
        await wait_until(lambda: len(panel.commands) == 2)
        assert panel.selected_effect == EXTERNAL_CONTROL
        await wait_until(lambda: device.online)


async def test_a_nanoleaf_that_tells_nothing_keeps_its_output() -> None:
    async with running_panel(effect_status=404) as (panel, _):
        panel.on_status = 404
        await wait_until(lambda: panel.effect_reads > 1)
        await be_away(panel)
        reads = panel.effect_reads
        await wait_until(lambda: panel.effect_reads > reads + 5)
        assert len(panel.commands) == 1


async def be_away(panel: FakeNanoleaf) -> None:
    """Leave a few questions without an answer, then answer as before."""
    status_before = panel.effect_status
    panel.effect_status = 503
    reads = panel.effect_reads
    await wait_until(lambda: panel.effect_reads > reads + 3)
    panel.effect_status = status_before


async def test_a_nanoleaf_keeps_an_effect_chosen_in_its_app() -> None:
    """Also when the network fails for a while after."""
    async with running_panel() as (panel, _):
        await wait_until(lambda: panel.effect_reads > 1)
        panel.selected_effect = "Northern Lights"
        reads = panel.effect_reads
        await wait_until(lambda: panel.effect_reads > reads + 5)
        await be_away(panel)
        reads = panel.effect_reads
        await wait_until(lambda: panel.effect_reads > reads + 5)
        assert len(panel.commands) == 1


async def test_a_nanoleaf_turned_off_while_the_network_failed_stays_off() -> None:
    async with running_panel() as (panel, _):
        await wait_until(lambda: panel.effect_reads > 1)
        panel.selected_effect = "Northern Lights"
        panel.is_on = False
        await be_away(panel)
        reads = panel.effect_reads
        await wait_until(lambda: panel.effect_reads > reads + 5)
        assert len(panel.commands) == 1


async def test_a_nanoleaf_keeps_an_effect_chosen_as_one_answer_was_lost() -> None:
    async with running_panel() as (panel, _):
        await wait_until(lambda: panel.effect_reads > 1)
        panel.effect_reads_to_miss = 1
        panel.selected_effect = "Northern Lights"
        reads = panel.effect_reads
        await wait_until(lambda: panel.effect_reads > reads + 5)
        assert len(panel.commands) == 1


async def test_a_nanoleaf_that_names_no_effect_keeps_its_output() -> None:
    """Firmware that does not know the request."""
    async with running_panel(effect_status=404) as (panel, _):
        await wait_until(lambda: panel.effect_reads > 5)
        assert len(panel.commands) == 1


@pytest.mark.parametrize(("is_on", "commands"), [(True, 2), (False, 1)])
async def test_a_nanoleaf_that_names_no_effect_is_started_again_if_it_is_on(
    is_on: bool, commands: int
) -> None:
    async with running_panel(effect_status=404) as (panel, _):
        await wait_until(lambda: panel.effect_reads > 1)
        panel.is_on = is_on
        await be_away(panel)
        reads = panel.effect_reads
        await wait_until(lambda: panel.effect_reads > reads + 5)
        assert len(panel.commands) == commands


@pytest.fixture
def twinkly(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeTwinkly]:
    """A fake Twinkly, which every TwinklySquaresDevice talks to."""
    monkeypatch.setattr(
        "ledfx.devices.twinkly_squares.FrameSocket", FakeUDPClients().make
    )
    fake = FakeTwinkly()

    def controller_of_the_fake(destination: str) -> xled.HighControlInterface:
        return controller(fake.address)

    monkeypatch.setattr(
        "ledfx.devices.twinkly_squares.controller", controller_of_the_fake
    )
    yield fake
    fake.stop()


@asynccontextmanager
async def running_squares() -> AsyncGenerator[TwinklySquaresDevice, None]:
    config = TwinklySquaresDevice.Config.model_validate(
        {"name": "squares", "ip_address": "127.0.0.1", "panel_count": 1}
    )
    device = TwinklySquaresDevice(device_context(), config)
    device.activate()
    await settle(device)
    assert device.online
    async with streaming(device):
        yield device
    await device.async_shutdown()


async def test_a_twinkly_whose_power_was_cut_is_started_again(
    twinkly: FakeTwinkly,
) -> None:
    async with running_squares() as device:
        await wait_until(lambda: twinkly.mode_reads > 3)
        assert twinkly.modes_asked.count("rt") == 1
        twinkly.cut_the_power()
        await wait_until(lambda: twinkly.modes_asked.count("rt") == 2)
        await wait_until(lambda: device.online)
        reads = twinkly.mode_reads
        await wait_until(lambda: twinkly.mode_reads > reads + 3)
        assert twinkly.modes_asked.count("rt") == 2


async def test_a_twinkly_whose_token_got_too_old_is_started_again(
    twinkly: FakeTwinkly,
) -> None:
    twinkly.token_lasts_s = 1
    async with running_squares():
        await wait_until(lambda: twinkly.mode_reads > 1)
        await asyncio.sleep(1.1)
        starts = twinkly.modes_asked.count("rt")
        twinkly.end_the_token()
        await wait_until(lambda: twinkly.modes_asked.count("rt") > starts)


async def test_a_twinkly_that_missed_frames_for_a_moment_is_started_again(
    monkeypatch: pytest.MonkeyPatch, twinkly: FakeTwinkly
) -> None:
    monkeypatch.setattr("ledfx.devices.native_packet.QUIET_BEFORE_REACHABLE_S", 0.1)
    async with running_squares() as device:
        await wait_until(lambda: twinkly.mode_reads > 1)
        await start_again_after_missed_frames(device, twinkly)


async def test_another_twinkly_that_missed_frames_is_started_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    light = FakeTwinkly()
    light.about = {"led_profile": "RGB", "fw_family": "F"}
    monkeypatch.setattr("ledfx.devices.twinkly_client.HTTP_PORT", light.port)
    monkeypatch.setattr("ledfx.devices.native_packet.QUIET_BEFORE_REACHABLE_S", 0.1)
    config = TwinklyDevice.Config.model_validate(
        {"name": "tree", "ip_address": "127.0.0.1"}
    )
    try:
        with udp_receiver() as frames:
            port = frames.getsockname()[1]
            monkeypatch.setattr("ledfx.devices.twinkly.FRAME_PORT", port)
            device = TwinklyDevice(device_context(), config)
            device.activate()
            await settle(device)
            async with streaming(device):
                await start_again_after_missed_frames(device, light)
            await device.async_shutdown()
    finally:
        light.stop()


async def start_again_after_missed_frames(
    device: TwinklySquaresDevice | TwinklyDevice, light: FakeTwinkly
) -> None:
    """The network fails for so short a time that no question is lost, but the
    light has left real-time mode."""
    output = device._supervisor.output
    assert output is not None
    with patch.object(output.sender, "send", side_effect=OSError("no route")):
        await wait_until(lambda: output.failing)
        light.play_its_own_effects()
        await asyncio.sleep(MANY_CHECKS_S)
        assert light.modes_asked.count("rt") == 1
    await wait_until(lambda: light.modes_asked.count("rt") == 2)


@pytest.mark.parametrize(
    "take_over",
    [
        pytest.param(FakeTwinkly.play_its_own_effects, id="another effect"),
        pytest.param(FakeTwinkly.end_the_token, id="another login"),
        pytest.param(FakeTwinkly.turn_off, id="turned off"),
    ],
)
async def test_a_twinkly_another_app_took_over_is_left_to_it(
    twinkly: FakeTwinkly, take_over: Callable[[FakeTwinkly], None]
) -> None:
    """Also when the network fails for a while after."""
    async with running_squares():
        await wait_until(lambda: twinkly.mode_reads > 1)
        take_over(twinkly)
        await ask_uptime_often(twinkly)
        await miss_a_few_questions(twinkly)
        await ask_uptime_often(twinkly)
        assert twinkly.modes_asked.count("rt") == 1


async def test_a_twinkly_whose_answer_is_slow_has_not_restarted(
    twinkly: FakeTwinkly,
) -> None:
    async with running_squares():
        await wait_until(lambda: twinkly.mode_reads > 1)
        twinkly.uptime_arrives_after_s = 0.5
        twinkly.end_the_token()
        modes_asked = twinkly.modes_asked.copy()
        reads = twinkly.gestalt_reads
        await wait_until(lambda: twinkly.gestalt_reads > reads + 1)
        # Closing the output would have changed the mode.
        assert twinkly.modes_asked == modes_asked


async def test_a_twinkly_that_restarted_before_a_long_pause_forgot(
    twinkly: FakeTwinkly,
) -> None:
    """Its power was cut a minute after its output opened, two hours ago:
    LedFx was paused, and asks only now."""
    ctrl = await asyncio.to_thread(start_real_time, "127.0.0.1")
    twinkly.cut_the_power()
    twinkly.booted_at -= 7140
    started_at = time.monotonic() - 7200
    assert await ask_for_real_time(ctrl, started_at) is FORGOT


async def test_a_twinkly_that_started_as_ledfx_opened_it_has_not_restarted(
    twinkly: FakeTwinkly,
) -> None:
    """The two clocks were read at slightly different times, or move in
    steps."""
    ctrl = await asyncio.to_thread(start_real_time, "127.0.0.1")
    twinkly.end_the_token()
    started_at = time.monotonic() - 5
    twinkly.booted_at = started_at + 0.05
    assert await ask_for_real_time(ctrl, started_at) is GIVEN_AWAY


@pytest.mark.parametrize("unreadable", ["led/mode", "gestalt"])
async def test_a_twinkly_that_cannot_be_understood_is_unclear(
    twinkly: FakeTwinkly, unreadable: str
) -> None:
    """Also one that says it was turned off, but not for how long it is up:
    it may still be starting."""
    ctrl = await asyncio.to_thread(start_real_time, "127.0.0.1")
    twinkly.turn_off()
    twinkly.leaves_out_the_answer_to = unreadable
    assert await ask_for_real_time(ctrl, time.monotonic()) is UNCLEAR


async def test_a_twinkly_whose_clock_runs_slow_has_not_restarted(
    twinkly: FakeTwinkly,
) -> None:
    """It lost 5 seconds in the 10,000 since LedFx opened it."""
    ctrl = await asyncio.to_thread(start_real_time, "127.0.0.1")
    twinkly.end_the_token()
    started_at = time.monotonic() - 10_000
    twinkly.booted_at = started_at + 5
    assert await ask_for_real_time(ctrl, started_at) is GIVEN_AWAY


async def miss_a_few_questions(twinkly: FakeTwinkly) -> None:
    """Be out of reach for more than two questions. aiohttp may send each
    twice."""
    twinkly.is_reachable = False
    missed = twinkly.missed_requests
    await wait_until(lambda: twinkly.missed_requests > missed + 5)
    twinkly.is_reachable = True


async def ask_uptime_often(twinkly: FakeTwinkly) -> None:
    """Wait for a few answers that do not say "real-time mode": the uptime
    is asked for after each."""
    reads = twinkly.gestalt_reads
    await wait_until(lambda: twinkly.gestalt_reads > reads + 5)


async def test_a_twinkly_that_missed_its_frames_is_started_again(
    twinkly: FakeTwinkly,
) -> None:
    """It goes back to its own effects when the network fails for a while."""
    async with running_squares():
        await wait_until(lambda: twinkly.mode_reads > 1)
        twinkly.is_reachable = False
        twinkly.play_its_own_effects()
        await miss_a_few_questions(twinkly)
        await wait_until(lambda: twinkly.modes_asked.count("rt") == 2)


async def test_a_twinkly_keeps_an_effect_chosen_as_one_answer_was_lost(
    twinkly: FakeTwinkly,
) -> None:
    async with running_squares():
        await wait_until(lambda: twinkly.mode_reads > 1)
        twinkly.mode_reads_to_miss = 1
        twinkly.play_its_own_effects()
        await ask_uptime_often(twinkly)
        assert twinkly.modes_asked.count("rt") == 1


@pytest.mark.parametrize(
    "take_over",
    [
        pytest.param(FakeTwinkly.turn_off, id="turned off"),
        pytest.param(FakeTwinkly.end_the_token, id="another login"),
    ],
)
async def test_a_twinkly_taken_over_while_the_network_failed_is_left_alone(
    twinkly: FakeTwinkly, take_over: Callable[[FakeTwinkly], None]
) -> None:
    async with running_squares():
        await wait_until(lambda: twinkly.mode_reads > 1)
        twinkly.is_reachable = False
        take_over(twinkly)
        await miss_a_few_questions(twinkly)
        await ask_uptime_often(twinkly)
        assert twinkly.modes_asked.count("rt") == 1


async def test_a_govee_that_was_away_streams_again() -> None:
    sockets = FakeSockets(FakeGoveeSocket())
    device = govee()
    with (
        govee_sockets(sockets),
        patch("ledfx.devices.govee.STATUS_TIMEOUT_S", 0.01),
    ):
        device.activate()
        await settle(device)
        async with streaming(device):
            shared = sockets.shared
            await wait_until(lambda: shared.commands().count("devStatus") > 3)
            assert shared.commands().count(STREAMING_ON) == 1
            shared.reply_from = None
            asked = shared.commands().count("devStatus")
            await wait_until(lambda: shared.commands().count("devStatus") > asked + 4)
            assert shared.commands().count(STREAMING_ON) == 1
            shared.reply_from = "127.0.0.1"
            await wait_until(lambda: shared.commands().count(STREAMING_ON) == 2)
        await device.async_shutdown()


async def test_a_govee_that_misses_two_questions_is_not_started_again() -> None:
    """It may have streamed all the time, and would go dark for a moment."""
    sockets = FakeSockets(FakeGoveeSocket())
    device = govee()
    with govee_sockets(sockets):
        device.activate()
        await settle(device)
        async with streaming(device):
            shared = sockets.shared
            shared.replies_to_miss = 2
            asked = shared.commands().count("devStatus")
            await wait_until(lambda: shared.commands().count("devStatus") > asked + 5)
            assert shared.commands().count(STREAMING_ON) == 1
        await device.async_shutdown()


async def test_a_govee_turned_off_stays_off_after_an_outage() -> None:
    sockets = FakeSockets(FakeGoveeSocket())
    device = govee()
    with (
        govee_sockets(sockets),
        patch("ledfx.devices.govee.STATUS_TIMEOUT_S", 0.01),
    ):
        device.activate()
        await settle(device)
        async with streaming(device):
            shared = sockets.shared
            shared.status = b'{"msg": {"cmd": "devStatus", "data": {"onOff": 0}}}'
            for reply_from in ("127.0.0.1", None, "127.0.0.1"):
                shared.reply_from = reply_from
                await asyncio.sleep(MANY_CHECKS_S)
            assert shared.commands().count(STREAMING_ON) == 1
        await device.async_shutdown()


class HangingReplySocket(FakeGoveeSocket):
    """Once it hangs, an enquiry waits for its answer until released."""

    def __init__(self) -> None:
        super().__init__()
        self.hangs = False
        self.somebody_waits = threading.Event()
        self.released = threading.Event()

    @override
    def recvfrom(self, timeout: float) -> tuple[bytes, tuple[str, int]]:
        if self.hangs:
            self.somebody_waits.set()
            self.released.wait(5)
        return super().recvfrom(timeout)


async def test_many_silent_govees_leave_the_threads_to_the_rest_of_ledfx() -> None:
    shared = HangingReplySocket()
    config = Govee.Config.model_validate(
        {"name": "lamp", "ip_address": "127.0.0.1", "pixel_count": 1}
    )
    with (
        ThreadPoolExecutor(max_workers=2) as threads,
        govee_sockets(FakeSockets(shared)),
    ):
        context = device_context_parts(executor=threads).context
        lamps = [Govee(context, config) for _ in range(4)]
        async with AsyncExitStack() as frames:
            for lamp in lamps:
                lamp.activate()
                await settle(lamp)
                await frames.enter_async_context(streaming(lamp))
            shared.hangs = True
            await wait_until(shared.somebody_waits.is_set)
            # Time for every lamp to be asked.
            await asyncio.sleep(MANY_CHECKS_S)
            other_work = asyncio.get_running_loop().run_in_executor(threads, int)
            done, _ = await asyncio.wait({other_work}, timeout=1)
            shared.released.set()
            assert done
        for lamp in lamps:
            await lamp.async_shutdown()


async def test_a_govee_that_is_not_asked_for_its_status_is_not_watched() -> None:
    sockets = FakeSockets(FakeGoveeSocket())
    device = govee(ignore_status=True)
    with govee_sockets(sockets):
        device.activate()
        await settle(device)
        async with streaming(device):
            await asyncio.sleep(MANY_CHECKS_S)
        assert "devStatus" not in sockets.own[0].commands()
        await device.async_shutdown()
