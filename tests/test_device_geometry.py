"""A device reports its geometry; the VirtualManager fits the virtuals on
it (#2198).

Device.update_config fires DeviceGeometryChangedEvent once its config
changes. VirtualManager.fit_to_device, its listener, keeps a device's own
virtual on the whole device, unless a user laid it out otherwise, and clamps
virtuals' segments to the device. The event arrives a loop turn later, so these
tests deliver real events and let the loop turn.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from unittest.mock import MagicMock, patch

import pytest

from ledfx.beat import frames_drawn
from ledfx.configuration.fields import DeviceId, VirtualId
from ledfx.devices.dummy import DummyDevice
from ledfx.devices.lifx import LifxDevice
from ledfx.devices.wled import WLEDDevice
from ledfx.events import DeviceGeometryChangedEvent, Event
from ledfx.virtuals import Virtual
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.device_core import real_devices
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_lifx import a_matrix_on_the_network, tile
from tests.test_utilities.fake_wled import fake_wled
from tests.test_utilities.virtuals_core import (
    add_virtual,
    cfg,
    deliver_events,
    enter_safe_mode,
    install_virtuals,
    no_render,
    stop_virtuals,
)

LAMP = DeviceId("lamp")
KITCHEN = DeviceId("kitchen")


@pytest.fixture
async def ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    """A core with real events, the real VirtualManager and DeviceManager,
    and a 50-pixel dummy device "lamp" with its own virtual "lamp" and a
    virtual "half" on its last 25 pixels."""
    monkeypatch.setattr(Virtual, "draw_frame", no_render)
    core = fake_ledfx()
    deliver_events(core)
    # The devices' blocking calls run in the loop's default executor.
    core.thread_executor = None
    install_virtuals(core)
    devices = real_devices(core)
    devices.create(
        id=LAMP,
        type="dummy",
        config={"name": "lamp", "pixel_count": 50},
        context=context_of_core(core),
    )
    add_virtual(core, "lamp", "lamp", [["lamp", 0, 49, False]], is_device="lamp")
    add_virtual(core, "half", "half", [["lamp", 25, 49, False]])
    yield core
    stop_virtuals(core)


def lamp(core: MagicMock) -> DummyDevice:
    device = core.devices.get(LAMP)
    assert isinstance(device, DummyDevice)
    return device


def segments_of(core: MagicMock, virtual_id: str) -> list[list[object]]:
    return core.virtuals.get_or_raise(VirtualId(virtual_id)).segments


def lay_out(core: MagicMock, segments: list[list[object]]) -> None:
    """Lay lamp's own virtual out, as a user does."""
    own_virtual(core).update_segments(segments)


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


async def test_the_own_virtual_stays_reversed_on_a_resized_device(
    ledfx: MagicMock,
) -> None:
    lay_out(ledfx, [["lamp", 0, 49, True]])
    lamp(ledfx).update_config({"pixel_count": 80})
    await let_listeners_run()
    assert segments_of(ledfx, "lamp") == [["lamp", 0, 79, True]]


async def test_a_setting_that_keeps_the_size_keeps_the_own_virtuals_layout(
    ledfx: MagicMock,
) -> None:
    """Bug fix: any change to a device's settings laid its own virtual out over
    the whole device again."""
    layout: list[list[object]] = [["lamp", 30, 49, True], ["lamp", 0, 9, False]]
    lay_out(ledfx, layout)
    start(ledfx, "lamp")
    ledfx.config_store.request_save.reset_mock()
    lamp(ledfx).update_config({"refresh_rate": 30})
    await let_listeners_run()
    assert segments_of(ledfx, "lamp") == layout
    assert running(ledfx) == {"lamp"}
    assert own_virtual(ledfx).refresh_rate == 30
    ledfx.config_store.request_save.assert_not_called()


