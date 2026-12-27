"""Nanoleaf's TCP mode sends each frame as an HTTP PUT. The render thread
only hands the newest frame to the loop, which awaits one PUT at a time,
so a slow panel never holds up rendering (#2185)."""

import asyncio
import threading
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch

import aiohttp
import numpy as np
import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.devices import DeviceManager
from ledfx.devices.nanoleaf import NanoleafDevice, NanoleafTcpOutput
from ledfx.devices.output_supervisor import OpenAttempt
from ledfx.events import DevicesUpdatedEvent
from ledfx.loop_thread import Generation
from ledfx.virtuals import Virtual
from tests.test_utilities.device_context import (
    TestDeviceContext,
    context_of_core,
    device_context_parts,
)
from tests.test_utilities.device_output import reason_offline, settle
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_nanoleaf import (
    MOVED_ADDRESS,
    TOKEN,
    FakeNanoleaf,
    running_nanoleaf,
)
from tests.test_utilities.virtuals_core import (
    add_virtual,
    install_virtuals,
    no_render,
    stop_virtuals,
)


def panel_config(panel: FakeNanoleaf) -> dict[str, object]:
    return {
        "name": "panels",
        "ip_address": "127.0.0.1",
        "port": panel.port,
        "auth_token": TOKEN,
        "sync_mode": "TCP",
        "model": "NL22",
        "pixel_layout": [{"panelId": 7}],
        "pixel_count": 1,
    }


def anim_data(red: int) -> str:
    """The animData of a one-panel frame (panel 7) in this color."""
    return f"1 7 1 {red} 0 0 0 0"


def frame(red: int) -> np.ndarray:
    return np.array([[red, 0, 0]])


@pytest.fixture
async def panel() -> AsyncIterator[FakeNanoleaf]:
    async with running_nanoleaf() as fake_panel:
        yield fake_panel


@pytest.fixture
async def context() -> AsyncIterator[TestDeviceContext]:
    """A device context on the running loop with a real executor."""
    executor = ThreadPoolExecutor(max_workers=2)
    yield device_context_parts(executor=executor)
    executor.shutdown(wait=True)


@pytest.fixture
async def device(
    context: TestDeviceContext, panel: FakeNanoleaf
) -> AsyncIterator[NanoleafDevice]:
    config = NanoleafDevice.Config.model_validate(panel_config(panel))
    panels = NanoleafDevice(context.context, config)
    panels.activate()
    await settle(panels)
    assert panels.online
    yield panels
    await panels.async_shutdown()


async def wait_for_the_streaming_command(panel: FakeNanoleaf) -> None:
    async with asyncio.timeout(2):
        while "command" not in panel.history:
            await asyncio.sleep(0.01)


async def wait_for_the_sync_mode(device: NanoleafDevice, sync_mode: str) -> None:
    async with asyncio.timeout(2):
        while device.config.sync_mode != sync_mode:
            await asyncio.sleep(0.01)


async def wait_until_offline(device: NanoleafDevice) -> None:
    async with asyncio.timeout(2):
        while device.online:
            await asyncio.sleep(0.01)


def flush_on_a_render_thread(device: NanoleafDevice, red: int) -> threading.Thread:
    render = threading.Thread(target=device.flush, args=(frame(red),), name="render")
    render.start()
    return render


async def test_a_slow_panel_does_not_hold_up_the_render_thread(
    device: NanoleafDevice, panel: FakeNanoleaf
) -> None:
    panel.release_frames.clear()
    render = flush_on_a_render_thread(device, 17)
    await asyncio.wait_for(panel.frame_started.wait(), 2)
    await asyncio.to_thread(render.join, 2)
    assert not render.is_alive()
    panel.release_frames.set()
    await panel.wait_for_frames(1)
    assert panel.frames == [anim_data(17)]


async def test_frames_flushed_during_a_slow_put_coalesce_to_the_newest(
    device: NanoleafDevice, panel: FakeNanoleaf
) -> None:
    """At most one PUT is in flight: frames flushed meanwhile replace each
    other, and only the newest is sent when it ends."""
    panel.release_frames.clear()
    flush_on_a_render_thread(device, 1).join(2)
    await asyncio.wait_for(panel.frame_started.wait(), 2)
    later_flushes_returned = threading.Event()

    def flush_three_more() -> None:
        for red in (2, 3, 4):
            device.flush(frame(red))
        later_flushes_returned.set()

    threading.Thread(target=flush_three_more, name="render").start()
    returned_while_put_in_flight = await asyncio.to_thread(
        later_flushes_returned.wait, 1
    )
    panel.release_frames.set()
    await panel.wait_for_frames(2)
    await asyncio.sleep(0.05)
    assert returned_while_put_in_flight
    assert panel.frames == [anim_data(1), anim_data(4)]


