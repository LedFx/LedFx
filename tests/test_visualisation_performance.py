"""Virtuals and devices preview through the core-owned sampler."""

import base64
import threading
from collections.abc import Iterator
from typing import cast
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.core import LedFxCore
from ledfx.devices import Device, DeviceManager
from ledfx.events import (
    BaseConfigUpdateEvent,
    DeviceUpdateEvent,
    Event,
    Events,
    VisualisationUpdateEvent,
)
from ledfx.preview import CoreDeviceFrames, PreviewSampler
from ledfx.virtuals import Virtual, VirtualManager
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import core_device_frames, fake_ledfx
from tests.test_utilities.fake_loop import FakeLoop


@pytest.fixture
def ledfx() -> Iterator[MagicMock]:
    core = fake_ledfx()
    core.loop = FakeLoop()
    core.events = Events(core)
    core.devices.get.return_value = None
    LedFxCore.setup_visualisation_events(cast(LedFxCore, core))
    core.virtuals = VirtualManager(core, core_device_frames(core))
    yield core


def watch(ledfx: MagicMock) -> list[VisualisationUpdateEvent]:
    received: list[VisualisationUpdateEvent] = []
    ledfx.events.add_listener(received.append, Event.VISUALISATION_UPDATE)
    return received


def make_virtual(ledfx: MagicMock, pixel_count: int = 10) -> Virtual:
    virtual = ledfx.virtuals.create(id="strip", config={"name": "strip"}, ledfx=ledfx)
    virtual.update_segments([["gap", 0, pixel_count - 1, False]])
    return virtual


def make_device(ledfx: MagicMock) -> tuple[DeviceManager, Device]:
    devices = DeviceManager(ledfx, context_of_core(ledfx))
    ledfx.devices = devices
    device = devices.create(
        id="lamp",
        type="dummy",
        config={"name": "lamp", "pixel_count": 4},
        context=context_of_core(ledfx),
    )
    assert isinstance(device, Device)
    # No public way to elect a priority virtual without starting a renderer.
    device._virtuals_objs = [MagicMock(id="strip", refresh_rate=60)]
    device.activate()
    return devices, device


def virtual_on_lamp(ledfx: MagicMock) -> Virtual:
    """The virtual "strip" over all four pixels of make_device's "lamp"."""
    virtual = ledfx.virtuals.create(id="strip", config={"name": "strip"}, ledfx=ledfx)
    virtual.update_segments([["lamp", 0, 3, False]])
    return virtual


def zeroing_flush(data: np.ndarray) -> None:
    data[:] = 0  # some senders convert the frame in place


def rgb(event: VisualisationUpdateEvent) -> bytes:
    return base64.b64decode(cast(str, event.pixels))


def test_core_owns_sampler_and_registers_no_raw_listeners(ledfx: MagicMock):
    sampler = ledfx.preview_sampler
    assert isinstance(sampler, PreviewSampler)
    assert not ledfx.events.has_listeners(Event.VIRTUAL_UPDATE)
    assert not ledfx.events.has_listeners(Event.DEVICE_UPDATE)

    # Preview config is read when encoding; changing it keeps the sampler.
    LedFxCore.handle_base_configuration_update(
        cast(LedFxCore, ledfx), BaseConfigUpdateEvent({"visualisation_fps": 60})
    )
    assert ledfx.preview_sampler is sampler
    assert not ledfx.events.has_listeners(Event.VIRTUAL_UPDATE)


def test_virtual_preview_is_an_owned_copy(ledfx: MagicMock):
    virtual = make_virtual(ledfx)
    received = watch(ledfx)

    virtual.force_frame((10, 20, 30))
    frame = virtual.assembled_frame
    assert frame is not None
    frame[:] = 0  # the renderer reuses its buffer
    ledfx.loop.run_ready()

    assert [event.shape for event in received] == [(1, 10)]
    assert rgb(received[0]) == bytes([10, 20, 30] * 10)


def test_device_preview_copy_precedes_flush(ledfx: MagicMock):
    _, device = make_device(ledfx)
    virtual = virtual_on_lamp(ledfx)
    received = watch(ledfx)

    with patch.object(device, "flush", side_effect=zeroing_flush) as flush:
        virtual.flush(np.full((4, 3), 200.0))
    ledfx.loop.run_ready()

    flush.assert_called_once()
    assert [(event.is_device, event.vis_id) for event in received] == [(True, "lamp")]
    assert rgb(received[0]) == bytes([200] * 12)


def test_deleted_virtual_preview_is_forgotten(ledfx: MagicMock):
    virtual = make_virtual(ledfx)
    received = watch(ledfx)

    virtual.force_frame((10, 20, 30))
    ledfx.virtuals.destroy("strip")
    ledfx.loop.run_ready()

    assert received == []


def test_deleted_device_preview_is_forgotten(ledfx: MagicMock):
    devices, _ = make_device(ledfx)
    virtual = virtual_on_lamp(ledfx)
    received = watch(ledfx)

    virtual.flush(np.full((4, 3), 200.0))
    devices.destroy("lamp")
    ledfx.loop.run_ready()

    assert received == []


