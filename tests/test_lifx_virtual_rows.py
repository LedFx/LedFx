"""LifxDevice._update_virtual_rows with and without a detected matrix height.

A matrix device that reports no tiles keeps _matrix_height at 0. VirtualConfig
needs rows >= 1, so the rows update must be skipped, not raise (#2043).
"""

from collections.abc import Mapping
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from ledfx.configuration.models import VirtualConfig
from ledfx.devices.lifx import LifxDevice

DEVICE_ID = "lifx-ceiling"


def _device(matrix_height: int, virtual: MagicMock) -> LifxDevice:
    """A LifxDevice with only what _update_virtual_rows reads; no I/O."""
    device = object.__new__(LifxDevice)
    device.__dict__["_id"] = DEVICE_ID
    device._ledfx = SimpleNamespace(virtuals=SimpleNamespace(values=lambda: [virtual]))
    device._matrix_height = matrix_height
    return device


def _virtual(rows: int) -> MagicMock:
    virtual = MagicMock()
    virtual.id = DEVICE_ID
    virtual.is_device = DEVICE_ID
    virtual.config.rows = rows

    def update_config(config: Mapping[str, object]) -> None:
        # The real update validates through VirtualConfig: rows=0 raises.
        VirtualConfig.model_validate({"name": "x", **config})

    virtual.update_config.side_effect = update_config
    return virtual


def test_rows_zero_is_rejected_by_virtual_config() -> None:
    # The premise of the guard: a 0-row update would raise.
    with pytest.raises(ValidationError):
        VirtualConfig.model_validate({"name": "x", "rows": 0})


def test_no_tiles_leaves_the_virtual_rows_alone() -> None:
    virtual = _virtual(rows=1)
    _device(0, virtual)._update_virtual_rows()
    virtual.update_config.assert_not_called()


def test_detected_height_updates_the_virtual_rows() -> None:
    virtual = _virtual(rows=1)
    _device(8, virtual)._update_virtual_rows()
    virtual.update_config.assert_called_once_with({"rows": 8})
