"""A device reports its geometry; the VirtualManager fits the virtuals on
it (#2198).

Device.update_config fires DeviceGeometryChangedEvent once its config
changes. VirtualManager.fit_to_device, its listener, gives the device's own
virtual the whole device and clamps other virtuals' segments to it, as a
reload would. The event arrives a loop turn later, so these tests deliver
real events and let the loop turn.
"""

import asyncio
from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import DeviceIdStr, VirtualIdStr
from ledfx.devices import Device
from ledfx.devices.dummy import DummyDevice
from ledfx.events import DeviceGeometryChangedEvent, Event
from ledfx.virtuals import Virtual
from tests.test_api_validation_responses import _devices
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import (
    add_virtual,
    deliver_events,
    enter_safe_mode,
    install_virtuals,
    no_render,
    stop_virtuals,
)

LAMP = DeviceIdStr("lamp")


@pytest.fixture
async def ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    """A core with real events, the real VirtualManager and DeviceManager,
    and a 50-pixel dummy device "lamp" with its own virtual "lamp" and a
    virtual "half" on its last 25 pixels."""
    monkeypatch.setattr(Virtual, "thread_function", no_render)
    core = fake_ledfx()
    deliver_events(core)
    install_virtuals(core)
    devices = _devices(core)
    devices._objects = {}
    devices.create(
        id=LAMP,
        type="dummy",
        config={"name": "lamp", "pixel_count": 50},
        ledfx=core,
    )
    add_virtual(core, "lamp", "lamp", [["lamp", 0, 49, False]], is_device="lamp")
    add_virtual(core, "half", "half", [["lamp", 25, 49, False]])
    yield core
    stop_virtuals(core)


def lamp(core: MagicMock) -> Device:
    device = core.devices.get(LAMP)
    assert isinstance(device, DummyDevice)
    return device


def segments_of(core: MagicMock, virtual_id: str) -> list[list[object]]:
    return core.virtuals.get_or_raise(VirtualIdStr(virtual_id)).segments


async def let_listeners_run() -> None:
    await asyncio.sleep(0)


async def test_a_config_change_reports_the_geometry(ledfx: MagicMock) -> None:
    fired: list[DeviceGeometryChangedEvent] = []
    ledfx.events.add_listener(fired.append, Event.DEVICE_GEOMETRY_CHANGED)
    lamp(ledfx).update_config({"pixel_count": 30})
    await let_listeners_run()
    assert [(event.device_id, event.rows) for event in fired] == [("lamp", None)]


async def test_the_own_virtual_spans_a_resized_device(ledfx: MagicMock) -> None:
    lamp(ledfx).update_config({"pixel_count": 80})
    await let_listeners_run()
    assert segments_of(ledfx, "lamp") == [["lamp", 0, 79, False]]
    stored = ledfx.config_store.virtual_entry("lamp")
    assert stored is not None and stored.segments == [["lamp", 0, 79, False]]


async def test_a_shrunk_device_clamps_another_virtuals_segments(
    ledfx: MagicMock,
) -> None:
    """Bug fix: "half" kept pixels 25..49 on a 30-pixel device. The device
    skipped its frames (their size no longer matched its buffer), so it
    went dark there until a restart clamped it."""
    ledfx.config_store.request_save.reset_mock()
    lamp(ledfx).update_config({"pixel_count": 30})
    await let_listeners_run()
    assert segments_of(ledfx, "half") == [["lamp", 25, 29, False]]
    stored = ledfx.config_store.virtual_entry("half")
    assert stored is not None and stored.segments == [["lamp", 25, 29, False]]
    ledfx.config_store.request_save.assert_called()


async def test_fitting_reads_the_pixel_count_the_device_has_now(
    ledfx: MagicMock,
) -> None:
    """Shrunk and grown back before the first event is heard: clamping to
    the first event's 30 pixels would cut "half" for good."""
    lamp(ledfx).update_config({"pixel_count": 30})
    lamp(ledfx).update_config({"pixel_count": 50})
    await let_listeners_run()
    assert segments_of(ledfx, "half") == [["lamp", 25, 49, False]]
    assert segments_of(ledfx, "lamp") == [["lamp", 0, 49, False]]


async def test_a_device_removed_before_the_event_is_heard(ledfx: MagicMock) -> None:
    lamp(ledfx).update_config({"pixel_count": 30})
    ledfx.virtuals.remove_device(LAMP)
    await let_listeners_run()
    assert ledfx.virtuals.get("half") is None


async def test_the_own_virtual_reads_a_new_refresh_rate(ledfx: MagicMock) -> None:
    own = ledfx.virtuals.get_or_raise(VirtualIdStr("lamp"))
    assert own.refresh_rate == lamp(ledfx).max_refresh_rate
    lamp(ledfx).update_config({"refresh_rate": 30})
    await let_listeners_run()
    assert own.refresh_rate == 30


async def test_safe_mode_fits_at_runtime(ledfx: MagicMock) -> None:
    enter_safe_mode(ledfx)
    lamp(ledfx).update_config({"pixel_count": 30})
    await let_listeners_run()
    assert segments_of(ledfx, "half") == [["lamp", 25, 29, False]]
