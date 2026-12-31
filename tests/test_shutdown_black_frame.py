"""Shutdown blanks the LEDs before it deactivates the devices (#2117).

Runs the real event bus and the real DeviceManager and VirtualManager: the
device registry is created first, as in LedFxCore.async_start, so a device
shutdown listener of its own would run before the virtuals' black frame.
"""

import asyncio
import threading
import time
from collections.abc import Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.configuration.fields import DeviceId, VirtualId
from ledfx.configuration.models import PatternPart
from ledfx.devices import Device, DeviceManager
from ledfx.effect_builder.effect import BuiltEffect
from ledfx.effects import Effect, EffectRegistry
from ledfx.effects.oneshots.oneshot import Flash
from ledfx.events import Event, Events, LedFxShutdownEvent
from ledfx.virtuals import EffectRejected, Virtual, VirtualManager
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import core_device_frames, fake_ledfx
from tests.test_utilities.logged import logged
from tests.test_utilities.sentences import key_of
from tests.test_utilities.virtuals_core import (
    add_virtual,
    cfg,
    no_render,
    stop_virtuals,
    temporary_effects_of,
)


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    monkeypatch.setattr(Virtual, "draw_frame", no_render)
    ledfx = fake_ledfx()
    ledfx.preview_sampler.wants.return_value = False
    ledfx.events = Events(ledfx)
    # The order LedFxCore.async_start builds them in.
    ledfx.devices = DeviceManager(ledfx, context_of_core(ledfx))
    ledfx.effects = EffectRegistry(ledfx)
    ledfx.virtuals = VirtualManager(ledfx, core_device_frames(ledfx))
    yield ledfx
    stop_virtuals(ledfx)


def recording_device(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, device_id: str = "strip"
) -> tuple[Device, list[NDArray[np.float64]]]:
    device = core.devices.create(
        id=device_id,
        type="dummy",
        config={"name": device_id, "pixel_count": 10},
        context=context_of_core(core),
    )
    assert isinstance(device, Device)
    frames: list[NDArray[np.float64]] = []

    def flush(data: NDArray[np.float64]) -> None:
        # The device reuses its pixel buffer, so keep a copy of each frame.
        frames.append(data.copy())

    monkeypatch.setattr(device, "flush", flush)
    return device, frames


async def run_listeners() -> None:
    # Listeners are queued on the loop with call_soon_threadsafe.
    for _ in range(5):
        await asyncio.sleep(0)


