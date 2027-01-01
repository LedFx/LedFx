"""A virtual's frames on the drawing thread: a frame never waits for the
virtual's lock, a light whose effect fails goes dark and comes back, and many
lights are drawn on the same few threads."""

import logging
import threading
import time
import timeit
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray
from typing_extensions import override

from ledfx import virtuals
from ledfx.configuration.fields import VirtualId
from ledfx.drawing import Drawing, Drawn, NothingDrawn
from ledfx.effects import EffectRegistry
from ledfx.effects.temporal import TemporalEffect
from ledfx.virtuals import FAILED_FRAMES_BEFORE_DARK, LOCK_RETRY_S, Virtual
from tests.test_clone_lifecycle import capture
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.logged import logged
from tests.test_utilities.virtuals_core import (
    FakeDevice,
    FakeDeviceManager,
    add_virtual,
    cfg,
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


def test_scroll_takes_a_step_in_each_frame_at_60(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Although each wait for the next frame ends a little late."""
    now = 1000.0
    clock = SimpleNamespace(perf_counter=lambda: now, monotonic=lambda: now)
    monkeypatch.setattr(virtuals, "time", clock)
    monkeypatch.setattr(timeit, "default_timer", lambda: now)
    device = RecordingDevice(core, "strip", 64)
    device.max_refresh_rate = 60
    core.devices = FakeDeviceManager(device)
    virtual = add_virtual(core, "strip", "strip", [["strip", 0, 63, False]])
    core.virtuals.set_effect(VirtualId("strip"), "scroll", cfg({"speed": 1}))
    effect = virtual.active_effect
    assert effect is not None
    assert effect.pixels is not None
    due_in = virtual.draw_frame()
    effect._steps_due = 0.03  # a frame that counts as 1 ms shorter does none
    effect.pixels[0] = 255
    lit: list[int] = []
    for late in (0.0009, 0.0, 0.0005, 0.0, 0.0009, 0.0002) * 5:
        assert due_in is not None
        now += due_in + late
        due_in = virtual.draw_frame()
        lit.append(int(effect.pixels.max(axis=1).argmax()))
    assert lit == list(range(1, 31))


@pytest.mark.parametrize("effect_type", sorted(EffectRegistry(fake_ledfx()).classes()))
def test_every_effect_draws_frames(
    core: MagicMock,
    effect_type: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Setting an effect succeeds even if drawing its first frame will fail."""
    monkeypatch.setattr("ledfx.effects.clone.mss.mss", capture)
    device = RecordingDevice(core, "matrix", 64)
    core.devices = FakeDeviceManager(device)
    virtual = add_virtual(core, "matrix", "matrix", [["matrix", 0, 63, False]])
    virtual.replace_config(virtual.config.model_copy(update={"rows": 8}))
    core.virtuals.set_effect(VirtualId("matrix"), effect_type, cfg({}))
    effect = virtual.active_effect
    assert effect is not None
    assert effect.type == effect_type
    assert effect.name == core.effects.classes()[effect_type].NAME

    # Both the virtual and temporal effects catch and log drawing errors.
    with caplog.at_level(logging.ERROR, logger="ledfx"):
        for _ in range(3):
            if isinstance(effect, TemporalEffect):
                effect.step()
            virtual.draw_frame()

    assert not logged(caplog, "ledfx.virtuals", logging.ERROR)
    assert not logged(caplog, "ledfx.effects.temporal", logging.ERROR)
    assert len(device.sent) == 3
    for frame in device.sent:
        assert frame.shape == (64, 3)
        assert np.isfinite(frame).all()


def red_light(core: MagicMock) -> tuple[Virtual, RecordingDevice]:
    device = RecordingDevice(core, "strip", 8)
    core.devices = FakeDeviceManager(device)
    virtual = add_virtual(
        core,
        "strip",
        "strip",
        [["strip", 0, 7, False]],
        effect={"type": "single_color", "config": {"color": "#ff0000"}},
    )
    effect = virtual.active_effect
    assert isinstance(effect, TemporalEffect)
    effect.step()  # its color is worked out in a step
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


def fail(virtual: Virtual, frames: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """Draw this many frames of an effect that raises."""

    def raises() -> None:
        raise RuntimeError("an effect's bug")

    with monkeypatch.context() as patched:
        patched.setattr(virtual.active_effect, "_render", raises)
        for _ in range(frames):
            assert isinstance(virtual.draw_frame(), NothingDrawn)


def test_a_light_whose_effect_keeps_failing_goes_dark_and_comes_back(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    virtual, device = red_light(core)
    assert not isinstance(virtual.draw_frame(), NothingDrawn)
    assert device.sent[-1].any()

    with caplog.at_level(logging.WARNING, logger="ledfx.virtuals"):
        fail(virtual, FAILED_FRAMES_BEFORE_DARK + 2, monkeypatch)

        # Black from the last frame before dark on, and with each one after
        # it: a WLED goes back to its own effect when no frame comes.
        assert len(device.sent) == 1 + 3
        assert not any(frame.any() for frame in device.sent[1:])
        assert len(logged(caplog, "ledfx.virtuals")) == 1

        virtual.draw_frame()

    assert device.sent[-1].any()
    assert len(logged(caplog, "ledfx.virtuals")) == 2


def test_a_few_failing_frames_do_not_darken_a_light(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    virtual, device = red_light(core)
    for _ in range(2):
        fail(virtual, FAILED_FRAMES_BEFORE_DARK - 1, monkeypatch)
        virtual.draw_frame()

    assert len(device.sent) == 2
    assert all(frame.any() for frame in device.sent)


def test_a_paused_light_is_sent_no_black(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    virtual, device = red_light(core)
    virtual._paused = True

    fail(virtual, FAILED_FRAMES_BEFORE_DARK + 1, monkeypatch)

    assert device.sent == []


@pytest.mark.parametrize("preview_only", [False, True])
def test_the_preview_shows_the_black_too(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, preview_only: bool
) -> None:
    """A light that is only previewed sends its device nothing."""
    virtual, device = red_light(core)
    virtual._config = virtual.config.model_copy(update={"preview_only": preview_only})
    shown = MagicMock()
    monkeypatch.setattr(virtual, "_fire_update_event", shown)

    fail(virtual, FAILED_FRAMES_BEFORE_DARK, monkeypatch)

    assert len(device.sent) == (0 if preview_only else 1)
    shown.assert_called_once()
    assert not shown.call_args.args[0].any()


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
    assert pause <= 1 / virtual.refresh_rate - 0.009


@pytest.mark.parametrize(
    ("set_to", "drawn"), [(125, 120), (62, 60), (50, 40), (30, 30), (10, 10), (5, 5)]
)
def test_a_light_is_drawn_at_one_of_the_rates(
    core: MagicMock, set_to: int, drawn: int
) -> None:
    virtual, device = red_light(core)
    device.max_refresh_rate = set_to
    virtual.invalidate_cached_props()

    assert virtual.refresh_rate == drawn
    pause = virtual.draw_frame()
    assert pause is not None
    assert pause <= 1 / drawn


def test_the_drawing_hears_of_another_rate(core: MagicMock) -> None:
    """Whether a second thread helps may change with it (Drawing._choose_threads)."""
    virtual, device = red_light(core)
    virtual._frames = Drawn("light", virtual.draw_frame)
    device.max_refresh_rate = 30

    virtual.invalidate_cached_props()

    core.drawing.has_changed.assert_called_once_with(virtual._frames)


@pytest.mark.parametrize(
    ("one", "other", "drawn"), [(120, 60, 60), (40, 120, 40), (40, 25, 24)]
)
def test_a_light_on_two_devices_goes_by_the_slower_one(
    core: MagicMock, one: int, other: int, drawn: int
) -> None:
    devices = [RecordingDevice(core, name, 8) for name in ("one", "other")]
    for device, rate in zip(devices, (one, other), strict=True):
        device.max_refresh_rate = rate
    core.devices = FakeDeviceManager(*devices)
    segments: list[list[object]] = [["one", 0, 7, False], ["other", 0, 7, False]]
    assert add_virtual(core, "both", "both", segments).refresh_rate == drawn


@pytest.mark.parametrize(("set_to", "drawn"), [(125, 120), (62, 60), (24, 24)])
def test_a_light_aims_for_as_many_frames_as_are_drawn(
    core: MagicMock, set_to: int, drawn: int
) -> None:
    """Or the page says that the computer is too slow for a light that is set to 125."""
    virtual, device = red_light(core)
    device.max_refresh_rate = set_to
    virtual.invalidate_cached_props()

    virtual.draw_frame()

    core.frame_timer.drew.assert_called_once()
    assert core.frame_timer.drew.call_args.kwargs["target_fps"] == drawn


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
