"""A WLED device streams through the sender for its sync mode, to the
address its ip_address resolves to."""

import asyncio
import contextvars
import io
import json
import logging
import socket
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from ipaddress import IPv4Address
from typing import TypeVarTuple
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
import requests
from ledfx_senders import DDPSender
from pydantic import JsonValue

from ledfx.devices import MatrixShape
from ledfx.devices.context import DeviceContext
from ledfx.devices.wled import (
    PROBE_PERIOD_VARIABLE,
    WLED_PROBE_PERIOD_S,
    WLEDDevice,
    wled_probe_period,
)
from ledfx.events import DeviceGeometryChangedEvent, DevicesUpdatedEvent, Event
from ledfx.utils import WLED, WLEDNoAnswer
from tests.native_sender_helpers import (
    NativeSender,
    RecordingWLED,
    SocketE131Senders,
    sender_that_receives,
)
from tests.test_utilities.device_context import device_context, device_context_parts
from tests.test_utilities.device_output import (
    reason_offline,
    settle,
    udp_receiver,
    use_fast_retries,
)
from tests.test_utilities.fake_wled import WLEDInfo, fake_wled, wled_info
from tests.test_utilities.fake_wled_http import Get, http_answered_by

MODES = ["UDP", "DDP", "E131"]


@pytest.fixture(autouse=True)
def default_probe_period(monkeypatch: pytest.MonkeyPatch) -> None:
    """The probe period the tests set, not one inherited from the
    environment the tests run in."""
    monkeypatch.delenv(PROBE_PERIOD_VARIABLE, raising=False)


@pytest.fixture(autouse=True)
def probed_one_led() -> Iterator[None]:
    """Every WLED device here reports one LED when probed."""
    with patch("ledfx.devices.wled.WLED", return_value=fake_wled(1)):
        yield


def wled(
    mode: str, address: str = "127.0.0.1", context: DeviceContext | None = None
) -> RecordingWLED:
    """A WLED device at address on the test's running loop, given context
    or a new one."""
    device = RecordingWLED(
        context if context is not None else device_context(),
        WLEDDevice.Config.model_validate(
            {
                "name": "wled",
                "ip_address": address,
                "pixel_count": 1,
                "sync_mode": mode,
            }
        ),
    )
    device._virtuals_objs = []
    return device


def never_probed_wled(mode: str = "DDP") -> RecordingWLED:
    """A WLED device at 127.0.0.1 whose LED count was never probed: its
    first open waits for its probe."""
    device = RecordingWLED(
        device_context(),
        WLEDDevice.Config.model_validate(
            {"name": "wled", "ip_address": "127.0.0.1", "sync_mode": mode}
        ),
    )
    device._virtuals_objs = []
    return device


def wled_sender(device: RecordingWLED) -> NativeSender | None:
    """The sender the device streams through, or None while none is
    open for its current config. Sends one frame to find out."""
    return sender_that_receives(device, device.built)


def send_to_port(stack: ExitStack, device: WLEDDevice, mode: str, port: int) -> None:
    """Make the device's sender send to port."""
    if mode == "E131":
        stack.enter_context(
            patch("ledfx.devices.e131.E131Sender", SocketE131Senders(port))
        )
    elif mode == "UDP":
        device.sync_modes.udp.port = port
    else:
        device.sync_modes.ddp.port = port


@pytest.mark.parametrize("mode", MODES)
async def test_a_new_address_reopens_the_sender_there(mode: str) -> None:
    device = wled(mode)
    with ExitStack() as stack:
        old_target = stack.enter_context(
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        )
        new_target = stack.enter_context(
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        )
        old_target.bind(("127.0.0.1", 0))
        port = old_target.getsockname()[1]
        new_target.bind(("127.0.0.2", port))
        old_target.settimeout(1)
        new_target.settimeout(1)
        send_to_port(stack, device, mode, port)
        device.activate()
        await settle(device)
        old = wled_sender(device)
        assert old is not None
        device.flush(np.ones((1, 3)))
        old_target.recvfrom(65535)
        with patch(
            "ledfx.devices.context.look_up", return_value=IPv4Address("127.0.0.2")
        ):
            await device.resolve_address()
            await settle(device)
        assert device.destination == IPv4Address("127.0.0.2")
        assert old.closed and wled_sender(device) is not old
        device.flush(np.full((1, 3), 2))
        assert new_target.recvfrom(65535)[0]
        await device.async_shutdown()


@pytest.mark.parametrize("mode", MODES)
async def test_a_failed_reopen_retries_while_wanted(mode: str) -> None:
    device = wled(mode)
    device.activate()
    await settle(device)
    old = wled_sender(device)
    assert old is not None
    with (
        patch("ledfx.devices.context.look_up", return_value=IPv4Address("127.0.0.2")),
        patch.object(device, "_make_sender", side_effect=OSError("candidate failed")),
    ):
        await device.resolve_address()
        await settle(device)
    # The sender for the old address is closed; the new one is retried.
    assert old.closed and wled_sender(device) is None
    assert not device.online and device.is_active()
    await device.async_shutdown()


