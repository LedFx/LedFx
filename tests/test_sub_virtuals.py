"""A new device's sub-virtuals (#2198): the device finds its parts
(Device.find_sub_virtuals) and the VirtualManager creates a virtual for each
(VirtualManager.add_sub_virtuals). DeviceManager.add_new_device joins the two.
"""

import asyncio
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from ledfx.configuration.fields import DeviceIdStr, VirtualIdStr
from ledfx.configuration.models import DevicePart, Segment
from ledfx.devices import SubVirtual
from ledfx.devices.dummy import DummyDevice
from ledfx.devices.lifx import LifxDevice
from ledfx.devices.wled import WLEDDevice
from ledfx.errors import NotFound
from tests.test_api_validation_responses import _devices
from tests.test_utilities.device_context import device_context
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_lifx import a_mirror_on_the_network
from tests.test_utilities.fake_wled import fake_wled
from tests.test_utilities.virtuals_core import (
    add_virtual,
    entry_ids,
    install_virtuals,
    running_core,
    stop_virtuals,
)


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def test_each_part_gets_a_stored_and_saved_virtual(ledfx: MagicMock) -> None:
    ledfx.config_store.request_save.reset_mock()
    ledfx.virtuals.add_sub_virtuals(
        DeviceIdStr("strip"),
        [
            SubVirtual("front", "Front", "mdi:mirror", [(0, 9)], rows=1),
            SubVirtual("back", "Back", None, [(10, 29), (40, 49)], rows=2),
        ],
    )

    front = ledfx.virtuals.get_or_raise(VirtualIdStr("strip-front"))
    back = ledfx.virtuals.get_or_raise(VirtualIdStr("strip-back"))
    assert front.config.name == "strip-Front"
    # No icon comes from the name, so the part's icon is used, else "wled".
    assert front.config.icon_name == "mdi:mirror"
    assert back.config.icon_name == "wled"
    assert front.config.transition_time == 0
    assert back.config.rows == 2
    assert front.segments == [["strip", 0, 9, False]]
    assert back.segments == [["strip", 10, 29, False], ["strip", 40, 49, False]]
    assert front.auto_generated and front.is_device is False
    assert front.part_of == DevicePart(device_id="strip", part="front")
    assert back.part_of == DevicePart(device_id="strip", part="back")
    assert entry_ids(ledfx)[-2:] == ["strip-front", "strip-back"]
    stored = front.entry
    assert stored is not None
    assert stored.segments == front.segments and stored.auto_generated
    assert stored.part_of == front.part_of
    # A save asked for each entry added; the store's debounce writes the
    # two together.
    assert ledfx.config_store.request_save.call_count == 2


def test_a_part_that_has_a_virtual_gets_no_second_one(ledfx: MagicMock) -> None:
    """The device's part is found by its link, so asking again makes no
    "-1" twin, and saves nothing."""
    front = [SubVirtual("front", "Front", None, [(0, 9)], rows=1)]
    ledfx.virtuals.add_sub_virtuals(DeviceIdStr("strip"), front)
    before = entry_ids(ledfx)
    ledfx.config_store.request_save.reset_mock()

    ledfx.virtuals.add_sub_virtuals(DeviceIdStr("strip"), front)

    assert entry_ids(ledfx) == before
    ledfx.config_store.request_save.assert_not_called()


def test_a_virtual_named_like_a_part_does_not_stand_in_for_it(
    ledfx: MagicMock,
) -> None:
    """A user virtual that took the part's name first is not the part: the
    part still gets a virtual of its own, linked to the device."""
    add_virtual(ledfx, "strip-front", "strip-Front", [["strip", 0, 9, False]])

    ledfx.virtuals.add_sub_virtuals(
        DeviceIdStr("strip"), [SubVirtual("front", "Front", None, [(0, 9)], rows=1)]
    )

    user_virtual = ledfx.virtuals.get_or_raise(VirtualIdStr("strip-front"))
    part = ledfx.virtuals.part_virtual(DeviceIdStr("strip"), "front")
    assert user_virtual.part_of is None
    assert part is not None and part is not user_virtual
    assert part.part_of == DevicePart(device_id="strip", part="front")


