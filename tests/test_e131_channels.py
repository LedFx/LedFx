"""Which channel of an sACN universe gets what."""

import numpy as np
import pytest

from ledfx.errors import RefusedConfig
from tests.e131_helpers import decode_packet
from tests.native_sender_helpers import CaptureE131, capture_packets, make_device

ORANGE_AND_TEAL = np.array([[250, 120, 30], [10, 200, 180]], dtype=np.float64)


async def universes_sent(
    frame: np.ndarray[tuple[int, ...], np.dtype[np.float64]], **settings: object
) -> dict[object, bytes]:
    """The 512 channels of each universe that go out for one frame."""
    device = await make_device(CaptureE131, len(frame), **settings)
    try:
        device.flush(frame)
        packets = [decode_packet(packet) for packet in capture_packets(device)]
    finally:
        await device.async_shutdown()
    sent: dict[object, bytes] = {}
    for packet in packets:
        if packet["kind"] == "data":
            payload = packet["payload"]
            assert isinstance(payload, bytes)
            sent[packet["universe"]] = payload
    return sent


def _filled(*channels: int) -> bytes:
    return bytes(channels).ljust(512, b"\0")


async def test_without_the_new_settings_the_leds_have_the_channels_they_always_had() -> (
    None
):
    assert await universes_sent(ORANGE_AND_TEAL, channel_offset=2) == {
        1: _filled(0, 0, 250, 120, 30, 10, 200, 180)
    }
    # 170 LEDs fill 510 channels, and the next one goes to the next universe.
    frame = np.tile(ORANGE_AND_TEAL[:1], (171, 1))
    assert await universes_sent(frame) == {
        1: _filled(*[250, 120, 30] * 170),
        2: _filled(250, 120, 30),
    }


async def test_each_light_gets_its_channels_before_and_after_the_color() -> None:
    sent = await universes_sent(
        ORANGE_AND_TEAL,
        channel_offset=1,
        pre_amble="255, 0",
        post_amble="7",
        pixels_per_device=1,
    )
    assert sent == {1: _filled(0, 255, 0, 250, 120, 30, 7, 255, 0, 10, 200, 180, 7)}


@pytest.mark.parametrize("setting", ["pre_amble", "post_amble"])
@pytest.mark.parametrize("values", ["256", "255, x", "-1", "1.5"])
async def test_what_is_no_channel_value_is_refused(setting: str, values: str) -> None:
    device = await make_device(CaptureE131, 1)
    try:
        with pytest.raises(RefusedConfig) as refused:
            device.update_config({setting: values})
        assert refused.value.setting == setting
    finally:
        await device.async_shutdown()


async def test_colors_go_out_in_the_order_of_the_leds_with_white_last() -> None:
    sent = await universes_sent(ORANGE_AND_TEAL, rgb_order="GRB", white_mode="Accurate")
    assert sent == {1: _filled(90, 220, 0, 30, 190, 0, 170, 10)}
