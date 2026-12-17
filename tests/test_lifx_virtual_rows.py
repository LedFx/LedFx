"""LifxDevice._report_matrix_rows with and without a detected matrix height.

A matrix device that reports no tiles keeps _matrix_height at 0. VirtualConfig
needs rows >= 1, so nothing is reported then (#2043). A height is reported
through DeviceGeometryChangedEvent; the VirtualManager applies it (#2198).
"""

from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from ledfx.configuration.models import VirtualConfig
from ledfx.devices.lifx import LifxDevice
from ledfx.events import DeviceGeometryChangedEvent

DEVICE_ID = "lifx-ceiling"


def _device(matrix_height: int) -> LifxDevice:
    """A LifxDevice with only what _report_matrix_rows reads; no I/O."""
    device = object.__new__(LifxDevice)
    device.__dict__["_id"] = DEVICE_ID
    device._ledfx = MagicMock()
    device._matrix_height = matrix_height
    return device


def test_rows_zero_is_rejected_by_virtual_config() -> None:
    # The premise of the guard: a 0-row virtual would not validate.
    with pytest.raises(ValidationError):
        VirtualConfig.model_validate({"name": "x", "rows": 0})


def test_no_tiles_reports_no_rows() -> None:
    device = _device(0)
    device._report_matrix_rows()
    device._ledfx.events.fire_event.assert_not_called()


def test_a_detected_height_is_reported_as_rows() -> None:
    device = _device(8)
    device._report_matrix_rows()
    (event,) = device._ledfx.events.fire_event.call_args.args
    assert isinstance(event, DeviceGeometryChangedEvent)
    assert (event.device_id, event.rows) == (DEVICE_ID, 8)