def test_a_part_that_outlives_its_device_stops_being_its_part(
    ledfx: MagicMock,
) -> None:
    """A part virtual the user spread onto another device keeps running when
    its device goes, as an ordinary virtual: a device added again later
    gets a new virtual for that part."""
    ledfx.virtuals.add_sub_virtuals(
        DeviceIdStr("matrix"), [SubVirtual("top", "Top", None, [(0, 7)], rows=1)]
    )
    top = ledfx.virtuals.part_virtual(DeviceIdStr("matrix"), "top")
    assert top is not None
    ledfx.virtuals.set_segments(
        VirtualIdStr(top.id),
        [Segment("matrix", 0, 7, False), Segment("strip", 0, 9, False)],
    )

    ledfx.virtuals.remove_device(DeviceIdStr("matrix"))

    survivor = ledfx.virtuals.get_or_raise(VirtualIdStr(top.id))
    assert survivor.part_of is None
    stored = survivor.entry
    assert stored is not None and stored.part_of is None


def test_a_part_moved_off_its_device_stops_being_its_part(
    ledfx: MagicMock,
) -> None:
    """A part virtual the user moved entirely onto another device is not
    touched when its device goes, but it stops being that device's part,
    so the device added again gets a new virtual for the part."""
    ledfx.virtuals.add_sub_virtuals(
        DeviceIdStr("matrix"), [SubVirtual("top", "Top", None, [(0, 7)], rows=1)]
    )
    top = ledfx.virtuals.part_virtual(DeviceIdStr("matrix"), "top")
    assert top is not None
    ledfx.virtuals.set_segments(VirtualIdStr(top.id), [Segment("strip", 0, 9, False)])

    ledfx.virtuals.remove_device(DeviceIdStr("matrix"))

    moved = ledfx.virtuals.get_or_raise(VirtualIdStr(top.id))
    assert moved.part_of is None
    stored = moved.entry
    assert stored is not None and stored.part_of is None
    # add_sub_virtuals skips a part that already has a virtual: none does.
    assert ledfx.virtuals.part_virtual(DeviceIdStr("matrix"), "top") is None


def test_a_part_left_with_no_pixels_goes_with_its_device(ledfx: MagicMock) -> None:
    ledfx.virtuals.add_sub_virtuals(
        DeviceIdStr("matrix"), [SubVirtual("top", "Top", None, [(0, 7)], rows=1)]
    )

    ledfx.virtuals.remove_device(DeviceIdStr("matrix"))

    assert ledfx.virtuals.part_virtual(DeviceIdStr("matrix"), "top") is None
    assert "matrix-top" not in entry_ids(ledfx)


def test_a_stored_part_link_is_loaded(ledfx: MagicMock) -> None:
    virtual = add_virtual(
        ledfx,
        "strip-left",
        "strip-Left",
        [["strip", 0, 9, False]],
        part_of={"device_id": "strip", "part": "segment-0"},
    )
    assert virtual.part_of == DevicePart(device_id="strip", part="segment-0")
    assert ledfx.virtuals.part_virtual(DeviceIdStr("strip"), "segment-0") is virtual


def test_no_parts_create_and_save_nothing(ledfx: MagicMock) -> None:
    before = entry_ids(ledfx)
    ledfx.config_store.request_save.reset_mock()
    ledfx.virtuals.add_sub_virtuals(DeviceIdStr("strip"), [])
    assert entry_ids(ledfx) == before
    ledfx.config_store.request_save.assert_not_called()


def test_parts_of_an_unknown_device_are_refused(ledfx: MagicMock) -> None:
    with pytest.raises(NotFound):
        ledfx.virtuals.add_sub_virtuals(
            DeviceIdStr("nope"),
            [SubVirtual("front", "Front", None, [(0, 9)], rows=1)],
        )


async def test_a_new_device_gets_the_virtuals_of_its_parts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core = install_virtuals(fake_ledfx())
    devices = _devices(core)
    devices._objects = {}
    parts = [SubVirtual("top", "Top", None, [(0, 4)], rows=1)]
    try:
        with patch.object(
            DummyDevice, "find_sub_virtuals", AsyncMock(return_value=parts)
        ):
            await devices.add_new_device("dummy", {"name": "d", "pixel_count": 10})
        assert entry_ids(core) == ["d", "d-top"]
        top = core.virtuals.get_or_raise(VirtualIdStr("d-top"))
        assert top.segments == [["d", 0, 4, False]]
        assert top.part_of == DevicePart(device_id="d", part="top")
    finally:
        stop_virtuals(core)