@pytest.mark.parametrize(
    "failure",
    ["timeout", "bad request", "redirect", "revoked token", "dropped connection"],
)
async def test_a_failed_tcp_frame_takes_the_device_offline(
    context: TestDeviceContext,
    device: NanoleafDevice,
    panel: FakeNanoleaf,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    if failure == "timeout":
        # Not for the others: a busy machine needs longer for an answer.
        monkeypatch.setattr("ledfx.devices.nanoleaf.SHORT_REQUEST_TIMEOUT_S", 0.1)
        panel.release_frames.clear()
    elif failure == "bad request":
        panel.frame_status = 400
    elif failure == "redirect":
        panel.frame_status = 302
    elif failure == "revoked token":
        panel.frame_status = 401
    else:
        panel.drop_frame = anim_data(9)
    flush_on_a_render_thread(device, 9).join(2)
    await wait_until_offline(device)
    assert (
        reason_offline(device)
        == {
            "timeout": "The connection to 127.0.0.1 was lost.",
            "bad request": "The Nanoleaf refused what LedFx sent.",
            "redirect": "The Nanoleaf refused what LedFx sent.",
            "revoked token": "The Nanoleaf no longer accepts LedFx.",
            "dropped connection": "The connection to 127.0.0.1 was lost.",
        }[failure]
    )
    # Still wanted: the output reopens with backoff.
    assert device.is_active()
    fired_events = context.events.fired
    assert any(isinstance(event, DevicesUpdatedEvent) for event in fired_events)


async def flush_and_wait_for_the_answer(
    device: NanoleafDevice, panel: FakeNanoleaf, status: int
) -> None:
    """Flush a frame that the panel answers with this HTTP status."""
    panel.frame_status = status
    arrived = len(panel.frames)
    flush_on_a_render_thread(device, 9).join(2)
    await panel.wait_for_frames(arrived + 1)
    await asyncio.sleep(0.02)


async def test_a_busy_panel_that_refuses_some_frames_stays_online(
    device: NanoleafDevice, panel: FakeNanoleaf
) -> None:
    for status in (503, 503, 204, 503, 503, 204):
        await flush_and_wait_for_the_answer(device, panel, status)
        assert device.online
    assert len(panel.frames) == 6


async def test_a_panel_that_refuses_three_frames_in_a_row_is_offline(
    device: NanoleafDevice, panel: FakeNanoleaf
) -> None:
    for _ in range(3):
        assert device.online
        await flush_and_wait_for_the_answer(device, panel, 503)
    await wait_until_offline(device)
    assert device.is_active()


async def test_an_unexpected_failure_to_send_reopens_the_output(
    device: NanoleafDevice, panel: FakeNanoleaf, caplog: pytest.LogCaptureFixture
) -> None:
    """The task that sends the frames ends with it: nothing would be sent
    any more, with the device still shown online."""
    with patch(
        "ledfx.devices.nanoleaf.put_tcp_frame", side_effect=RuntimeError("a bug")
    ):
        flush_on_a_render_thread(device, 9).join(2)
        await wait_until_offline(device)
    assert device.is_active()
    assert "a bug" in caplog.text


async def test_a_frame_waiting_when_the_device_stops_is_not_sent(
    device: NanoleafDevice, panel: FakeNanoleaf
) -> None:
    panel.release_frames.clear()
    flush_on_a_render_thread(device, 1).join(2)
    await asyncio.wait_for(panel.frame_started.wait(), 2)
    flush_on_a_render_thread(device, 2).join(2)
    device.deactivate()
    panel.release_frames.set()
    await panel.wait_for_frames(1)
    await asyncio.sleep(0.05)
    assert panel.frames == [anim_data(1)]


async def test_a_failure_from_before_a_reactivation_leaves_the_device_online(
    device: NanoleafDevice, panel: FakeNanoleaf
) -> None:
    """A PUT sent before the device was stopped and started again times
    out: that concerns the closed output, so the new one stays online."""
    panel.release_frames.clear()
    with patch("ledfx.devices.nanoleaf.SHORT_REQUEST_TIMEOUT_S", 0.2):
        flush_on_a_render_thread(device, 1).join(2)
        await asyncio.wait_for(panel.frame_started.wait(), 2)
        device.deactivate()
        await settle(device)
        device.activate()
        await settle(device)
    assert device.is_active()
    assert device.online


async def test_a_frame_waiting_when_the_address_changes_is_not_sent(
    device: NanoleafDevice, panel: FakeNanoleaf
) -> None:
    """A frame flushed for the old address is not sent to the new one."""
    panel.release_frames.clear()
    flush_on_a_render_thread(device, 1).join(2)
    await asyncio.wait_for(panel.frame_started.wait(), 2)
    flush_on_a_render_thread(device, 2).join(2)
    device.update_config({"ip_address": MOVED_ADDRESS})
    panel.release_frames.set()
    await panel.wait_for_frames(1)
    await asyncio.sleep(0.05)
    assert panel.frames == [anim_data(1)]
    sent = [request for request in panel.requests if request.method == "PUT"]
    assert {request.host for request in sent} == {f"127.0.0.1:{panel.port}"}


@pytest.fixture
async def core_with_virtuals(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[MagicMock]:
    """The real virtuals and device registry, with deactivate to black on,
    the running loop and a real executor."""
    monkeypatch.setattr(Virtual, "draw_frame", no_render)
    fake_core = install_virtuals(fake_ledfx({"flush_on_deactivate": True}))
    fake_core.loop = asyncio.get_running_loop()
    fake_core.thread_executor = ThreadPoolExecutor(max_workers=2)
    fake_core.devices = DeviceManager(fake_core, context_of_core(fake_core))
    yield fake_core
    stop_virtuals(fake_core)
    fake_core.thread_executor.shutdown(wait=True)


async def test_the_black_frame_sent_when_the_last_virtual_stops_reaches_the_panel(
    core_with_virtuals: MagicMock, panel: FakeNanoleaf
) -> None:
    core = core_with_virtuals
    core.devices.create(
        id="panels",
        type="nanoleaf",
        config=panel_config(panel),
        context=context_of_core(core),
    )
    strip = add_virtual(
        core,
        "strip",
        "strip",
        [["panels", 0, 0, False]],
        effect={"type": "single_color", "config": {}},
    )
    strip.take_transition("None", 0)
    device = core.devices.get("panels")
    await settle(device)
    strip.flush(np.full((1, 3), 200.0))
    await panel.wait_for_frames(1)

    core.virtuals.set_active(VirtualId("strip"), False)

    assert not device.is_active()
    await panel.wait_for_frames(2)
    white = "1 7 1 200 200 200 0 0"
    assert panel.frames == [white, anim_data(0)]
    await device.async_shutdown()


async def test_shutdown_waits_for_the_last_black_frame(
    device: NanoleafDevice, panel: FakeNanoleaf
) -> None:
    """At shutdown the virtuals send black, the devices stop, then each
    device drains its own work before the core stops the executor."""
    device.flush(frame(0))
    device.deactivate()
    await device.async_shutdown()
    assert panel.frames == [anim_data(0)]


async def test_the_black_frame_is_sent_after_a_failed_lit_frame(
    device: NanoleafDevice, panel: FakeNanoleaf
) -> None:
    """The panel drops the connection of the lit frame in flight when the
    device stops: the black frame flushed before the stop is still sent
    after it."""
    panel.release_frames.clear()
    panel.drop_frame = anim_data(1)
    flush_on_a_render_thread(device, 1).join(2)
    await asyncio.wait_for(panel.frame_started.wait(), 2)
    device.flush(frame(0))
    device.deactivate()
    panel.release_frames.set()
    await panel.wait_for_frames(1)
    # Nothing is left to send: the device stops at once.
    async with asyncio.timeout(1):
        await device.async_shutdown()
    assert panel.frames == [anim_data(0)]


async def test_no_tcp_frame_reaches_the_panel_after_the_udp_command(
    device: NanoleafDevice, panel: FakeNanoleaf
) -> None:
    panel.release_frames.clear()
    flush_on_a_render_thread(device, 1).join(2)
    await asyncio.wait_for(panel.frame_started.wait(), 2)
    switch = asyncio.create_task(
        asyncio.to_thread(device.update_config, {"sync_mode": "UDP"})
    )
    await wait_for_the_sync_mode(device, "UDP")
    # A frame rendered during the switch must not go out over TCP.
    flush_on_a_render_thread(device, 2).join(2)
    panel.release_frames.set()
    await switch
    await wait_for_the_streaming_command(panel)
    await asyncio.sleep(0.05)
    assert panel.history == ["frame", "command"]
    assert panel.frames == [anim_data(1)]


async def test_a_lit_frame_taken_after_the_output_went_stale_is_dropped() -> None:
    generation = Generation()
    attempt = OpenAttempt(generation.current())
    async with aiohttp.ClientSession() as session:
        output = NanoleafTcpOutput(
            session,
            "http://127.0.0.1:16021/api/v1/token",
            2,
            (7,),
            asyncio.get_running_loop(),
            attempt,
        )
        output.send(frame(1))
        # A config change: the output is out of date, though not closed yet.
        generation.next()
        assert output.take_waiting_frame() is None
        # The black frame that darkens the panel still goes.
        output.send(frame(0))
        black = output.take_waiting_frame()
        assert black is not None and black.is_black