@pytest.mark.parametrize(
    ("layout", "pixel_count", "fitted"),
    [
        pytest.param(
            [["lamp", 30, 49, True], ["lamp", 0, 9, False]],
            80,
            [["lamp", 30, 49, True], ["lamp", 0, 9, False]],
            id="grown",
        ),
        pytest.param(
            [["lamp", 40, 49, False], ["lamp", 20, 39, True], ["lamp", 0, 9, False]],
            30,
            [["lamp", 20, 29, True], ["lamp", 0, 9, False]],
            id="shrunk",
        ),
        pytest.param(
            [["lamp", 40, 49, False], ["gap", 0, 4, False], ["lamp", 30, 39, False]],
            20,
            [["lamp", 0, 19, False]],
            id="nothing fits",
        ),
    ],
)
async def test_the_own_virtual_keeps_what_fits_of_its_layout(
    ledfx: MagicMock,
    layout: list[list[object]],
    pixel_count: int,
    fitted: list[list[object]],
) -> None:
    lay_out(ledfx, layout)
    lamp(ledfx).update_config({"pixel_count": pixel_count})
    await let_listeners_run()
    assert segments_of(ledfx, "lamp") == fitted
    stored = ledfx.config_store.virtual_entry("lamp")
    assert stored is not None and stored.segments == fitted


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


async def test_a_virtual_follows_the_refresh_rate_of_its_device(
    ledfx: MagicMock,
) -> None:
    half = ledfx.virtuals.get_or_raise(VirtualId("half"))
    assert half.refresh_rate != 10
    lamp(ledfx).update_config({"refresh_rate": 10})
    await let_listeners_run()
    assert half.refresh_rate == 10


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
    own = ledfx.virtuals.get_or_raise(VirtualId("lamp"))
    assert own.refresh_rate == frames_drawn(lamp(ledfx).max_refresh_rate)
    lamp(ledfx).update_config({"refresh_rate": 30})
    await let_listeners_run()
    assert own.refresh_rate == 30


def own_virtual(core: MagicMock) -> Virtual:
    return core.virtuals.get_or_raise(VirtualId("lamp"))


async def test_a_lifx_matrix_height_becomes_its_virtuals_saved_rows(
    ledfx: MagicMock,
) -> None:
    """Behaviour change: LIFX set its virtual's rows but never asked for a
    save, so they reached the config file only if something else saved."""
    config = LifxDevice.Config.model_validate(
        {"name": "lamp matrix", "ip_address": "127.0.0.1"}
    )
    device = LifxDevice(context_of_core(ledfx), config)
    device.__dict__["_id"] = "lamp"
    ledfx.config_store.request_save.reset_mock()
    with a_matrix_on_the_network([tile(0.0)]):
        await device.async_initialize()
    await let_listeners_run()
    assert own_virtual(ledfx).config.rows == 8
    stored = ledfx.config_store.virtual_entry("lamp")
    assert stored is not None and stored.config.rows == 8
    ledfx.config_store.request_save.assert_called_once()


async def test_rows_already_right_change_and_save_nothing(ledfx: MagicMock) -> None:
    ledfx.config_store.request_save.reset_mock()
    ledfx.events.fire_event(DeviceGeometryChangedEvent(LAMP, rows=1))
    await let_listeners_run()
    assert own_virtual(ledfx).config.rows == 1
    ledfx.config_store.request_save.assert_not_called()


async def test_rows_only_reach_the_devices_own_virtual(ledfx: MagicMock) -> None:
    ledfx.events.fire_event(DeviceGeometryChangedEvent(LAMP, rows=5))
    await let_listeners_run()
    assert own_virtual(ledfx).config.rows == 5
    assert ledfx.virtuals.get_or_raise(VirtualId("half")).config.rows == 1


async def test_one_row_zeroes_a_rotate_rather_than_refusing(
    ledfx: MagicMock,
) -> None:
    ledfx.events.fire_event(DeviceGeometryChangedEvent(LAMP, rows=4))
    await let_listeners_run()
    own = own_virtual(ledfx)
    ledfx.virtuals.set_config(own.id, own.config.model_copy(update={"rotate": 1}))
    ledfx.events.fire_event(DeviceGeometryChangedEvent(LAMP, rows=1))
    await let_listeners_run()
    assert (own.config.rows, own.config.rotate) == (1, 0)


async def test_rows_apply_at_runtime_in_safe_mode(ledfx: MagicMock) -> None:
    enter_safe_mode(ledfx)
    ledfx.events.fire_event(DeviceGeometryChangedEvent(LAMP, rows=3))
    await let_listeners_run()
    assert own_virtual(ledfx).config.rows == 3


