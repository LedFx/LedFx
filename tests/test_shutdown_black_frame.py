"""Shutdown blanks the LEDs before it deactivates the devices (#2117).

Runs the real event bus and the real DeviceManager and VirtualManager: the
device registry is created first, as in LedFxCore.async_start, so a device
shutdown listener of its own would run before the virtuals' black frame.
"""

import asyncio
from collections.abc import Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.configuration.fields import DeviceIdStr, VirtualIdStr
from ledfx.configuration.models import PatternPart
from ledfx.devices import Device, DeviceManager
from ledfx.effects import EffectRegistry
from ledfx.effects.oneshots.oneshot import Flash
from ledfx.events import Event, Events, LedFxShutdownEvent
from ledfx.palette import Palette
from ledfx.virtuals import Virtual, VirtualManager
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import core_device_frames, fake_ledfx
from tests.test_utilities.virtuals_core import (
    add_virtual,
    cfg,
    no_render,
    stop_virtuals,
    temporary_effects_of,
)


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    monkeypatch.setattr(Virtual, "thread_function", no_render)
    ledfx = fake_ledfx()
    ledfx.preview_sampler.wants.return_value = False
    ledfx.events = Events(ledfx)
    # The order LedFxCore.async_start builds them in.
    ledfx.devices = DeviceManager(ledfx, context_of_core(ledfx))
    ledfx.effects = EffectRegistry(ledfx)
    ledfx.palette = Palette(ledfx)
    ledfx.virtuals = VirtualManager(ledfx, core_device_frames(ledfx))
    yield ledfx
    stop_virtuals(ledfx)


def recording_device(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> tuple[Device, list[NDArray[np.float64]]]:
    device = core.devices.create(
        id="strip",
        type="dummy",
        config={"name": "strip", "pixel_count": 10},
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
        effect={"type": "singleColor", "config": {"color": "#ff0000"}},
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
        effect={"type": "singleColor", "config": {"color": "#ff0000"}},
    )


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


async def test_the_last_frame_is_black_during_a_test_pattern(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.loop = asyncio.get_running_loop()
    core.thread_executor = None  # the loop's own
    device, frames = recording_device(core, monkeypatch)
    red_strip(core)
    white = PatternPart(0, 9, "#ffffff")
    await core.devices.show_pattern(DeviceIdStr("strip"), [white], 60)

    core.events.fire_event(LedFxShutdownEvent())
    await run_listeners()

    assert frames and not frames[-1].any(), "the pattern replaced the black frame"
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
    """The temporary effect ends first, bringing the previous effect back
    and storing it, and only then does the black frame go out."""
    _, frames = recording_device(core, monkeypatch)
    virtual = red_strip(core)
    core.virtuals.set_effect(VirtualIdStr("strip"), "rainbow", cfg({}), fallback=30.0)
    core.loop = asyncio.get_running_loop()

    core.events.fire_event(LedFxShutdownEvent())
    await run_listeners()

    assert temporary_effects_of(core).running_on(virtual) is None
    assert virtual.entry is not None and virtual.entry.effect is not None
    assert virtual.entry.effect.type == "singleColor"
    assert frames and not frames[-1].any(), "the last frame sent was not black"
    assert not virtual.active


async def test_a_temporary_effect_that_fails_to_end_does_not_keep_the_lights_on(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.loop = asyncio.get_running_loop()
    _, frames = recording_device(core, monkeypatch)
    virtual = red_strip(core)
    monkeypatch.setattr(
        core.virtuals, "fire_all_fallbacks", MagicMock(side_effect=KeyError("strip"))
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

    with pytest.raises(RuntimeError, match="LedFx is stopping"):
        virtual.activate()

    assert not virtual.active
