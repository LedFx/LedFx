"""Nanoleaf's TCP frames convert colours as its UDP frames do: levels
clamp to 0..255, then truncate, and a NaN or infinite level is refused
(ValueError) in both modes. TCP frames are encoded by ledfx_senders'
encode_nanoleaf_anim_data, which replaced an encoder of LedFx's own."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from unittest.mock import patch

import numpy as np
import pytest
from ledfx_senders import NanoleafSender
from ledfx_senders.encoders import encode_nanoleaf_anim_data
from numpy.typing import NDArray

from ledfx.devices.nanoleaf import NanoleafDevice
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import settle
from tests.test_utilities.fake_nanoleaf import (
    TOKEN,
    CaptureNanoleafSenders,
    FakeNanoleaf,
    running_nanoleaf,
)


def udp_rgb(frame: NDArray[np.number], panel_ids: tuple[int, ...]) -> bytes:
    """The RGB bytes NanoleafSender puts in its version 2 datagram."""
    sender = NanoleafSender._test_sender(
        destination="127.0.0.1",
        port=60222,
        version=2,
        panel_ids=panel_ids,
        mode="capture",
    )
    try:
        sender.send(frame)
        packet = sender._engine.captures()[0][0]
    finally:
        sender.close()
    return b"".join(packet[4 + 8 * i : 7 + 8 * i] for i in range(len(panel_ids)))


def test_anim_data_lists_each_panel_in_layout_order() -> None:
    frame = np.array([[17, 34, 51], [68, 85, 102]], dtype=np.uint8)
    expected = "2 7 1 17 34 51 0 0 9 1 68 85 102 0 0"
    assert encode_nanoleaf_anim_data(frame, 1, (7, 9)) == expected


@pytest.mark.parametrize("dtype", [np.float64, np.float32, np.longdouble])
@pytest.mark.parametrize(
    ("version", "panel_ids", "anim_data"),
    [
        (
            1,
            (200, 3, 17, 255),
            "4 200 1 0 0 1 0 0 3 1 127 254 255 0 0 17 1 255 255 0 0 0 255 1 12 255 0 0 0",
        ),
        (
            2,
            (65535, 0, 300, 17),
            "4 65535 1 0 0 1 0 0 0 1 127 254 255 0 0 300 1 255 255 0 0 0 17 1 12 255 0 0 0",
        ),
    ],
)
def test_anim_data_is_what_ledfx_encoded_itself(
    dtype: type[np.floating],
    version: int,
    panel_ids: tuple[int, ...],
    anim_data: str,
) -> None:
    # Golden: recorded from the Python encoder the native one replaced.
    frame = np.array(
        [
            [0.0, 0.99, 1.0],
            [127.5, 254.5, 255.0],
            [255.9, 256.0, -0.5],
            [12.0, 1e30, -1e30],
        ],
        dtype=dtype,
    )
    assert encode_nanoleaf_anim_data(frame, version, panel_ids) == anim_data


@pytest.mark.parametrize(
    "frame",
    [
        np.array([[1e300, -1e300, 255.9], [2.0**63, -(2.0**63), 0.99]]),
        np.array([[3e38, -3e38, 256.0], [-0.99, 1e10, 255.5]], dtype=np.float32),
        np.array([[60000, -60000, 255.9], [256, -1, 1.5]], dtype=np.float16),
        np.array([[2**64 - 1, 2**63, 255], [256, 0, 1]], dtype=np.uint64),
        np.array([[2**63 - 1, -(2**63), 300], [-1, 0, 255]], dtype=np.int64),
        np.array(
            [
                [np.finfo(np.longdouble).max, np.finfo(np.longdouble).min, 255.9],
                [256, -1, 1.5],
            ],
            dtype=np.longdouble,
        ),
    ],
)
def test_levels_clamp_then_truncate_like_the_udp_sender(
    frame: NDArray[np.number],
) -> None:
    rgb = udp_rgb(frame, (11, 12))
    first, second = rgb[:3], rgb[3:]
    expected = (
        f"2 11 1 {first[0]} {first[1]} {first[2]} 0 0"
        f" 12 1 {second[0]} {second[1]} {second[2]} 0 0"
    )
    assert encode_nanoleaf_anim_data(frame, 2, (11, 12)) == expected


def test_a_huge_level_is_full_brightness_not_black() -> None:
    frame = np.array([[1e300, -1e300, 255.9], [2.0**63, 1e19, 0.99]])
    assert (
        encode_nanoleaf_anim_data(frame, 2, (1, 2))
        == "2 1 1 255 0 255 0 0 2 1 255 255 0 0 0"
    )


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf")])
@pytest.mark.parametrize("dtype", [np.float64, np.float32, np.float16, np.longdouble])
def test_a_nonfinite_level_is_refused_like_the_udp_sender(
    bad: float, dtype: type[np.floating]
) -> None:
    frame = np.array([[1, 2, 3], [4, 5, bad]], dtype=dtype)
    with pytest.raises(ValueError):
        encode_nanoleaf_anim_data(frame, 2, (1, 2))
    with pytest.raises(ValueError):
        udp_rgb(frame, (1, 2))


@pytest.mark.parametrize(
    ("version", "panel_ids"),
    [
        (1, (256,)),
        (1, (-1,)),
        (1, tuple(range(256))),
        (2, (65536,)),
        (2, tuple(range(8189))),
        (2, (1, 1)),
        (1, (3, 4, 3)),
        (2, (True,)),
        (0, (1,)),
        (3, (1,)),
    ],
)
def test_a_layout_the_udp_sender_refuses_is_refused(
    version: int, panel_ids: tuple[int, ...]
) -> None:
    frame = np.zeros((len(panel_ids), 3), dtype=np.uint8)
    with pytest.raises((ValueError, TypeError)):
        encode_nanoleaf_anim_data(frame, version, panel_ids)


@pytest.mark.parametrize(
    "frame",
    [np.zeros((1, 3)), np.zeros((3, 3)), np.zeros((2, 4)), np.zeros(6)],
)
def test_a_frame_that_does_not_fit_the_layout_is_refused(
    frame: NDArray[np.number],
) -> None:
    with pytest.raises(ValueError):
        encode_nanoleaf_anim_data(frame, 2, (1, 2))


@asynccontextmanager
async def streaming_panel(
    sync_mode: str, capture: CaptureNanoleafSenders
) -> AsyncGenerator[tuple[FakeNanoleaf, NanoleafDevice], None]:
    async with running_nanoleaf() as panel:
        config = NanoleafDevice.Config.model_validate(
            {
                "name": "panels",
                "ip_address": "127.0.0.1",
                "port": panel.port,
                "auth_token": TOKEN,
                "sync_mode": sync_mode,
                "model": "NL29",
                "pixel_layout": [{"panelId": 7}, {"panelId": 9}],
                "pixel_count": 2,
            }
        )
        device = NanoleafDevice(device_context(), config)
        with patch("ledfx.devices.nanoleaf.NanoleafSender", side_effect=capture.sender):
            device.activate()
            await settle(device)
            yield panel, device
            await device.async_shutdown()


@pytest.mark.parametrize("sync_mode", ["TCP", "UDP"])
async def test_a_nan_frame_is_refused_alike_in_both_modes(sync_mode: str) -> None:
    capture = CaptureNanoleafSenders()
    async with streaming_panel(sync_mode, capture) as (panel, device):
        with pytest.raises(ValueError):
            device.flush(np.array([[1.0, 2.0, 3.0], [4.0, 5.0, np.nan]]))
        # Nothing went out, the output stays open, and the next frame
        # is sent.
        assert panel.frames == [] and capture.datagrams() == 0
        assert device.online
        device.flush(np.array([[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]]))
        if sync_mode == "TCP":
            await panel.wait_for_frames(1)
            assert panel.frames == ["2 7 1 1 2 3 0 0 9 1 4 5 6 0 0"]
        else:
            assert capture.datagrams() == 1


@pytest.mark.parametrize("sync_mode", ["TCP", "UDP"])
async def test_no_output_opens_before_setup_reads_the_layout(sync_mode: str) -> None:
    async with running_nanoleaf() as panel:
        config = NanoleafDevice.Config.model_validate(
            {
                "name": "panels",
                "ip_address": "127.0.0.1",
                "port": panel.port,
                "auth_token": TOKEN,
                "sync_mode": sync_mode,
            }
        )
        device = NanoleafDevice(device_context(), config)
        device.activate()
        await settle(device)
        assert not device.online
        # Dropped: there is no output to refuse it.
        device.flush(np.zeros((1, 3)))
        assert panel.requests == []
        await device.async_shutdown()