async def test_safe_mode_fits_at_runtime(ledfx: MagicMock) -> None:
    enter_safe_mode(ledfx)
    lamp(ledfx).update_config({"pixel_count": 30})
    await let_listeners_run()
    assert segments_of(ledfx, "half") == [["lamp", 25, 29, False]]


def start(core: MagicMock, virtual_id: str) -> None:
    core.virtuals.set_effect(VirtualId(virtual_id), "rainbow", cfg({}))


def running(core: MagicMock) -> set[str]:
    return {virtual.id for virtual in core.virtuals.values() if virtual.active}


async def test_a_virtual_a_shrink_pushes_onto_running_pixels_pauses(
    ledfx: MagicMock,
) -> None:
    """Clamping "half" (25..49) to a 25-pixel device puts it on pixel 24,
    which "front" runs on: half, the virtual the shrink pushed there,
    pauses rather than both writing that pixel."""
    add_virtual(ledfx, "front", "front", [["lamp", 0, 24, False]])
    start(ledfx, "front")
    start(ledfx, "half")
    lamp(ledfx).update_config({"pixel_count": 25})
    await let_listeners_run()
    assert segments_of(ledfx, "half") == [["lamp", 24, 24, False]]
    assert running(ledfx) == {"front"}
    assert lamp(ledfx).virtuals == ["front"]


async def test_a_shrink_logs_a_running_virtuals_clamp_once(
    ledfx: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    """Bug fix: the overlap check and the refit each clamped "half"'s
    segments, so a running virtual's clamp was logged twice."""
    start(ledfx, "half")
    with caplog.at_level(logging.WARNING, logger="ledfx.virtuals"):
        lamp(ledfx).update_config({"pixel_count": 30})
        await let_listeners_run()
    clamp_warnings = [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith("Invalid segment pixels")
    ]
    expected_warning = (
        "Invalid segment pixels in Virtual 'half (half)': segment('lamp (lamp)' (25, 49)) "
        "valid pixels between (0, 29)"
    )
    assert clamp_warnings == [expected_warning]
    assert segments_of(ledfx, "half") == [["lamp", 25, 29, False]]


async def test_virtuals_a_shrink_leaves_apart_keep_running(ledfx: MagicMock) -> None:
    add_virtual(ledfx, "front", "front", [["lamp", 0, 24, False]])
    start(ledfx, "front")
    start(ledfx, "half")
    lamp(ledfx).update_config({"pixel_count": 40})
    await let_listeners_run()
    assert segments_of(ledfx, "half") == [["lamp", 25, 39, False]]
    assert running(ledfx) == {"front", "half"}


async def test_an_own_virtual_moved_to_another_device_stays_there(
    ledfx: MagicMock,
) -> None:
    ledfx.devices.create(
        id=DeviceId("porch"),
        type="dummy",
        config={"name": "porch", "pixel_count": 30},
        context=context_of_core(ledfx),
    )
    moved: list[list[object]] = [["lamp", 0, 9, False]]
    add_virtual(ledfx, "porch-own", "porch", moved, is_device="porch")
    ledfx.devices.get(DeviceId("porch")).update_config({"pixel_count": 40})
    await let_listeners_run()
    assert segments_of(ledfx, "porch-own") == moved


async def test_a_wled_probe_that_finds_more_leds_refits_its_virtual(
    ledfx: MagicMock,
) -> None:
    """A WLED connects from its stored LED count and probes the device
    meanwhile: a different count refits the virtuals on it."""
    ledfx.loop = asyncio.get_running_loop()
    ledfx.thread_executor = None
    ledfx.devices.create(
        id=KITCHEN,
        type="wled",
        config={"name": "kitchen", "ip_address": "127.0.0.1", "pixel_count": 30},
        context=context_of_core(ledfx),
    )
    add_virtual(
        ledfx, "kitchen", "kitchen", [["kitchen", 0, 29, False]], is_device="kitchen"
    )
    device = ledfx.devices.get(KITCHEN)
    assert isinstance(device, WLEDDevice)
    with patch("ledfx.devices.wled.WLED", return_value=fake_wled(40)):
        await device.async_initialize()
        async with asyncio.timeout(2):
            while segments_of(ledfx, "kitchen") != [["kitchen", 0, 39, False]]:
                await asyncio.sleep(0.01)
    assert device.pixel_count == 40
    await device.async_shutdown()
