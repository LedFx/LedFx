"""Nanoleaf's TCP mode sends each frame as an HTTP PUT. The render thread
only hands the newest frame to the loop, which sends one PUT at a time in
the executor, so a slow panel never holds up rendering (#2185)."""

import asyncio
import threading
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
import requests

from ledfx.configuration.fields import VirtualIdStr
from ledfx.devices import DeviceManager
from ledfx.devices.nanoleaf import NanoleafDevice, NanoleafTcpOutput
from ledfx.devices.output_supervisor import OpenAttempt
from ledfx.events import DevicesUpdatedEvent
from ledfx.loop_thread import Generation
from ledfx.virtuals import Virtual
from tests.test_utilities.device_output import settle
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import (
    add_virtual,
    install_virtuals,
    no_render,
    stop_virtuals,
)

PANEL_CONFIG: dict[str, object] = {
    "name": "panels",
    "ip_address": "127.0.0.1",
    "sync_mode": "TCP",
    "model": "NL22",
    "pixel_layout": [{"panelId": 7}],
    "pixel_count": 1,
}


def anim_data(red: int) -> str:
    """The animData of a one-panel frame (panel 7) in this colour."""
    return f"1 7 1 {red} 0 0 0 0"


def frame(red: int) -> np.ndarray:
    return np.array([[red, 0, 0]])


def response(status_code: int) -> requests.Response:
    reply = requests.Response()
    reply.status_code = status_code
    return reply