class HeldLookup:
    """An address lookup whose first call waits for release and finds
    127.0.0.2; later calls find 127.0.0.1 at once."""

    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = 0

    async def resolve(self, *args: object) -> IPv4Address:
        self.calls += 1
        if self.calls > 1:
            return IPv4Address("127.0.0.1")
        self.entered.set()
        await self.release.wait()
        return IPv4Address("127.0.0.2")


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("change", ["deactivate", "rename"])
async def test_a_lookup_overtaken_by_a_change_opens_nothing_stale(
    mode: str, change: str
) -> None:
    device = wled(mode)
    device.activate()
    await settle(device)
    old = wled_sender(device)
    lookup = HeldLookup()
    with patch("ledfx.devices.context.look_up", side_effect=lookup.resolve):
        pending = asyncio.create_task(device.resolve_address())
        await lookup.entered.wait()
        if change == "deactivate":
            device.deactivate()
        else:
            # The name is in the E1.31 source name: the output reopens.
            device.update_config({"name": "renamed"})
        lookup.release.set()
        await pending
        await settle(device)
    if change == "deactivate":
        # Recorded, as the address did resolve there; nothing opens.
        assert (
            device.destination == IPv4Address("127.0.0.2")
            and wled_sender(device) is None
        )
    else:
        # A lookup for the config before the rename is dropped.
        assert device.destination == IPv4Address("127.0.0.1")
        assert wled_sender(device) is not old
    await device.async_shutdown()


@pytest.mark.parametrize("mode", MODES)
async def test_a_rejected_reconfiguration_keeps_the_live_sender(mode: str) -> None:
    device = wled(mode)
    device.activate()
    await settle(device)
    old = wled_sender(device)
    with (
        patch.object(
            device, "_validate_configuration", side_effect=ValueError("rejected")
        ),
        pytest.raises(ValueError),
    ):
        device.update_config({"pixel_count": 2})
    await settle(device)
    assert device.pixel_count == 1
    assert old is not None and wled_sender(device) is old and not old.closed
    await device.async_shutdown()