async def test_shutdown_sends_black_before_deactivating_devices(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.loop = asyncio.get_running_loop()
    device, frames = recording_device(core, monkeypatch)
    virtual = add_virtual(
        core,
        "strip",
        "strip",
        [["strip", 0, 9, False]],
        is_device="strip",
        effect={"type": "single_color", "config": {"color": "#ff0000"}},
    )
    assert virtual.active and device.is_active()
    virtual.flush(np.full((virtual.pixel_count, 3), 255.0))
    assert frames and frames[-1].any()

    core.events.fire_event(LedFxShutdownEvent())
    await run_listeners()

    assert not frames[-1].any(), "the last frame sent before shutdown was not black"
    assert not device.is_active()
    assert not virtual.active


async def test_shutdown_deactivates_unused_devices(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.loop = asyncio.get_running_loop()
    device, _ = recording_device(core, monkeypatch)
    device.activate()

    core.events.fire_event(LedFxShutdownEvent())
    await run_listeners()

    assert not device.is_active()


def test_one_shutdown_listener_per_core(core: MagicMock) -> None:
    assert len(core.events._listeners[Event.LEDFX_SHUTDOWN]) == 1


def red_strip(core: MagicMock) -> Virtual:
    return add_virtual(
        core,
        "strip",
        "strip",
        [["strip", 0, 9, False]],
        is_device="strip",
        effect={"type": "single_color", "config": {"color": "#ff0000"}},
    )


async def test_a_light_whose_frame_hangs_does_not_hold_up_the_stop(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The frame holds the virtual's lock. Its device goes dark all the same,
    and stays dark when the frame ends after all."""
    monkeypatch.setattr("ledfx.virtuals.FRAME_STOP_SECONDS", 0.05)
    core.loop = asyncio.get_running_loop()
    device, frames = recording_device(core, monkeypatch)
    began, let_go = threading.Event(), threading.Event()
    red = np.full((10, 3), 255.0)

    def hangs(self: Virtual) -> None:
        with self.lock:
            self.flush(red)
            began.set()
            let_go.wait(10)
            self.flush(red)

    monkeypatch.setattr(Virtual, "draw_frame", hangs)
    # A stop that waits for the frame gets it after a while, and fails below.
    threading.Timer(3, let_go.set).start()
    virtual = red_strip(core)
    assert began.wait(5)

    asked_at = time.perf_counter()
    core.events.fire_event(LedFxShutdownEvent())
    await run_listeners()

    assert time.perf_counter() - asked_at < 2
    assert len(logged(caplog, "ledfx.virtuals")) == 1
    assert not virtual.active
    assert not device.is_active()
    assert not frames[-1].any()
    let_go.set()
    assert core.drawing.stop(5)
    assert not frames[-1].any()


async def hanging_strip(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, let_go: threading.Event
) -> Virtual:
    """A red strip whose frame hangs, and holds the virtual's lock, until let_go."""
    monkeypatch.setattr("ledfx.virtuals.FRAME_STOP_SECONDS", 0.05)
    began = threading.Event()

    def hangs(self: Virtual) -> None:
        with self.lock:
            began.set()
            let_go.wait(10)

    monkeypatch.setattr(Virtual, "draw_frame", hangs)
    # A stop that waits for the frame gets it after a while, and fails.
    threading.Timer(3, let_go.set).start()
    virtual = red_strip(core)
    assert began.wait(5)
    return virtual


@pytest.mark.parametrize("over_the_black", ["flash", "calibration"])
async def test_the_last_frame_of_a_light_that_hangs_is_black(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, over_the_black: str
) -> None:
    core.loop = asyncio.get_running_loop()
    _, frames = recording_device(core, monkeypatch)
    let_go = threading.Event()
    virtual = await hanging_strip(core, monkeypatch, let_go)
    if over_the_black == "flash":
        flash = Flash([255, 255, 255], 0, 60_000, 0, 1)
        flash.pixel_count = virtual.pixel_count
        virtual.oneshots.append(flash)
    else:
        virtual.set_calibration(True)

    core.events.fire_event(LedFxShutdownEvent())
    await run_listeners()

    assert not let_go.is_set()
    assert frames and not frames[-1].any()
    let_go.set()


async def test_a_light_whose_draft_hangs_goes_black_too(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.loop = asyncio.get_running_loop()
    _, frames = recording_device(core, monkeypatch)
    let_go = threading.Event()
    virtual = await hanging_strip(core, monkeypatch, let_go)
    virtual._active = False  # it runs only for its draft
    virtual._draft = MagicMock(spec=BuiltEffect)

    core.events.fire_event(LedFxShutdownEvent())
    await run_listeners()

    assert not let_go.is_set()
    assert frames and not frames[-1].any()
    assert not virtual.runs
    let_go.set()


async def test_a_light_that_ran_for_its_draft_only_goes_black_after_it(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, frames = recording_device(core, monkeypatch)
    virtual = red_strip(core)
    virtual.clear_frame()
    draft = MagicMock(spec=BuiltEffect)
    core.virtuals.show_draft("strip", draft, MagicMock())
    frames.clear()
    core.virtuals.end_draft("strip", draft)
    assert frames and not frames[0].any()


async def test_a_light_that_hangs_and_cannot_send_leaves_the_others_black(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.loop = asyncio.get_running_loop()
    device, _ = recording_device(core, monkeypatch)
    let_go = threading.Event()
    virtual = await hanging_strip(core, monkeypatch, let_go)
    other, frames = recording_device(core, monkeypatch, "other")
    monkeypatch.setattr(Virtual, "draw_frame", no_render)
    after = add_virtual(
        core,
        "other",
        "other",
        [["other", 0, 9, False]],
        is_device="other",
        effect={"type": "single_color", "config": {"color": "#ff0000"}},
    )
    monkeypatch.setattr(device, "flush", MagicMock(side_effect=OSError("gone")))

    core.events.fire_event(LedFxShutdownEvent())
    await run_listeners()

    assert not let_go.is_set()
    assert frames and not frames[-1].any()
    assert not virtual.active and not after.active
    assert not device.is_active() and not other.is_active()
    let_go.set()


async def test_lights_that_hang_are_waited_for_at_the_same_time(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """docker stop kills LedFx after 10 s, however many lights hang."""
    monkeypatch.setattr("ledfx.virtuals.FRAME_STOP_SECONDS", 0.3)
    core.loop = asyncio.get_running_loop()
    recording_device(core, monkeypatch)
    began, let_go = threading.Semaphore(0), threading.Event()

    def hangs(self: Virtual) -> None:
        with self.lock:
            began.release()
            let_go.wait(10)

    monkeypatch.setattr(Virtual, "draw_frame", hangs)
    virtuals = [
        add_virtual(
            core,
            f"part-{n}",
            f"part-{n}",
            [["strip", n, n, False]],
            effect={"type": "single_color", "config": {"color": "#ff0000"}},
        )
        for n in range(8)
    ]
    for _ in virtuals:
        assert began.acquire(timeout=5)

    asked_at = time.perf_counter()
    core.events.fire_event(LedFxShutdownEvent())
    await run_listeners()

    # Once 0.3 s for all, not once or twice for each: that would be 2.4 s or more.
    assert time.perf_counter() - asked_at < 2
    assert not any(virtual.active for virtual in virtuals)
    let_go.set()


async def test_the_last_frame_is_black_while_calibrating(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.loop = asyncio.get_running_loop()
    _, frames = recording_device(core, monkeypatch)
    virtual = red_strip(core)
    virtual.set_calibration(True)

    core.events.fire_event(LedFxShutdownEvent())
    await run_listeners()

    assert frames and not frames[-1].any(), "calibration replaced the black frame"


@pytest.mark.parametrize("a_light_runs_there", [True, False])
async def test_the_last_frame_is_black_during_a_test_pattern(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, a_light_runs_there: bool
) -> None:
    core.loop = asyncio.get_running_loop()
    core.thread_executor = None  # the loop's own
    device, frames = recording_device(core, monkeypatch)
    if a_light_runs_there:
        red_strip(core).flush(np.full((10, 3), 255.0))
    white = PatternPart(0, 9, "#ffffff")
    await core.devices.show_pattern(DeviceId("strip"), [white], 60)
    await asyncio.sleep(0.05)
    assert frames and frames[-1].all()
    frames.clear()

    core.events.fire_event(LedFxShutdownEvent())
    await run_listeners()

    assert frames
    assert not any(frame.any() for frame in frames), "something else showed first"
    assert not device.is_active()


async def test_the_last_frame_is_black_during_a_flash(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.loop = asyncio.get_running_loop()
    _, frames = recording_device(core, monkeypatch)
    virtual = red_strip(core)
    flash = Flash([255, 255, 255], 0, 60_000, 0, 1)
    flash.pixel_count = virtual.pixel_count
    virtual.oneshots.append(flash)

    core.events.fire_event(LedFxShutdownEvent())
    await run_listeners()

    assert frames and not frames[-1].any(), "a flash replaced the black frame"


async def test_a_failed_black_frame_still_stops_the_virtual(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.loop = asyncio.get_running_loop()
    device, _ = recording_device(core, monkeypatch)
    virtual = red_strip(core)

    def unreachable(data: NDArray[np.float64]) -> None:
        raise OSError("network is unreachable")

    monkeypatch.setattr(device, "flush", unreachable)

    core.events.fire_event(LedFxShutdownEvent())
    await run_listeners()

    assert not virtual.active, "the virtual's render thread was left running"
    assert not device.is_active()


async def test_shutdown_ends_a_temporary_effect_then_sends_black(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What is stored is the effect that it replaced, as before it."""
    _, frames = recording_device(core, monkeypatch)
    virtual = red_strip(core)
    assert virtual.entry is not None
    stored = virtual.entry.model_dump()
    core.virtuals.set_effect(VirtualId("strip"), "rainbow", cfg({}), fallback=30.0)
    core.loop = asyncio.get_running_loop()

    core.events.fire_event(LedFxShutdownEvent())
    await run_listeners()

    assert temporary_effects_of(core).running_on(virtual) is None
    assert virtual.entry.model_dump() == stored
    assert frames and not frames[-1].any(), "the last frame sent was not black"
    assert not virtual.active


@pytest.mark.parametrize("effect_before", ["single_color", None])
async def test_a_temporary_effect_that_hangs_does_not_hold_up_the_stop(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, effect_before: str | None
) -> None:
    """Its light goes dark, and so do the others."""
    monkeypatch.setattr("ledfx.virtuals.FRAME_STOP_SECONDS", 0.05)
    core.loop = asyncio.get_running_loop()
    began, let_go = threading.Event(), threading.Event()

    def draw(self: Virtual) -> float | None:
        effect = self.active_effect
        if (
            self.id == "strip"
            and isinstance(effect, Effect)
            and effect.type == "rainbow"
        ):
            with self.lock:
                began.set()
                let_go.wait(10)
        return 0.01

    monkeypatch.setattr(Virtual, "draw_frame", draw)
    # A stop that waits for the frame gets it after a while, and fails below.
    threading.Timer(3, let_go.set).start()
    lights: dict[str, tuple[Virtual, list[NDArray[np.float64]]]] = {}
    for name in ("strip", "other"):
        _, sent = recording_device(core, monkeypatch, name)
        before: dict[str, object] | None = (
            None if effect_before is None else {"type": effect_before}
        )
        virtual = add_virtual(
            core, name, name, [[name, 0, 9, False]], is_device=name, effect=before
        )
        lights[name] = virtual, sent
    for name in ("other", "strip"):
        core.virtuals.set_effect(VirtualId(name), "rainbow", cfg({}), fallback=30.0)
    assert await asyncio.to_thread(began.wait, 5)

    asked_at = time.perf_counter()
    core.events.fire_event(LedFxShutdownEvent())
    await run_listeners()

    assert time.perf_counter() - asked_at < 2
    assert not let_go.is_set()
    for virtual, sent in lights.values():
        assert temporary_effects_of(core).running_on(virtual) is None
        assert virtual.entry is not None
        stored = virtual.entry.effect
        assert (stored.type if stored is not None else None) == effect_before
        assert sent and not sent[-1].any()
        assert not virtual.active
    let_go.set()


async def test_nothing_is_drawn_again_once_ledfx_stops(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nobody would wait for that frame, and it could hang. Here a temporary effect
    on one light has the pixels of another, which has one too: when the first ended,
    the other got its own effect and its pixels back."""
    core.loop = asyncio.get_running_loop()
    recording_device(core, monkeypatch)
    red: dict[str, object] = {"type": "single_color", "config": {"color": "#ff0000"}}
    add_virtual(core, "red", "red", [["strip", 0, 9, False]], effect=red)
    add_virtual(core, "other", "other", [["strip", 0, 9, False]])
    for name in ("other", "red"):
        core.virtuals.set_effect(VirtualId(name), "rainbow", cfg({}), fallback=30.0)
    core.virtuals.set_active(VirtualId("other"), True)
    draw_from_now_on = MagicMock()
    monkeypatch.setattr(core.drawing, "add", draw_from_now_on)

    core.events.fire_event(LedFxShutdownEvent())
    await run_listeners()

    draw_from_now_on.assert_not_called()
    assert not any(virtual.active for virtual in core.virtuals.values())


async def test_no_effect_starts_once_the_stop_has_begun(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also not on a light that comes only then."""
    core.loop = asyncio.get_running_loop()
    recording_device(core, monkeypatch)
    red_strip(core)
    refused: list[str] = []

    def start_effects() -> None:
        add_virtual(core, "late", "late", [["strip", 0, 9, False]])
        for name in ("strip", "late"):
            try:
                core.virtuals.set_effect(VirtualId(name), "rainbow", cfg({}))
            except EffectRejected:
                refused.append(name)

    monkeypatch.setattr(core.devices, "end_patterns", start_effects)
    core.events.fire_event(LedFxShutdownEvent())
    await run_listeners()

    assert refused == ["strip", "late"]


async def test_a_test_pattern_that_fails_to_end_does_not_keep_the_lights_on(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.loop = asyncio.get_running_loop()
    _, frames = recording_device(core, monkeypatch)
    virtual = red_strip(core)
    monkeypatch.setattr(
        core.devices, "end_patterns", MagicMock(side_effect=KeyError("strip"))
    )

    core.events.fire_event(LedFxShutdownEvent())
    await run_listeners()

    assert frames and not frames[-1].any()
    assert not virtual.active


async def test_a_virtual_cannot_be_activated_once_ledfx_stops(
    core: MagicMock,
) -> None:
    core.loop = asyncio.get_running_loop()
    virtual = red_strip(core)
    core.events.fire_event(LedFxShutdownEvent())
    await run_listeners()

    with pytest.raises(RuntimeError) as refused:
        virtual.activate()
    assert key_of(getattr(refused.value, "told", None)) == "ledfx_is_stopping"

    assert not virtual.active