class ScriptedReads:
    """find_sub_virtuals for two adds of one device id: each call waits for
    its own release, then returns its own parts."""

    def __init__(self, *parts: list[SubVirtual]) -> None:
        self.parts = list(parts)
        self.started = [asyncio.Event() for _ in parts]
        self.released = [asyncio.Event() for _ in parts]
        self.calls = 0

    async def find_sub_virtuals(self) -> list[SubVirtual]:
        call = self.calls
        self.calls += 1
        self.started[call].set()
        await self.released[call].wait()
        return self.parts[call]


async def test_a_replacement_device_gets_no_stale_parts() -> None:
    """A device removed while its parts are read, and a replacement added
    under the same id: the old read, finishing first, adds nothing, and
    the replacement gets its own parts."""
    core = install_virtuals(fake_ledfx())
    devices = _devices(core)
    devices._objects = {}
    reads = ScriptedReads(
        [SubVirtual("top", "Top", None, [(0, 4)], rows=1)],
        [SubVirtual("top", "Top", None, [(5, 9)], rows=1)],
    )
    config = {"name": "d", "pixel_count": 10}
    try:
        with patch.object(DummyDevice, "find_sub_virtuals", reads.find_sub_virtuals):
            removed_add = asyncio.ensure_future(
                devices.add_new_device("dummy", dict(config))
            )
            await reads.started[0].wait()
            core.virtuals.remove_device(DeviceIdStr("d"))
            replacement_add = asyncio.ensure_future(
                devices.add_new_device("dummy", dict(config))
            )
            await reads.started[1].wait()
            reads.released[0].set()
            await removed_add
            reads.released[1].set()
            replacement = await replacement_add

        assert replacement.id == "d"
        top = core.virtuals.part_virtual(DeviceIdStr("d"), "top")
        assert top is not None
        assert top.segments == [["d", 5, 9, False]]
        assert entry_ids(core) == ["d", "d-top"]
    finally:
        stop_virtuals(core)


def segmented_wled() -> WLEDDevice:
    """A WLED device that imports its segments, on the test's running
    loop."""
    config = WLEDDevice.Config.model_validate(
        {
            "name": "wled",
            "ip_address": "127.0.0.1",
            "pixel_count": 60,
            "create_segments": True,
        }
    )
    return WLEDDevice(device_context(), config)


async def test_wled_has_a_part_for_each_segment() -> None:
    device = segmented_wled()
    wled = fake_wled(60)
    wled.get_segments = AsyncMock(
        return_value=[
            {"id": 0, "start": 0, "stop": 30, "n": "Left"},
            {"id": 1, "start": 30, "stop": 60},
            {"id": 2, "start": 60, "stop": 60},
        ]
    )
    with patch("ledfx.devices.wled.WLED", return_value=wled):
        assert await device.find_sub_virtuals() == [
            SubVirtual("segment-0", "Left", None, [(0, 29)], rows=1),
            SubVirtual("segment-1", "Seg-1", None, [(30, 59)], rows=1),
        ]


async def test_a_wled_that_does_not_answer_is_added_without_its_segments(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = segmented_wled()
    wled = fake_wled(60)
    wled.get_segments = AsyncMock(
        side_effect=ValueError("WLED 127.0.0.1: Failed to connect")
    )
    with patch("ledfx.devices.wled.WLED", return_value=wled):
        assert await device.find_sub_virtuals() == []
    assert "segments were not imported" in caplog.text


async def test_a_lifx_mirror_has_a_part_for_each_ring() -> None:
    """Both rings, every time: the VirtualManager skips a ring that has its
    virtual already, by the ring's link to the device. The device does not
    look its virtuals up."""
    config = LifxDevice.Config.model_validate(
        {"name": "Mirror", "ip_address": "127.0.0.1"}
    )
    device = LifxDevice(device_context(), config)
    with a_mirror_on_the_network():
        await device.async_initialize()
    rings = [
        SubVirtual("front", "Front", "mdi:mirror", [(0, 24)], rows=1),
        SubVirtual("back", "Back", "mdi:mirror", [(25, 49)], rows=1),
    ]
    assert await device.find_sub_virtuals() == rings
    await device.async_shutdown()


async def test_a_device_has_no_parts_by_default() -> None:
    assert await object.__new__(DummyDevice).find_sub_virtuals() == []
