"""Both protocols of Open Pixel Control keep the scalar RGB conversion semantics."""

import struct

import numpy as np
import pytest

from ledfx.devices.open_pixel_control import opc_message
from tests.native_sender_helpers import CaptureOPC, capture_packets, make_device
from tests.test_utilities.device_output import flush_and_wait


@pytest.mark.parametrize("dtype", ["float32", "float64", "int16", "uint8"])
@pytest.mark.parametrize("count", [1, 17, 1000])
async def test_opc_matches_scalar_clamping_and_truncation(
    dtype: str, count: int
) -> None:
    rng = np.random.default_rng(2058)
    data = rng.uniform(-100, 400, (count * 2, 3)).astype(dtype)[::2, ::-1]
    original = data.copy()
    expected = struct.pack(">BBH", 0, 0, count * 3) + bytes(
        min(255, max(0, int(value))) for row in data for value in row
    )
    device = await make_device(CaptureOPC, count, sync_mode="UDP")
    flush_and_wait(device, data)
    assert capture_packets(device) == [expected]
    assert opc_message(data, 0) == expected
    np.testing.assert_array_equal(data, original)
    await device.async_shutdown()


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf")])
async def test_opc_sends_no_nonfinite_channels(value: float) -> None:
    device = await make_device(CaptureOPC, 1, sync_mode="UDP")
    frame = np.array([[0, value, 255]])
    flush_and_wait(device, frame)
    assert not capture_packets(device)
    with pytest.raises(ValueError, match="nonfinite"):
        opc_message(frame, 0)
    await device.async_shutdown()


@pytest.mark.parametrize("shape", [(1, 4), (2, 3), (3,)])
async def test_opc_sends_no_frame_of_another_shape(shape: tuple[int, ...]) -> None:
    device = await make_device(CaptureOPC, 1, sync_mode="UDP")
    flush_and_wait(device, np.zeros(shape))
    assert not capture_packets(device)
    await device.async_shutdown()
