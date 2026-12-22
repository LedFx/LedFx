"""A virtual's frames on the drawing thread: a frame never waits for the
virtual's lock, and many lights are drawn on the same few threads."""

import threading
import time
from collections.abc import Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray
from typing_extensions import override

from ledfx.drawing import Drawing
from ledfx.effects.temporal import TemporalEffect
from ledfx.utils import fps_to_sleep_interval
from ledfx.virtuals import LOCK_RETRY_S, Virtual
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import (
    FakeDevice,
    FakeDeviceManager,
    add_virtual,
    install_virtuals,
    stop_virtuals,
)

# Seconds a test waits for a frame before it fails; one that works waits less.
WAIT_S = 10.0
LIGHTS = 40


class RecordingDevice(FakeDevice):
    """Keeps the pixels of each frame sent to it."""

    def __init__(self, ledfx: MagicMock, device_id: str, pixel_count: int) -> None:
        super().__init__(ledfx, device_id, pixel_count)
        self.sent: list[NDArray[np.float64]] = []

    @override
    def update_pixels(
        self, virtual_id: str, data: object, copy_sent_frame: bool = False
    ) -> None:
        super().update_pixels(virtual_id, data, copy_sent_frame)
        assert isinstance(data, list)
        self.sent.append(np.concatenate([pixels for pixels, _, _ in data]))


@pytest.fixture
def core() -> Iterator[MagicMock]:
    """A core whose lights are drawn only when a test calls draw_frame."""
    ledfx = install_virtuals(fake_ledfx())
    ledfx.drawing = MagicMock(spec=Drawing)
    yield ledfx
    stop_virtuals(ledfx)


def red_light(core: MagicMock) -> tuple[Virtual, RecordingDevice]:
    device = RecordingDevice(core, "strip", 8)
    core.devices = FakeDeviceManager(device)
    virtual = add_virtual(
        core,
        "strip",
        "strip",
        [["strip", 0, 7, False]],
        effect={"type": "singleColor", "config": {"color": "#ff0000"}},
    )
    effect = virtual.active_effect
    assert isinstance(effect, TemporalEffect)
    effect.step()  # its colour is worked out in a step
    return virtual, device


def test_a_frame_does_not_wait_for_the_virtuals_lock(core: MagicMock) -> None:
    virtual, device = red_light(core)
    taken, let_go = threading.Event(), threading.Event()

    def hold_the_lock() -> None:
        with virtual.lock:
            taken.set()
            let_go.wait(WAIT_S)

    holder = threading.Thread(target=hold_the_lock)
    holder.start()
    assert taken.wait(WAIT_S)

    started = time.perf_counter()
    assert virtual.draw_frame() == LOCK_RETRY_S
    assert time.perf_counter() - started < 1.0
    assert device.sent == []

    let_go.set()
    holder.join()
    virtual.draw_frame()
    assert len(device.sent) == 1


def test_the_time_a_frame_takes_comes_off_the_pause(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    virtual, _ = red_light(core)
    assemble_frame = virtual.assemble_frame

    def takes_a_while() -> object:
        time.sleep(0.01)
        return assemble_frame()

    monkeypatch.setattr(virtual, "assemble_frame", takes_a_while)

    pause = virtual.draw_frame()

    assert pause is not None
    assert pause <= max(0.001, fps_to_sleep_interval(virtual.refresh_rate) - 0.009)


def test_many_lights_are_drawn_on_two_threads_at_most() -> None:
    core = install_virtuals(fake_ledfx())
    names = [f"strip-{number}" for number in range(LIGHTS)]
    devices = [RecordingDevice(core, name, 8) for name in names]
    core.devices = FakeDeviceManager(*devices)
    threads_before = set(threading.enumerate())
    try:
        for name in names:
            # Rainbow steps on its own, beside the light's frames.
            add_virtual(
                core,
                name,
                name,
                [[name, 0, 7, False]],
                effect={"type": "rainbow", "config": {}},
            )
        give_up_at = time.perf_counter() + WAIT_S
        while not all(device.sent for device in devices):
            assert time.perf_counter() < give_up_at, "not every light was drawn"
            time.sleep(0.01)

        new = [t.name for t in set(threading.enumerate()) - threads_before]
        assert [name for name in new if name.startswith(("Virtual", "Effect"))] == []
        assert core.drawing.thread_count() <= 2
    finally:
        stop_virtuals(core)
        core.drawing.stop(WAIT_S)