class Panel:
    """A fake requests.put that records each frame and the thread it was
    sent from, and can hold a PUT until the test releases it."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self.sent: list[str] = []
        self.urls: list[str] = []
        self.threads: list[threading.Thread] = []
        self.put_started = threading.Event()
        self.release = threading.Event()
        self.release.set()
        self.reply_status = 200
        self.received = asyncio.Event()

    def put(
        self, url: str, *, json: dict[str, dict[str, object]], timeout: float
    ) -> requests.Response:
        self.threads.append(threading.current_thread())
        self.put_started.set()
        assert self.release.wait(2)
        self.sent.append(str(json["write"]["animData"]))
        self.urls.append(url)
        self._loop.call_soon_threadsafe(self.received.set)
        return response(self.reply_status)

    async def wait_for_frames(self, count: int) -> None:
        while len(self.sent) < count:
            self.received.clear()
            await asyncio.wait_for(self.received.wait(), 2)


@pytest.fixture
async def core() -> AsyncIterator[MagicMock]:
    """A fake core with the running loop and a real executor."""
    fake_core = MagicMock()
    fake_core.loop = asyncio.get_running_loop()
    fake_core.thread_executor = ThreadPoolExecutor(max_workers=2)
    yield fake_core
    fake_core.thread_executor.shutdown(wait=True)


@pytest.fixture
async def device(core: MagicMock) -> AsyncIterator[NanoleafDevice]:
    config = NanoleafDevice.Config.model_validate(PANEL_CONFIG)
    panels = NanoleafDevice(core, config)
    panels.activate()
    await settle(panels)
    assert panels.online
    yield panels
    await panels.async_shutdown()


async def wait_until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(2):
        while not condition():
            await asyncio.sleep(0.01)


async def wait_until_offline(device: NanoleafDevice) -> None:
    async with asyncio.timeout(2):
        while device.online:
            await asyncio.sleep(0.01)


def flush_on_a_render_thread(device: NanoleafDevice, red: int) -> threading.Thread:
    render = threading.Thread(target=device.flush, args=(frame(red),), name="render")
    render.start()
    return render


async def test_a_tcp_frame_is_sent_off_the_render_thread(
    device: NanoleafDevice,
) -> None:
    panel = Panel(asyncio.get_running_loop())
    with patch("ledfx.devices.nanoleaf.requests.put", side_effect=panel.put):
        render = flush_on_a_render_thread(device, 17)
        render.join(2)
        await panel.wait_for_frames(1)
    assert panel.sent == [anim_data(17)]
    assert panel.threads[0] is not render


async def test_frames_flushed_during_a_slow_put_coalesce_to_the_newest(
    device: NanoleafDevice,
) -> None:
    """At most one PUT is in flight: frames flushed meanwhile replace each
    other, and only the newest is sent when it ends."""
    panel = Panel(asyncio.get_running_loop())
    panel.release.clear()
    with patch("ledfx.devices.nanoleaf.requests.put", side_effect=panel.put):
        flush_on_a_render_thread(device, 1).join(2)
        assert await asyncio.to_thread(panel.put_started.wait, 2)
        later_flushes_returned = threading.Event()

        def flush_three_more() -> None:
            for red in (2, 3, 4):
                device.flush(frame(red))
            later_flushes_returned.set()

        threading.Thread(target=flush_three_more, name="render").start()
        returned_while_put_in_flight = await asyncio.to_thread(
            later_flushes_returned.wait, 1
        )
        panel.release.set()
        await panel.wait_for_frames(2)
        await asyncio.sleep(0.05)
    assert returned_while_put_in_flight
    assert panel.sent == [anim_data(1), anim_data(4)]


@pytest.mark.parametrize("failure", ["timeout", "bad request"])
async def test_a_failed_tcp_frame_takes_the_device_offline(
    core: MagicMock, device: NanoleafDevice, failure: str
) -> None:
    def put(
        url: str, *, json: dict[str, dict[str, object]], timeout: float
    ) -> requests.Response:
        if failure == "timeout":
            raise requests.ReadTimeout("no reply")
        return response(400)

    with patch("ledfx.devices.nanoleaf.requests.put", side_effect=put):
        flush_on_a_render_thread(device, 9).join(2)
        await wait_until_offline(device)
    # Still wanted: the output reopens with backoff.
    assert device.is_activation_requested()
    fired_events = [call.args[0] for call in core.events.fire_event.call_args_list]
    assert any(isinstance(event, DevicesUpdatedEvent) for event in fired_events)


async def test_a_frame_waiting_when_the_device_stops_is_not_sent(
    device: NanoleafDevice,
) -> None:
    panel = Panel(asyncio.get_running_loop())
    panel.release.clear()
    with patch("ledfx.devices.nanoleaf.requests.put", side_effect=panel.put):
        flush_on_a_render_thread(device, 1).join(2)
        assert await asyncio.to_thread(panel.put_started.wait, 2)
        flush_on_a_render_thread(device, 2).join(2)
        device.deactivate()
        panel.release.set()
        await panel.wait_for_frames(1)
        await asyncio.sleep(0.05)
    assert panel.sent == [anim_data(1)]


async def test_a_failure_from_before_a_reactivation_leaves_the_device_online(
    device: NanoleafDevice,
) -> None:
    """A PUT sent before the device was stopped and started again fails:
    that concerns the closed output, so the new one stays online."""
    put_started, put_may_fail = threading.Event(), threading.Event()

    def put(
        url: str, *, json: dict[str, dict[str, object]], timeout: float
    ) -> requests.Response:
        put_started.set()
        assert put_may_fail.wait(2)
        raise requests.ReadTimeout("no reply")

    with patch("ledfx.devices.nanoleaf.requests.put", side_effect=put):
        flush_on_a_render_thread(device, 1).join(2)
        assert await asyncio.to_thread(put_started.wait, 2)
        device.deactivate()
        put_may_fail.set()
        await settle(device)
        device.activate()
        await settle(device)
    assert device.is_activation_requested()
    assert device.online


async def test_a_frame_waiting_when_the_address_changes_is_not_sent(
    device: NanoleafDevice,
) -> None:
    """A frame flushed for the old address is not sent to the new one."""
    panel = Panel(asyncio.get_running_loop())
    panel.release.clear()
    with patch("ledfx.devices.nanoleaf.requests.put", side_effect=panel.put):
        flush_on_a_render_thread(device, 1).join(2)
        assert await asyncio.to_thread(panel.put_started.wait, 2)
        flush_on_a_render_thread(device, 2).join(2)
        device.update_config({"ip_address": "127.0.0.2"})
        panel.release.set()
        await panel.wait_for_frames(1)
        await asyncio.sleep(0.05)
    assert panel.sent == [anim_data(1)]
    assert panel.urls == [device.url(None, IPv4Address("127.0.0.1")) + "/effects"]


@pytest.fixture
async def core_with_virtuals(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[MagicMock]:
    """The real virtuals and device registry, with deactivate to black on,
    the running loop and a real executor."""
    monkeypatch.setattr(Virtual, "thread_function", no_render)
    fake_core = install_virtuals(fake_ledfx({"flush_on_deactivate": True}))
    fake_core.loop = asyncio.get_running_loop()
    fake_core.thread_executor = ThreadPoolExecutor(max_workers=2)
    fake_core.devices = DeviceManager(fake_core)
    yield fake_core
    stop_virtuals(fake_core)
    fake_core.thread_executor.shutdown(wait=True)


async def test_the_black_frame_sent_when_the_last_virtual_stops_reaches_the_panel(
    core_with_virtuals: MagicMock,
) -> None:
    core = core_with_virtuals
    core.devices.create(id="panels", type="nanoleaf", config=PANEL_CONFIG, ledfx=core)
    strip = add_virtual(
        core,
        "strip",
        "strip",
        [["panels", 0, 0, False]],
        effect={"type": "singleColor", "config": {}},
    )
    await settle(core.devices.get("panels"))
    panel = Panel(asyncio.get_running_loop())
    with patch("ledfx.devices.nanoleaf.requests.put", side_effect=panel.put):
        strip.flush(np.full((1, 3), 200.0))
        await panel.wait_for_frames(1)

        core.virtuals.set_active(VirtualIdStr("strip"), False)

        assert not core.devices.get("panels").is_active()
        await panel.wait_for_frames(2)
    white = "1 7 1 200 200 200 0 0"
    assert panel.sent == [white, anim_data(0)]


async def test_shutdown_waits_for_the_last_black_frame(
    device: NanoleafDevice,
) -> None:
    """At shutdown the virtuals send black, the devices stop, then each
    device drains its own work before the core stops the executor."""
    panel = Panel(asyncio.get_running_loop())
    with patch("ledfx.devices.nanoleaf.requests.put", side_effect=panel.put):
        device.flush(frame(0))
        device.deactivate()
        await device.async_shutdown()
        assert panel.sent == [anim_data(0)]


async def test_the_black_frame_is_sent_after_a_failed_lit_frame(
    device: NanoleafDevice,
) -> None:
    """The lit frame in flight when the device stops fails to connect:
    the black frame flushed before the stop is still sent after it."""
    panel = Panel(asyncio.get_running_loop())
    lit_frame_may_fail = threading.Event()

    def put(
        url: str, *, json: dict[str, dict[str, object]], timeout: float
    ) -> requests.Response:
        if json["write"]["animData"] == anim_data(1):
            panel.put_started.set()
            assert lit_frame_may_fail.wait(2)
            raise requests.ConnectionError("connection reset")
        return panel.put(url, json=json, timeout=timeout)

    with patch("ledfx.devices.nanoleaf.requests.put", side_effect=put):
        flush_on_a_render_thread(device, 1).join(2)
        assert await asyncio.to_thread(panel.put_started.wait, 2)
        device.flush(frame(0))
        device.deactivate()
        lit_frame_may_fail.set()
        await panel.wait_for_frames(1)
        # Nothing is left to send: the device stops at once.
        async with asyncio.timeout(1):
            await device.async_shutdown()
    assert panel.sent == [anim_data(0)]


class SwitchingPanel:
    """A fake requests.put that records, in order, when a TCP frame's PUT
    starts and ends and when the UDP streaming command arrives. The first
    TCP frame's PUT waits until the test releases it."""

    def __init__(self) -> None:
        self.history: list[str] = []
        self.tcp_put_started = threading.Event()
        self.release_tcp_put = threading.Event()

    def put(
        self, url: str, *, json: dict[str, dict[str, object]], timeout: float
    ) -> requests.Response:
        if json["write"]["animType"] == "extControl":
            self.history.append("udp command")
            return response(200)
        self.history.append("tcp frame sent")
        self.tcp_put_started.set()
        assert self.release_tcp_put.wait(2)
        self.history.append("tcp frame arrived")
        return response(200)


async def test_no_tcp_frame_reaches_the_panel_after_the_udp_command(
    device: NanoleafDevice,
) -> None:
    panel = SwitchingPanel()
    with patch("ledfx.devices.nanoleaf.requests.put", side_effect=panel.put):
        flush_on_a_render_thread(device, 1).join(2)
        assert await asyncio.to_thread(panel.tcp_put_started.wait, 2)
        switch = asyncio.create_task(
            asyncio.to_thread(device.update_config, {"sync_mode": "UDP"})
        )
        await asyncio.sleep(0.1)
        # A frame rendered during the switch must not go out over TCP.
        flush_on_a_render_thread(device, 2).join(2)
        panel.release_tcp_put.set()
        await switch
        async with asyncio.timeout(2):
            while "udp command" not in panel.history:
                await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)
    assert panel.history == ["tcp frame sent", "tcp frame arrived", "udp command"]


async def test_a_lit_frame_taken_after_the_output_went_stale_is_dropped() -> None:
    generation = Generation()
    attempt = OpenAttempt(generation.current())
    output = NanoleafTcpOutput(
        "http://127.0.0.1:16021/api/v1/token",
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
