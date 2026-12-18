"""Nanoleaf's TCP mode sends each frame as an HTTP PUT. The render thread
only hands the newest frame to the loop, which sends one PUT at a time in
the executor, so a slow panel never holds up rendering (#2185)."""

import asyncio
import threading
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
import requests

from ledfx.devices.nanoleaf import NanoleafDevice
from ledfx.events import Event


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
        self._loop.call_soon_threadsafe(self.received.set)
        return response(self.reply_status)

    async def wait_for_frames(self, count: int) -> None:
        while len(self.sent) < count:
            self.received.clear()
            await asyncio.wait_for(self.received.wait(), 2)


@pytest.fixture
async def device() -> AsyncIterator[NanoleafDevice]:
    core = MagicMock()
    core.loop = asyncio.get_running_loop()
    core.thread_executor = ThreadPoolExecutor(max_workers=2)
    config = NanoleafDevice.Config.model_validate(
        {
            "name": "panels",
            "ip_address": "127.0.0.1",
            "sync_mode": "TCP",
            "model": "NL22",
            "pixel_layout": [{"panelId": 7}],
            "pixel_count": 1,
        }
    )
    panels = NanoleafDevice(core, config)
    panels.activate()
    assert panels.is_active()
    yield panels
    panels.deactivate()
    core.thread_executor.shutdown(wait=True)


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
    device: NanoleafDevice, failure: str
) -> None:
    loop = asyncio.get_running_loop()
    went_offline = asyncio.Event()

    def put(
        url: str, *, json: dict[str, dict[str, object]], timeout: float
    ) -> requests.Response:
        if failure == "timeout":
            raise requests.ReadTimeout("no reply")
        return response(400)

    def offline_event_fired(event: Event) -> None:
        loop.call_soon_threadsafe(went_offline.set)

    device._ledfx.events.fire_event.side_effect = offline_event_fired
    with patch("ledfx.devices.nanoleaf.requests.put", side_effect=put):
        flush_on_a_render_thread(device, 9).join(2)
        await asyncio.wait_for(went_offline.wait(), 2)
    assert not device.is_active()
    assert not device.is_online()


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