async def test_virtual_callbacks_run_outside_the_device_lock() -> None:
    parts = device_context_parts()
    device = wled("UDP", context=parts.context)
    device.activate()
    await settle(device)

    def check(event: Event) -> None:
        # The device's callback into the virtuals is now the geometry event.
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(device.device_lock.acquire, True, 1).result(timeout=2)
            pool.submit(device.device_lock.release).result(timeout=2)

    parts.events.fired.clear()
    parts.events.check_on_fire = check
    device.update_config({"icon_name": "renamed"})
    assert len(parts.events.fired) == 1
    parts.events.check_on_fire = None
    await device.async_shutdown()


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("operation", ["deactivate", "replace"])
async def test_a_sender_closes_only_after_the_frame_in_flight(
    mode: str, operation: str
) -> None:
    device = wled(mode)
    device.activate()
    await settle(device)
    old = wled_sender(device)
    assert old is not None
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()

    def send(*args: object, **kwargs: object) -> None:
        entered.set()
        assert release.wait(3)

    def replace() -> None:
        if operation == "deactivate":
            device.deactivate()
        else:
            device.update_config({"name": "replacement"})
        finished.set()

    with (
        patch.object(old, "send", side_effect=send),
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        sending = pool.submit(device.flush, np.ones((1, 3)))
        assert entered.wait(1)
        replacing = pool.submit(replace)
        await asyncio.sleep(0.05)
        assert not old.closed
        release.set()
        await asyncio.wrap_future(sending)
        await asyncio.wrap_future(replacing)
        await settle(device)
    assert old.closed and finished.is_set()
    await device.async_shutdown()


async def test_probing_stores_the_led_count_and_reopens_for_it() -> None:
    device = wled("DDP")
    with patch("ledfx.devices.wled.WLED", return_value=fake_wled(3, rgbw=True)):
        await device.async_initialize()
        assert device.pixel_count == 3
        assert device.config.model_extra == {"rgbw_led": True}
        device.activate()
        await settle(device)
    sender = wled_sender(device)
    assert isinstance(sender, DDPSender)
    await device.async_shutdown()


async def test_a_first_open_that_fails_its_probe_tries_once_and_warns_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Bug fix: the probe published the address it looked up, which asked
    for a retry at once: a WLED that did not answer was probed again with
    no backoff, and warned each time."""
    device = wled("DDP")
    unreachable = fake_wled(1)
    unreachable.get_config = AsyncMock(side_effect=OSError("no route to host"))
    with (
        patch("ledfx.devices.wled.WLED", return_value=unreachable),
        caplog.at_level(logging.WARNING, logger="ledfx.devices.output_supervisor"),
    ):
        device.activate()
        await settle(device)
        # Well short of the first retry, which comes after 1 s.
        await asyncio.sleep(0.3)
        assert unreachable.get_config.await_count == 1
        warnings = [
            record
            for record in caplog.records
            if record.name == "ledfx.devices.output_supervisor"
            and record.levelno == logging.WARNING
        ]
        assert len(warnings) == 1
        assert not device.online
    await device.async_shutdown()


async def test_a_first_connect_probes_once() -> None:
    # Storing the probed LED count changes the config: that must not
    # make the open probe again.
    device = wled("DDP")
    probed = fake_wled(3)
    with patch("ledfx.devices.wled.WLED", return_value=probed):
        device.activate()
        await settle(device)
    assert probed.get_config.await_count == 1
    assert device.pixel_count == 3 and device.online
    await device.async_shutdown()


class HeldProbe:
    """WLED devices by address: the one at 127.0.0.1 holds its info reply
    (5 LEDs) until the test releases it; the one at 127.0.0.2 answers at
    once with 7 LEDs."""

    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.probed: list[str] = []

    def wled(self, destination: str) -> MagicMock:
        self.probed.append(destination)
        if destination == "127.0.0.2":
            return fake_wled(7)
        old = fake_wled(5, rgbw=True)
        old.get_config = AsyncMock(side_effect=self.held_reply)
        return old

    async def held_reply(self) -> WLEDInfo:
        self.entered.set()
        await self.release.wait()
        return wled_info(5, rgbw=True)


@pytest.mark.parametrize("wanted", [False, True])
async def test_a_probe_overtaken_by_an_address_change_is_dropped(wanted: bool) -> None:
    device = wled("DDP")
    probe = HeldProbe()
    with patch("ledfx.devices.wled.WLED", side_effect=probe.wled):
        if wanted:
            device.activate()
            pending = None
        else:
            # Adding or loading the device probes it.
            pending = asyncio.create_task(device.async_initialize())
        await probe.entered.wait()
        device.update_config({"ip_address": "127.0.0.2"})
        probe.release.set()
        if pending is not None:
            await pending
        await settle(device)
        # The old address's reply is not stored.
        assert device.pixel_count != 5
        if not wanted:
            device.activate()
        await settle(device)
    # The probe ran again, at the new address, before the output opened.
    assert probe.probed == ["127.0.0.1", "127.0.0.2"]
    assert device.pixel_count == 7
    assert isinstance(wled_sender(device), DDPSender)
    await device.async_shutdown()


async def test_a_probe_at_load_that_finds_a_new_led_count_is_not_a_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Storing the probed count reopens any output: that must not count as
    # superseding the probe that found it.
    device = wled("DDP")
    with (
        patch("ledfx.devices.wled.WLED", return_value=fake_wled(3)),
        caplog.at_level(logging.INFO, logger="ledfx.devices"),
    ):
        await device.async_initialize()
    assert device.pixel_count == 3
    assert "not probed" not in caplog.text
    await device.async_shutdown()


async def test_initialising_looks_the_address_up_once() -> None:
    device = wled("DDP")
    lookups: list[str] = []

    async def resolve(host: str, *args: object) -> IPv4Address:
        lookups.append(host)
        return IPv4Address(host)

    with (
        patch("ledfx.devices.context.look_up", side_effect=resolve),
        patch("ledfx.devices.wled.WLED", return_value=fake_wled(3)),
    ):
        await device.async_initialize()
    assert lookups == ["127.0.0.1"] and device.pixel_count == 3


class UnreachableWLED:
    """Stands in for ledfx.utils.WLED at an address nothing answers: each
    probe fails as WLED._wled_request does, and its time is recorded."""

    def __init__(self) -> None:
        self.probe_times: list[float] = []

    def __call__(self, address: str) -> MagicMock:
        wled = fake_wled(1)
        wled.get_config = AsyncMock(side_effect=self.refuse)
        return wled

    async def refuse(self) -> WLEDInfo:
        self.probe_times.append(asyncio.get_running_loop().time())
        raise WLEDNoAnswer("WLED 127.0.0.1: Failed to connect")


CallbackArgs = TypeVarTuple("CallbackArgs")

# Retry delays no other wait in these tests uses, so the waits the loop
# is asked for can be told apart.
DISTINCT_RETRY_DELAYS = (0.051, 0.102, 0.204)


class RetryWaits:
    """Records each wait of DISTINCT_RETRY_DELAYS the loop is asked for,
    in order: the backoff as scheduled, whatever the scheduler's delays."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.waits: list[float] = []
        self._call_later = loop.call_later

    def call_later(
        self,
        delay: float,
        callback: Callable[[*CallbackArgs], object],
        *args: *CallbackArgs,
        context: contextvars.Context | None = None,
    ) -> asyncio.TimerHandle:
        if delay in DISTINCT_RETRY_DELAYS:
            self.waits.append(delay)
        return self._call_later(delay, callback, *args, context=context)


async def test_an_unreachable_wled_is_retried_less_often_and_warned_about_once(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "ledfx.devices.output_supervisor.RETRY_DELAYS", DISTINCT_RETRY_DELAYS
    )
    loop = asyncio.get_running_loop()
    retry_waits = RetryWaits(loop)
    monkeypatch.setattr(loop, "call_later", retry_waits.call_later)
    device = wled("DDP")
    unreachable = UnreachableWLED()
    with (
        patch("ledfx.devices.wled.WLED", side_effect=unreachable),
        caplog.at_level(logging.DEBUG, logger="ledfx.devices"),
    ):
        device.activate()
        async with asyncio.timeout(2):
            while len(unreachable.probe_times) < 3:
                await asyncio.sleep(0.01)
        device.deactivate()
        await settle(device)
    # Each probe after the first waited longer than the one before it.
    assert retry_waits.waits[:2] == [0.051, 0.102]
    failures = [
        record for record in caplog.records if "Failed to connect" in record.message
    ]
    warnings = [record for record in failures if record.levelno >= logging.WARNING]
    assert len(warnings) == 1
    # Not ready, not a bug: no traceback.
    assert all(record.exc_info is None for record in failures)


class MisshapenWLED:
    """Stands in for ledfx.utils.WLED at a device whose json/info reply
    has the wrong shape: its LED info is a list."""

    def __call__(self, address: str) -> MagicMock:
        wled = fake_wled(1)
        wled.get_config = AsyncMock(return_value={"leds": [1, 2]})
        return wled


async def test_a_wled_whose_reply_has_the_wrong_shape_is_not_ready(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = never_probed_wled()
    with (
        patch("ledfx.devices.wled.WLED", side_effect=MisshapenWLED()),
        caplog.at_level(logging.WARNING, logger="ledfx.devices"),
    ):
        device.activate()
        await settle(device)
    [warning] = caplog.records
    assert "probing it failed" in warning.getMessage()
    # Not ready, not a bug: no traceback.
    assert warning.exc_info is None
    assert not device.online and wled_sender(device) is None
    await device.async_shutdown()


class ImpossibleLedCountWLED:
    """Stands in for ledfx.utils.WLED at a device whose json/info reply
    gives an LED count no strip can have."""

    def __init__(self, led_count: int | None) -> None:
        self.led_count = led_count

    def __call__(self, address: str) -> MagicMock:
        wled = fake_wled(1)
        reply = {"name": "WLED", "leds": {"count": self.led_count, "rgbw": False}}
        wled.get_config = AsyncMock(return_value=reply)
        return wled


# True: bool subclasses int, and a config would store it as 1.
@pytest.mark.parametrize("led_count", [None, 0, True])
async def test_a_wled_that_reports_no_leds_is_not_ready(
    led_count: int | None, caplog: pytest.LogCaptureFixture
) -> None:
    device = RecordingWLED(device_context(), never_probed_config())
    device._virtuals_objs = []
    with (
        patch("ledfx.devices.wled.WLED", side_effect=ImpossibleLedCountWLED(led_count)),
        caplog.at_level(logging.WARNING, logger="ledfx.devices"),
    ):
        device.activate()
        await settle(device)
    [warning] = caplog.records
    assert "probing it failed" in warning.getMessage()
    # Not ready, not a bug: no traceback.
    assert warning.exc_info is None
    # Still never probed: it streams nothing, rather than to one LED.
    assert not device.online and wled_sender(device) is None
    await device.async_shutdown()


class MatrixWLED:
    """Stands in for ledfx.utils.WLED at a device whose json/info reply
    has these leds, one reply after the other: the last one stays."""

    def __init__(self, *leds: dict[str, JsonValue]) -> None:
        self.leds = list(leds)

    def __call__(self, address: str) -> MagicMock:
        wled = fake_wled(1)
        leds = self.leds.pop(0) if len(self.leds) > 1 else self.leds[0]
        wled.get_config = AsyncMock(return_value={"name": "WLED", "leds": leds})
        return wled


ONE_LED: dict[str, JsonValue] = {"count": 1, "rgbw": False}


@pytest.mark.parametrize(
    ("matrix", "shape"),
    [
        ({"w": 16, "h": 8}, MatrixShape(rows=8, columns=16)),
        (None, None),
        ({"w": 16}, None),
        ({"w": 0, "h": 8}, None),
        ({"w": 16, "h": 0}, None),
        ({"w": True, "h": 8}, None),
        ("16x8", None),
    ],
)
async def test_a_wled_has_the_shape_of_the_matrix_it_reports(
    matrix: JsonValue, shape: MatrixShape | None
) -> None:
    leds = ONE_LED if matrix is None else {**ONE_LED, "matrix": matrix}
    device = never_probed_wled()
    with patch("ledfx.devices.wled.WLED", side_effect=MatrixWLED(leds)):
        device.activate()
        await settle(device)
        assert device.online
        assert device.matrix_shape == shape
    await device.async_shutdown()


async def test_a_matrix_is_not_shown_at_another_address() -> None:
    # A WLED at 127.0.0.1, and nothing that answers at 127.0.0.2, then the
    # same matrix there.
    parts = device_context_parts()
    device = wled("DDP", context=parts.context)
    leds: dict[str, JsonValue] = {**ONE_LED, "matrix": {"w": 16, "h": 8}}
    with patch("ledfx.devices.wled.WLED", side_effect=MatrixWLED(leds)):
        await device.async_initialize()
    assert device.matrix_shape == MatrixShape(rows=8, columns=16)

    silent = fake_wled(1)
    silent.get_config = AsyncMock(side_effect=WLEDNoAnswer("no answer"))
    with patch("ledfx.devices.wled.WLED", return_value=silent):
        device.update_config({"ip_address": "127.0.0.2"})
        assert device.matrix_shape is None
        await device.async_initialize()
        assert device.matrix_shape is None

    parts.events.fired.clear()
    with patch("ledfx.devices.wled.WLED", side_effect=MatrixWLED(leds)):
        await device.async_initialize()
    assert device.matrix_shape == MatrixShape(rows=8, columns=16)
    assert any(isinstance(event, DevicesUpdatedEvent) for event in parts.events.fired)
    await device.async_shutdown()


async def test_a_wleds_matrix_leaves_its_own_virtuals_rows_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # They are the user's to change. A new matrix is announced, once.
    monkeypatch.setattr("ledfx.devices.wled.WLED_PROBE_PERIOD_S", 0.05)
    parts = device_context_parts()
    device = wled("DDP", context=parts.context)
    small: dict[str, JsonValue] = {**ONE_LED, "matrix": {"w": 16, "h": 8}}
    large: dict[str, JsonValue] = {**ONE_LED, "matrix": {"w": 16, "h": 16}}
    json_api = MatrixWLED(small, small, large)

    def announced() -> int:
        return sum(
            isinstance(event, DevicesUpdatedEvent) for event in parts.events.fired
        )

    with patch("ledfx.devices.wled.WLED", side_effect=json_api):
        device.activate()
        await settle(device)
        assert device.matrix_shape == MatrixShape(rows=8, columns=16)
        before = announced()
        async with asyncio.timeout(2):
            while device.matrix_shape != MatrixShape(rows=16, columns=16):
                await asyncio.sleep(0.01)
    # The same matrix again said nothing; the new one, once.
    assert announced() == before + 1
    assert not any(
        isinstance(event, DeviceGeometryChangedEvent) and event.rows is not None
        for event in parts.events.fired
    )
    await device.async_shutdown()


def wled_answers(status: int, body: str) -> Get:
    """A WLED that answers every request so (http_answered_by)."""

    def get(url: str, *, timeout: float) -> requests.Response:
        reply = requests.Response()
        reply.status_code = status
        reply.raw = io.BytesIO(body.encode())
        return reply

    return get


def nothing_answers(url: str, *, timeout: float) -> requests.Response:
    raise requests.ConnectionError


NOT_A_WLED = "What answers at this address is not a WLED."
UNREADABLE = "LedFx could not read the WLED's answer."


@pytest.mark.parametrize(
    ("get", "reason"),
    [
        (nothing_answers, "No answer from 127.0.0.1."),
        (wled_answers(200, '{"name": "a printer"}'), NOT_A_WLED),
        (wled_answers(200, "<html>"), NOT_A_WLED),
        (wled_answers(404, ""), NOT_A_WLED),
        (wled_answers(401, ""), NOT_A_WLED),
        (wled_answers(200, '{"brand": "WLED", "leds": [1, 2]}'), UNREADABLE),
        (wled_answers(200, '{"brand": "WLED"}'), UNREADABLE),
        (wled_answers(503, ""), "The WLED refused LedFx's request."),
        (
            wled_answers(200, '{"brand": "WLED", "leds": {"count": 0, "rgbw": false}}'),
            "The WLED reports no LEDs.",
        ),
    ],
)
async def test_an_offline_wled_says_what_is_wrong_with_it(
    get: Get, reason: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.utils.WLED._http", http_answered_by(get))
    device = never_probed_wled()
    with patch("ledfx.devices.wled.WLED", WLED):
        device.activate()
        await settle(device)
        assert reason_offline(device) == reason
    await device.async_shutdown()


class MovingHost:
    """A host name whose address the test moves, and the WLED devices
    found there: 5 LEDs at 127.0.0.1, 7 at 127.0.0.2. Records each
    address probed."""

    def __init__(self) -> None:
        self.address = IPv4Address("127.0.0.1")
        self.probed: list[str] = []

    async def look_up(self, *args: object) -> IPv4Address:
        return self.address

    def wled(self, address: str) -> MagicMock:
        self.probed.append(address)
        if address == "127.0.0.2":
            return fake_wled(7)
        return fake_wled(5)


async def wait_for_led_count(device: WLEDDevice, led_count: int) -> None:
    """Wait until a probe has stored led_count as the device's LED
    count."""
    async with asyncio.timeout(2):
        while device.pixel_count != led_count:
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("found_by", ["refresh", "reopen"])
async def test_a_new_address_for_the_same_host_is_probed_again(found_by: str) -> None:
    device = wled("DDP", address="wled-kitchen.local")
    host = MovingHost()
    with (
        patch("ledfx.devices.context.look_up", side_effect=host.look_up),
        patch("ledfx.devices.wled.WLED", side_effect=host.wled),
    ):
        device.activate()
        await settle(device)
        await wait_for_led_count(device, 5)
        host.address = IPv4Address("127.0.0.2")
        if found_by == "refresh":
            await device.resolve_address()
        else:
            device.deactivate()
            await settle(device)
            device.activate()
        await settle(device)
        await wait_for_led_count(device, 7)
    assert host.probed == ["127.0.0.1", "127.0.0.2"]
    assert device.destination == IPv4Address("127.0.0.2")
    await device.async_shutdown()


class AddressRecorder:
    """Stands in for ledfx.utils.WLED: records the address each one is
    made for."""

    def __init__(self) -> None:
        self.addresses: list[str] = []

    def __call__(self, address: str) -> MagicMock:
        self.addresses.append(address)
        return fake_wled(1)


async def test_the_json_api_follows_a_new_address() -> None:
    device = wled("DDP", address="wled-kitchen.local")
    recorder = AddressRecorder()
    with patch("ledfx.devices.wled.WLED", side_effect=recorder):
        await device.wled.get_segments()
        device.update_config({"ip_address": "wled-hall.local"})
        await device.wled.get_segments()
        with patch(
            "ledfx.devices.context.look_up", return_value=IPv4Address("127.0.0.2")
        ):
            await device.resolve_address()
        await device.wled.get_segments()
    assert recorder.addresses == ["wled-kitchen.local", "wled-hall.local", "127.0.0.2"]


def never_probed_config() -> WLEDDevice.Config:
    """A WLED device's config with no LED count: never probed."""
    return WLEDDevice.Config.model_validate(
        {"name": "wled", "ip_address": "127.0.0.1", "sync_mode": "DDP"}
    )


def test_a_wled_never_probed_stores_its_led_count_as_empty() -> None:
    config = never_probed_config()
    stored = config.as_dict()
    assert stored["pixel_count"] is None
    # Still unknown after the config is saved and loaded again (a rename
    # while the device does not answer, then a restart).
    renamed = WLEDDevice.Config.model_validate({**stored, "name": "renamed"})
    assert renamed.pixel_count is None
    device = WLEDDevice(MagicMock(), renamed)
    # It streams one LED until a probe finds its count.
    assert device.pixel_count == 1


async def test_a_wled_never_probed_is_added_without_its_segments() -> None:
    config = never_probed_config().model_copy(update={"create_segments": True})
    device = WLEDDevice(device_context(), config)
    assert await device.find_sub_virtuals() == []


PROBE_REFUSED_WARNING = (
    "Device wled: preparing it failed: probing it failed: "
    "WLED 127.0.0.1: Failed to connect"
)


class JSONAPIDown:
    """Stands in for ledfx.utils.WLED at a device whose JSON API does not
    answer the first refusals probes, then reports led_count LEDs.
    Records the time of each probe."""

    def __init__(self, refusals: int, led_count: int = 1) -> None:
        self.refusals = refusals
        self.led_count = led_count
        self.probe_times: list[float] = []

    def __call__(self, address: str) -> MagicMock:
        wled = fake_wled(self.led_count)
        wled.get_config = AsyncMock(side_effect=self.probe)
        return wled

    async def probe(self) -> WLEDInfo:
        self.probe_times.append(asyncio.get_running_loop().time())
        if len(self.probe_times) <= self.refusals:
            raise WLEDNoAnswer("WLED 127.0.0.1: Failed to connect")
        return wled_info(self.led_count)


async def wait_until_online(device: WLEDDevice, online: bool) -> None:
    async with asyncio.timeout(2):
        while device.online != online:
            await asyncio.sleep(0.01)


def warnings_in(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.WARNING
    ]


async def test_a_wled_with_a_stored_led_count_streams_and_is_offline_while_its_probe_fails(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_fast_retries(monkeypatch)
    device = wled("DDP")
    json_api = JSONAPIDown(refusals=2)
    with (
        udp_receiver() as receiver,
        patch("ledfx.devices.wled.WLED", side_effect=json_api),
        caplog.at_level(logging.WARNING, logger="ledfx.devices"),
    ):
        device.sync_modes.ddp.port = receiver.getsockname()[1]
        device.activate()
        await settle(device)
        # It connects at once, from its stored LED count.
        assert wled_sender(device) is not None
        # Its sends succeed, but the failed probe shows it offline.
        await wait_until_online(device, False)
        assert wled_sender(device) is not None
        await wait_until_online(device, True)
    assert len(json_api.probe_times) == 3
    assert warnings_in(caplog) == [PROBE_REFUSED_WARNING]
    await device.async_shutdown()


async def test_a_wled_that_is_switched_off_is_warned_about_once(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Its probe fails first; then, with a connected socket, its sends.
    use_fast_retries(monkeypatch)
    device = wled("DDP")
    with (
        patch("ledfx.devices.wled.WLED", side_effect=UnreachableWLED()),
        caplog.at_level(logging.WARNING, logger="ledfx.devices"),
    ):
        device.activate()
        await settle(device)
        await wait_until_online(device, False)
        [sender] = device.built
        with patch.object(sender, "send", side_effect=OSError(113, "No route to host")):
            device.flush(np.ones((1, 3)))
            device.flush(np.ones((1, 3)))
        await settle(device)
    assert len(warnings_in(caplog)) == 1
    assert "probing it failed" in warnings_in(caplog)[0]
    assert not device.online
    await device.async_shutdown()


async def test_a_wled_whose_sends_fail_shows_offline(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = wled("DDP")
    device.activate()
    await settle(device)
    await wait_until_online(device, True)
    [sender] = device.built
    with (
        patch.object(
            sender, "send", side_effect=ConnectionRefusedError(111, "refused")
        ),
        caplog.at_level(logging.WARNING, logger="ledfx.devices"),
    ):
        device.flush(np.ones((1, 3)))
    assert not device.online
    assert warnings_in(caplog) == ["Device wled: cannot send: [Errno 111] refused"]
    await device.async_shutdown()


async def test_an_idle_wled_is_probed_once_when_loaded_and_again_when_wanted(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_fast_retries(monkeypatch)
    device = wled("DDP")
    json_api = JSONAPIDown(refusals=1, led_count=4)
    with (
        patch("ledfx.devices.wled.WLED", side_effect=json_api),
        caplog.at_level(logging.INFO, logger="ledfx.devices"),
    ):
        await device.async_initialize()
        # Idle: nothing is failing to stream, so no warning.
        assert len(json_api.probe_times) == 1
        assert warnings_in(caplog) == []
        assert "not probed" in caplog.text
        device.activate()
        await settle(device)
        async with asyncio.timeout(2):
            while device.pixel_count != 4:
                await asyncio.sleep(0.01)
    assert len(json_api.probe_times) == 2
    await device.async_shutdown()


async def test_a_never_probed_wled_waits_for_its_probe() -> None:
    device = never_probed_wled()
    with patch("ledfx.devices.wled.WLED", side_effect=UnreachableWLED()):
        device.activate()
        await settle(device)
    assert device.built == [] and not device.online
    await device.async_shutdown()


async def test_deactivating_a_wled_stops_its_background_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A backoff no test waits out.
    monkeypatch.setattr("ledfx.devices.output_supervisor.RETRY_DELAYS", (60.0,))
    device = wled("DDP")
    unreachable = UnreachableWLED()
    with patch("ledfx.devices.wled.WLED", side_effect=unreachable):
        device.activate()
        await settle(device)
        await wait_until_online(device, False)
        device.deactivate()
        await settle(device)
    # Nothing is left to probe it again.
    assert asyncio.all_tasks() == {asyncio.current_task()}
    assert len(unreachable.probe_times) == 1
    await device.async_shutdown()


class ScriptedJSONAPI:
    """Stands in for ledfx.utils.WLED at a device whose JSON API answers
    each probe as scripted, in order: an LED count, or None for a probe
    that gets no answer. The last answer repeats."""

    def __init__(self, answers: list[int | None]) -> None:
        self.answers = answers
        self.probes = 0

    def __call__(self, address: str) -> MagicMock:
        wled = fake_wled(1)
        wled.get_config = AsyncMock(side_effect=self.probe)
        return wled

    async def probe(self) -> WLEDInfo:
        answer = self.answers[min(self.probes, len(self.answers) - 1)]
        self.probes += 1
        if answer is None:
            raise WLEDNoAnswer("WLED 127.0.0.1: Failed to connect")
        return wled_info(answer)


async def wait_for_probes(json_api: ScriptedJSONAPI, count: int) -> None:
    async with asyncio.timeout(2):
        while json_api.probes < count:
            await asyncio.sleep(0.01)


async def test_a_streaming_wled_is_refitted_when_its_led_count_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Reflashed or reconfigured at the same address, it is probed again
    # while it streams: nothing else would notice.
    monkeypatch.setattr("ledfx.devices.wled.WLED_PROBE_PERIOD_S", 0.05)
    parts = device_context_parts()
    device = wled("DDP", context=parts.context)
    json_api = ScriptedJSONAPI([1, 1, 3])
    with patch("ledfx.devices.wled.WLED", side_effect=json_api):
        device.activate()
        await settle(device)
        first = wled_sender(device)
        assert first is not None
        await wait_for_led_count(device, 3)
        await settle(device)
    assert first.closed and wled_sender(device) is not None
    [refit] = [
        event
        for event in parts.events.fired
        if isinstance(event, DeviceGeometryChangedEvent)
    ]
    assert refit.device_id == device.id
    await device.async_shutdown()


async def test_an_idle_wled_is_probed_again_as_soon_as_it_is_wanted() -> None:
    # Probed when loaded, then reflashed with more LEDs while idle: the
    # first stream must not wait a probe period to notice.
    device = wled("DDP")
    json_api = ScriptedJSONAPI([1, 3])
    with patch("ledfx.devices.wled.WLED", side_effect=json_api):
        await device.async_initialize()
        assert device.pixel_count == 1
        device.activate()
        await wait_for_led_count(device, 3)
    await device.async_shutdown()


async def test_a_streaming_wled_is_offline_while_its_probe_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_fast_retries(monkeypatch)
    monkeypatch.setattr("ledfx.devices.wled.WLED_PROBE_PERIOD_S", 0.05)
    device = wled("DDP")
    json_api = ScriptedJSONAPI([1, None, 1])
    with (
        udp_receiver() as receiver,
        patch("ledfx.devices.wled.WLED", side_effect=json_api),
    ):
        device.sync_modes.ddp.port = receiver.getsockname()[1]
        device.activate()
        await settle(device)
        streaming = wled_sender(device)
        assert streaming is not None and device.online
        await wait_until_online(device, False)
        # It still streams: only its HTTP API stopped answering.
        assert wled_sender(device) is streaming
        await wait_until_online(device, True)
    assert wled_sender(device) is streaming
    await device.async_shutdown()


def test_the_wled_probe_period_can_be_set_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    assert wled_probe_period() == WLED_PROBE_PERIOD_S
    monkeypatch.setenv("LEDFX_WLED_PROBE_PERIOD_S", "2.5")
    assert wled_probe_period() == 2.5
    monkeypatch.setenv("LEDFX_WLED_PROBE_PERIOD_S", "soon")
    with caplog.at_level(logging.WARNING, logger="ledfx.devices.wled"):
        assert wled_probe_period() == WLED_PROBE_PERIOD_S
    assert "LEDFX_WLED_PROBE_PERIOD_S" in caplog.text


@pytest.mark.parametrize("never", ["inf", "1e309", "nan"])
def test_a_wled_probe_period_that_never_comes_is_not_used(
    monkeypatch: pytest.MonkeyPatch, never: str
) -> None:
    # An infinite wait would stop the probes for good.
    monkeypatch.setenv("LEDFX_WLED_PROBE_PERIOD_S", never)
    assert wled_probe_period() == WLED_PROBE_PERIOD_S


def json_reply(body: object) -> requests.Response:
    """A 200 reply whose body is body as JSON, set through Response's
    public raw stream, which content reads."""
    reply = requests.Response()
    reply.status_code = 200
    reply.raw = io.BytesIO(json.dumps(body).encode())
    return reply


# How long the slow WLED below takes to answer json/info: an ESP8266 on a
# busy network can take this long.
SLOW_REPLY_S = 1.0


class SlowJSONAPI:
    """Stands in for requests.get at a WLED whose JSON API answers, but
    only after SLOW_REPLY_S: a request that waits less times out."""

    def __init__(self, led_count: int) -> None:
        self.led_count = led_count
        self.timeouts: list[float] = []

    def get(self, url: str, *, timeout: float) -> requests.Response:
        self.timeouts.append(timeout)
        if timeout < SLOW_REPLY_S:
            raise requests.Timeout(f"no reply within {timeout} s")
        info = {**wled_info(self.led_count), "brand": "WLED"}
        return json_reply(info)


async def test_a_wled_given_a_name_cut_off_within_a_character_stays_online(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probes = 0

    def get(url: str, *, timeout: float) -> requests.Response:
        nonlocal probes
        probes += 1
        reply = requests.Response()
        reply.status_code = 200
        info = json.dumps({**wled_info(3), "brand": "WLED", "name": "CUT"}).encode()
        reply.raw = io.BytesIO(info.replace(b"CUT", b"K\xc3"))
        return reply

    monkeypatch.setattr("ledfx.utils.WLED._http", http_answered_by(get))
    monkeypatch.setattr("ledfx.devices.wled.WLED_PROBE_PERIOD_S", 0.02)
    device = wled("DDP")
    with (
        udp_receiver() as receiver,
        patch("ledfx.devices.wled.WLED", WLED),
    ):
        device.sync_modes.ddp.port = receiver.getsockname()[1]
        device.activate()
        async with asyncio.timeout(2):
            while probes < 3:
                await asyncio.sleep(0.01)
        assert device.online
        assert device.pixel_count == 3
    await device.async_shutdown()


async def test_a_wled_that_answers_slowly_is_probed_and_stays_online(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    json_api = SlowJSONAPI(led_count=3)
    monkeypatch.setattr("ledfx.utils.WLED._http", http_answered_by(json_api.get))
    device = wled("DDP")
    # The real JSON API helper, in place of the module's fake, over the
    # slow requests.get. Patched for the test alone: the fake is put back
    # after it.
    with patch("ledfx.devices.wled.WLED", WLED):
        await device.async_initialize()
        assert device.pixel_count == 3
        device.activate()
        async with asyncio.timeout(2):
            # Probed again as it is wanted: that probe answers too.
            while len(json_api.timeouts) < 2:
                await asyncio.sleep(0.01)
        await settle(device)
        assert device.online
    await device.async_shutdown()
