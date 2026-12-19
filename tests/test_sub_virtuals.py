"""A new device's sub-virtuals (#2198): the device finds its parts
(Device.find_sub_virtuals) and the VirtualManager creates a virtual for each
(VirtualManager.add_sub_virtuals). DeviceManager.add_new_device joins the two.
"""

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from ledfx.configuration.fields import DeviceIdStr, VirtualIdStr
from ledfx.devices import SubVirtual
from ledfx.devices.dummy import DummyDevice
from ledfx.devices.lifx import LifxDevice
from ledfx.devices.wled import WLEDDevice
from ledfx.errors import NotFound
from tests.test_api_validation_responses import _devices
from tests.test_utilities.device_output import device_core
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_wled import fake_wled
from tests.test_utilities.virtuals_core import (
    entry_ids,
    install_virtuals,
    running_core,
    stop_virtuals,
)


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def test_each_part_gets_a_stored_virtual_and_one_save(ledfx: MagicMock) -> None:
    ledfx.config_store.request_save.reset_mock()
    ledfx.virtuals.add_sub_virtuals(
        DeviceIdStr("strip"),
        [
            SubVirtual("Front", "mdi:mirror", [(0, 9)], rows=1),
            SubVirtual("Back", None, [(10, 29), (40, 49)], rows=2),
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
    assert entry_ids(ledfx)[-2:] == ["strip-front", "strip-back"]
    stored = front.entry
    assert stored is not None
    assert stored.segments == front.segments and stored.auto_generated
    ledfx.config_store.request_save.assert_called_once()


def test_no_parts_create_and_save_nothing(ledfx: MagicMock) -> None:
    before = entry_ids(ledfx)
    ledfx.config_store.request_save.reset_mock()
    ledfx.virtuals.add_sub_virtuals(DeviceIdStr("strip"), [])
    assert entry_ids(ledfx) == before
    ledfx.config_store.request_save.assert_not_called()


def test_parts_of_an_unknown_device_are_refused(ledfx: MagicMock) -> None:
    with pytest.raises(NotFound):
        ledfx.virtuals.add_sub_virtuals(
            DeviceIdStr("nope"), [SubVirtual("Front", None, [(0, 9)], rows=1)]
        )


async def test_a_new_device_gets_the_virtuals_of_its_parts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core = install_virtuals(fake_ledfx())
    devices = _devices(core)
    devices._objects = {}
    parts = [SubVirtual("Top", None, [(0, 4)], rows=1)]
    try:
        with patch.object(
            DummyDevice, "find_sub_virtuals", AsyncMock(return_value=parts)
        ):
            await devices.add_new_device("dummy", {"name": "d", "pixel_count": 10})
        assert entry_ids(core) == ["d", "d-top"]
        top = core.virtuals.get_or_raise(VirtualIdStr("d-top"))
        assert top.segments == [["d", 0, 4, False]]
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
    return WLEDDevice(device_core(), config)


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
            SubVirtual("Left", None, [(0, 29)], rows=1),
            SubVirtual("Seg-1", None, [(30, 59)], rows=1),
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


async def test_a_lifx_mirror_has_a_part_for_each_ring_not_yet_made() -> None:
    device = object.__new__(LifxDevice)
    device._config = LifxDevice.config_model().model_construct(name="Mirror")
    device._lifx_type = "mirror"
    device._zone_count = 50
    device._front_zone_count = 25
    device._ledfx = MagicMock()
    device._ledfx.virtuals.get.return_value = None
    assert await device.find_sub_virtuals() == [
        SubVirtual("Front", "mdi:mirror", [(0, 24)], rows=1),
        SubVirtual("Back", "mdi:mirror", [(25, 49)], rows=1),
    ]

    def only_front_exists(virtual_id: str) -> MagicMock | None:
        return MagicMock() if virtual_id == "mirror-front" else None

    device._ledfx.virtuals.get.side_effect = only_front_exists
    assert await device.find_sub_virtuals() == [
        SubVirtual("Back", "mdi:mirror", [(25, 49)], rows=1)
    ]


async def test_a_device_has_no_parts_by_default() -> None:
    assert await object.__new__(DummyDevice).find_sub_virtuals() == []
