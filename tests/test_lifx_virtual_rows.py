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
from ledfx.devices import MatrixShape
from ledfx.devices.lifx import LifxDevice
from ledfx.events import DeviceGeometryChangedEvent
from tests.test_utilities.device_context import device_context_parts
from tests.test_utilities.device_output import settle
from tests.test_utilities.fake_lifx import a_matrix_on_the_network, tile
from tests.test_utilities.sentences import key_of


async def detect_matrix(tiles: list[TileInfo]) -> list[DeviceGeometryChangedEvent]:
    """Detect a matrix with tiles; the rows events it fired."""
    config = LifxDevice.Config.model_validate(
        {"name": "ceiling", "ip_address": "192.0.2.1"}
    )
    parts = device_context_parts()
    device = LifxDevice(parts.context, config)
    with a_matrix_on_the_network(tiles):
        await device.async_initialize()
    await device.async_shutdown()
    return [
        event
        for event in parts.events.fired
        if isinstance(event, DeviceGeometryChangedEvent) and event.rows is not None
    ]


def test_rows_zero_is_rejected_by_virtual_config() -> None:
    # The premise of the guard: a 0-row virtual would not validate.
    no_rows: dict[str, object] = {"name": "x", "rows": 0}
    with pytest.raises(ValidationError):
        VirtualConfig.model_validate(no_rows)


async def test_no_tiles_reports_no_rows() -> None:
    assert await detect_matrix([]) == []


async def test_a_matrix_with_no_tiles_yet_is_detected_again_later() -> None:
    """A device that has not found its tiles yet answers with none: it is
    not driven at the size its config holds."""
    config = LifxDevice.Config.model_validate(
        {"name": "ceiling", "ip_address": "192.0.2.1"}
    )
    device = LifxDevice(device_context_parts().context, config)
    with a_matrix_on_the_network([]):
        await device.async_initialize()
        assert device.running_type is None
        device.activate()
        await settle(device)
    assert device.trouble is not None
    assert key_of(device.trouble.told) == "lifx_tiles_not_found"
    device.deactivate()
    await settle(device)
    with a_matrix_on_the_network([tile(0.0)]):
        await device.async_initialize()
    assert device.running_type == "matrix"
    assert device.pixel_count == 64
    await device.async_shutdown()


async def test_a_detected_height_is_reported_as_rows() -> None:
    (event,) = await detect_matrix([tile(0.0), tile(1.0)])
    assert event.rows == 16


@pytest.mark.parametrize(
    ("tiles", "shape"),
    [([], None), ([tile(0.0), tile(1.0)], MatrixShape(rows=16, columns=8))],
)
async def test_a_detected_matrix_is_the_devices_shape(
    tiles: list[TileInfo], shape: MatrixShape | None
) -> None:
    config = LifxDevice.Config.model_validate(
        {"name": "ceiling", "ip_address": "192.0.2.1"}
    )
    device = LifxDevice(device_context_parts().context, config)
    assert device.matrix_shape is None
    with a_matrix_on_the_network(tiles):
        await device.async_initialize()
    assert device.matrix_shape == shape
    # At another address it may be another device.
    device.update_config({"ip_address": "192.0.2.2"})
    assert device.matrix_shape is None
    await device.async_shutdown()