def test_update_pixels_returns_the_sent_frame_only_when_asked(ledfx: MagicMock):
    """The priority virtual asks for a copy of the frame the device sends,
    taken before the flush; any other virtual, or one that does not ask,
    gets None."""
    _, device = make_device(ledfx)
    pixels = [(np.full((4, 3), 200.0), 0, 3)]

    with patch.object(device, "flush", side_effect=zeroing_flush):
        not_asked = device.update_pixels("strip", pixels)
        sent = device.update_pixels("strip", pixels, copy_sent_frame=True)
        not_priority = device.update_pixels("other", pixels, copy_sent_frame=True)

    assert not_asked is None
    assert sent is not None
    assert sent.tolist() == [[200.0, 200.0, 200.0]] * 4
    assert not_priority is None


class RecordingDeviceFrames:
    """DeviceFrames for a test: watched or not, and what it was given."""

    def __init__(self, watched: bool) -> None:
        self.watched = watched
        self.published: list[tuple[str, list[list[float]]]] = []

    def wanted(self, device_id: str) -> bool:
        return self.watched

    def publish(self, device_id: str, frame: NDArray[np.float64]) -> None:
        self.published.append((device_id, frame.tolist()))


def lamp_virtual_publishing_to(
    ledfx: MagicMock, device_frames: RecordingDeviceFrames
) -> Virtual:
    """virtual_on_lamp, its device frames going to device_frames."""
    ledfx.virtuals = VirtualManager(ledfx, device_frames)
    return virtual_on_lamp(ledfx)


def test_a_watched_device_frame_is_published_as_sent(ledfx: MagicMock):
    """The frame the device sent reaches DeviceFrames once, as it was
    before the flush."""
    _, device = make_device(ledfx)
    device_frames = RecordingDeviceFrames(watched=True)
    virtual = lamp_virtual_publishing_to(ledfx, device_frames)

    with patch.object(device, "flush", side_effect=zeroing_flush):
        virtual.flush(np.full((4, 3), 200.0))

    assert device_frames.published == [("lamp", [[200.0, 200.0, 200.0]] * 4)]


def test_no_copy_of_the_sent_frame_is_taken_when_nothing_listens(
    ledfx: MagicMock,
):
    """With nothing watching the device's frames, the virtual asks the
    device for no copy, so no frame is copied per flush, and publishes
    nothing."""
    _, device = make_device(ledfx)
    device_frames = RecordingDeviceFrames(watched=False)
    virtual = lamp_virtual_publishing_to(ledfx, device_frames)

    with patch.object(
        device, "update_pixels", wraps=device.update_pixels
    ) as update_pixels:
        virtual.flush(np.full((4, 3), 200.0))

    update_pixels.assert_called_once()
    assert update_pixels.call_args.kwargs["copy_sent_frame"] is False
    assert device_frames.published == []


def test_core_device_frames_are_unwanted_with_no_watcher(ledfx: MagicMock):
    """No preview subscriber and no DEVICE_UPDATE listener: no copy."""
    device_frames = CoreDeviceFrames(ledfx.preview_sampler, ledfx.events)

    assert device_frames.wanted("lamp") is False


def test_a_device_alone_publishes_no_preview(ledfx: MagicMock):
    """The virtual that owns the frame publishes it, not the device."""
    _, device = make_device(ledfx)
    received = watch(ledfx)

    device.update_pixels("strip", [(np.full((4, 3), 200.0), 0, 3)])
    ledfx.loop.run_ready()

    assert received == []


def test_a_send_holds_up_no_other_light_on_the_device(ledfx: MagicMock):
    """Two lights on one device can be drawn side by side."""
    _, device = make_device(ledfx)
    device._virtuals_objs = [
        *device._virtuals_objs,
        MagicMock(id="other", refresh_rate=1),
    ]
    sent: list[NDArray[np.float64]] = []

    def draw_other() -> None:
        device.update_pixels("other", [(np.full((2, 3), 100.0), 2, 3)])

    def flush(frame: NDArray[np.float64]) -> None:
        sent.append(frame.copy())
        with device.device_lock:  # as a send has it
            other = threading.Thread(target=draw_other, daemon=True)
            other.start()
            other.join(5)
            assert not other.is_alive()

    with patch.object(device, "flush", side_effect=flush):
        for _ in range(2):
            device.update_pixels("strip", [(np.full((2, 3), 200.0), 0, 1)])

    assert [frame[:, 0].tolist() for frame in sent] == [
        [200, 200, 0, 0],
        [200, 200, 100, 100],
    ]


def test_device_update_event_carries_the_frame_before_the_flush(ledfx: MagicMock):
    """Behaviour change: DeviceUpdateEvent carried the device's buffer after
    the flush, which a sender may have converted in place. It now carries
    the copy taken before the flush, the frame the preview shows."""
    _, device = make_device(ledfx)
    virtual = virtual_on_lamp(ledfx)
    fired: list[DeviceUpdateEvent] = []
    ledfx.events.add_listener(fired.append, Event.DEVICE_UPDATE)

    with patch.object(device, "flush", side_effect=zeroing_flush):
        virtual.flush(np.full((4, 3), 200.0))
    ledfx.loop.run_ready()

    assert [event.device_id for event in fired] == ["lamp"]
    assert fired[0].pixels.tolist() == [[200.0, 200.0, 200.0]] * 4
