"""A LIFX matrix reports its detected height as the device's rows, and
reports nothing when it has no tiles.

A matrix device that reports no tiles has no height. VirtualConfig needs
rows >= 1, so nothing is reported then (#2043). A height is reported
through DeviceGeometryChangedEvent; the VirtualManager applies it (#2198).
"""

import pytest
from lifx import TileInfo
from pydantic import ValidationError

from ledfx.configuration.models import VirtualConfig
from ledfx.devices.lifx import LifxDevice
from ledfx.events import DeviceGeometryChangedEvent
from tests.test_utilities.device_output import device_core
from tests.test_utilities.fake_lifx import a_matrix_on_the_network, tile


async def detect_matrix(tiles: list[TileInfo]) -> list[DeviceGeometryChangedEvent]:
    """Detect a matrix with tiles; the rows events it fired."""
    config = LifxDevice.Config.model_validate(
        {"name": "ceiling", "ip_address": "192.0.2.1"}
    )
    core = device_core()
    device = LifxDevice(core, config)
    with a_matrix_on_the_network(tiles):
        await device.async_initialize()
    await device.async_shutdown()
    return [
        call.args[0]
        for call in core.events.fire_event.call_args_list
        if isinstance(call.args[0], DeviceGeometryChangedEvent)
        and call.args[0].rows is not None
    ]


def test_rows_zero_is_rejected_by_virtual_config() -> None:
    # The premise of the guard: a 0-row virtual would not validate.
    with pytest.raises(ValidationError):
        VirtualConfig.model_validate({"name": "x", "rows": 0})


async def test_no_tiles_reports_no_rows() -> None:
    assert await detect_matrix([]) == []


async def test_a_detected_height_is_reported_as_rows() -> None:
    (event,) = await detect_matrix([tile(0.0), tile(8.0)])
    assert event.rows == 16
