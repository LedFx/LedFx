"""The frames LedFx streams to LIFX strips, tiles, Ceilings and Mirrors: what an
emulated light shows is what lifx-async's own Animator would have it show."""

import asyncio
import copy
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest
from ledfx_senders import LifxSender
from lifx import Animator, MatrixLight, MirrorLight, MultiZoneLight
from lifx.exceptions import LifxUnsupportedCommandError
from lifx_emulator import EmulatedLifxServer
from lifx_emulator.devices import DeviceManager, EmulatedLifxDevice
from lifx_emulator.factories import create_device
from lifx_emulator.protocol.protocol_types import LightHsbk
from lifx_emulator.repositories import DeviceRepository
from numpy.typing import NDArray

from ledfx.devices import lifx, native_packet
from ledfx.devices.lifx import (
    LifxDevice,
    NoTilesYet,
    mirror_positions,
    read_led_order,
)
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import reason_offline, settle
from tests.test_utilities.fake_lifx import MIRROR_LAYOUT, MIRROR_PRODUCT_ID

SERIAL = "d073d9000009"
# Which way gravity pulls on each tile: upright, turned right, upside down and
# turned left, and one that lies on its back.
TURNED = [(0, -4096, 0), (4096, 0, 0), (0, 4096, 0), (-4096, 0, 0), (0, 0, 4096)]


def strip() -> EmulatedLifxDevice:
    """120 zones take two packets."""
    return create_device(product_id=38, serial=SERIAL, zone_count=120)


def turned_tiles() -> EmulatedLifxDevice:
    light = create_device(product_id=55, serial=SERIAL, tile_count=5)
    for tile, gravity in zip(light.state.tile_devices, TURNED, strict=True):
        tile["accel_meas_x"], tile["accel_meas_y"], tile["accel_meas_z"] = gravity
    return light


def candle() -> EmulatedLifxDevice:
    """One tile of 5 x 6."""
    return create_device(product_id=57, serial=SERIAL)


def ceiling() -> EmulatedLifxDevice:
    """16 x 8 pixels: drawn out of sight, then copied to where they show."""
    return create_device(product_id=201, serial=SERIAL)


def luna_on_its_side() -> EmulatedLifxDevice:
    """7 x 5 pixels, which show a picture of 5 x 7."""
    light = create_device(product_id=219, serial=SERIAL)
    [tile] = light.state.tile_devices
    tile["accel_meas_x"], tile["accel_meas_y"], tile["accel_meas_z"] = 0, 0, 4096
    return light


def mirror() -> EmulatedLifxDevice:
    return create_device(product_id=MIRROR_PRODUCT_ID, serial=SERIAL)


@asynccontextmanager
async def on_the_network(
    light: EmulatedLifxDevice, port: int = 0
) -> AsyncGenerator[int, None]:
    """Emulate light on loopback, and give its port."""
    server = EmulatedLifxServer(
        [light],
        DeviceManager(DeviceRepository()),
        bind_address="127.0.0.1",
        port=port,
        track_activity=False,
    )
    await server.start()
    endpoint = server.ipv4_endpoint
    assert endpoint is not None
    try:
        yield endpoint[1]
    finally:
        await server.stop()


@asynccontextmanager
async def streaming_to(port: int) -> AsyncGenerator[LifxDevice, None]:
    config = {"name": "Lamp", "ip_address": "127.0.0.1", "port": port}
    device = LifxDevice(device_context(), LifxDevice.Config.model_validate(config))
    await device.async_initialize()
    device.activate()
    await settle(device)
    try:
        yield device
    finally:
        await device.async_shutdown()


def shown(light: EmulatedLifxDevice) -> list[LightHsbk]:
    """The colours of the light's LEDs, in its own order."""
    if light.state.tile_devices:
        tiles = [tile["colors"] for tile in light.state.tile_devices]
        return copy.deepcopy([color for colors in tiles for color in colors])
    return copy.deepcopy(light.state.zone_colors)


async def next_look(light: EmulatedLifxDevice, before: list[LightHsbk]) -> None:
    """Wait until the light shows something else, and has shown all of it."""
    async with asyncio.timeout(5):
        while shown(light) == before:
            await asyncio.sleep(0.005)
    await asyncio.sleep(0.05)


def protocol_colors(rgb: NDArray[np.uint8]) -> list[tuple[int, int, int, int]]:
    """The colours as LedFx gave them to the Animator before it had a sender of
    its own."""
    levels = rgb.astype(np.float32) / 255.0
    r, g, b = levels[:, 0], levels[:, 1], levels[:, 2]
    maxc = np.maximum(np.maximum(r, g), b)
    delta = maxc - np.minimum(np.minimum(r, g), b)
    s = np.zeros_like(maxc)
    np.divide(delta, maxc, out=s, where=maxc > 0)
    h = np.zeros_like(r)
    red, green, blue = ((delta > 0) & (maxc == channel) for channel in (r, g, b))
    h[red] = ((g[red] - b[red]) / delta[red]) % 6
    h[green] = (b[green] - r[green]) / delta[green] + 2
    h[blue] = (r[blue] - g[blue]) / delta[blue] + 4
    protocol = [
        (share * 65535).astype(np.uint16).tolist() for share in (h / 6, s, maxc)
    ]
    return [(hue, sat, value, 3500) for hue, sat, value in zip(*protocol, strict=True)]


async def show_with_the_animator(port: int, frame: NDArray[np.uint8]) -> frozenset[int]:
    """Send frame as LedFx did through lifx-async. Gives the places of the light
    that have no LED: lifx-async keeps them dark, LedFx sends them a colour."""
    light_class = {120: MultiZoneLight, 50: MirrorLight}.get(len(frame), MatrixLight)
    async with light_class(serial=SERIAL, ip="127.0.0.1", port=port) as light:
        animator = await light.animator.prepare()
        if light_class is MirrorLight:
            canvas = np.zeros((animator.pixel_count, 3), np.uint8)
            canvas[mirror_positions(MIRROR_LAYOUT)] = frame
            frame = canvas
        animator.send_frame(protocol_colors(frame))
        animator.close()
        assert light.capabilities is not None
        return light.capabilities.masked_zones


def without(places: frozenset[int], colors: list[LightHsbk]) -> list[LightHsbk]:
    return [color for place, color in enumerate(colors) if place not in places]


@pytest.mark.parametrize(
    "emulate", [strip, turned_tiles, candle, ceiling, luna_on_its_side, mirror]
)
async def test_a_light_shows_what_the_animator_would_have_it_show(
    emulate: Callable[[], EmulatedLifxDevice],
) -> None:
    light = emulate()
    async with on_the_network(light) as port, streaming_to(port) as device:
        assert device.online
        rng = np.random.default_rng(1)
        frame = rng.integers(0, 256, (device.pixel_count, 3), np.uint8)
        before = shown(light)
        device.flush(frame.astype(float))
        await next_look(light, before)
        from_ledfx = shown(light)
        device.flush(np.zeros((device.pixel_count, 3)))
        await next_look(light, from_ledfx)
        dark = shown(light)
        no_led = await show_with_the_animator(port, frame)
        await next_look(light, dark)
        assert without(no_led, from_ledfx) == without(no_led, shown(light))


async def test_a_light_that_lifx_async_would_not_stream_to_gets_no_frames(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It refuses one on a Thread mesh, which isn't built for a stream."""
    refusal = LifxUnsupportedCommandError("a Thread device")
    monkeypatch.setattr(Animator, "prepare", AsyncMock(side_effect=refusal))
    light = strip()
    before = shown(light)
    async with on_the_network(light) as port, streaming_to(port) as device:
        assert device.pixel_count == 120
        assert not device.online
        device.flush(np.full((120, 3), 255.0))
        await asyncio.sleep(0.1)
    assert shown(light) == before


async def test_a_matrix_that_has_lost_its_tiles_has_no_order_yet() -> None:
    """It had some when its size was read, just before."""
    light = turned_tiles()
    light.state.tile_devices.clear()
    async with (
        on_the_network(light) as port,
        MatrixLight(serial=SERIAL, ip="127.0.0.1", port=port) as device,
    ):
        with pytest.raises(NoTilesYet):
            await read_led_order(device)


@pytest.mark.parametrize("side", ["width", "height"])
async def test_tiles_of_different_sizes_are_refused(side: str) -> None:
    """Every frame would name one size for all of them."""
    light = turned_tiles()
    light.state.tile_devices[0][side] = 5
    async with on_the_network(light) as port, streaming_to(port) as device:
        assert (
            reason_offline(device)
            == "LedFx can't drive LIFX tiles of different sizes together."
        )


async def test_lost_tiles_are_no_bug(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    lost = AsyncMock(side_effect=NoTilesYet("the matrix reported no tiles"))
    monkeypatch.setattr(lifx, "read_led_order", lost)
    async with on_the_network(turned_tiles()) as port, streaming_to(port) as device:
        assert reason_offline(device) == "The LIFX device has not found its tiles yet."
    assert "could not read its layout: the matrix reported no tiles" in caplog.text
    assert "Traceback" not in caplog.text


async def test_each_stream_has_a_name_of_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The light's answers go by it, so another program's must not count."""
    make_sender = Mock(wraps=LifxSender)
    monkeypatch.setattr(lifx, "LifxSender", make_sender)
    async with on_the_network(strip()) as port:
        for _ in range(2):
            async with streaming_to(port) as device:
                assert device.online
    first, second = (call.kwargs["source"] for call in make_sender.call_args_list)
    assert first != second
    assert min(first, second) > 1  # 0 and 1 are reserved


async def test_a_light_that_is_gone_shows_offline_until_it_is_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(native_packet, "QUIET_BEFORE_REACHABLE_S", 0.1)
    light = strip()

    async def flush_until(device: LifxDevice, online: bool) -> None:
        async with asyncio.timeout(5):
            while device.online is not online:
                device.flush(np.full((device.pixel_count, 3), 9.0))
                await asyncio.sleep(0.02)

    async with on_the_network(light) as port:
        connection = streaming_to(port)
        device = await connection.__aenter__()
        assert device.online
    try:
        await flush_until(device, online=False)
        async with on_the_network(light, port):
            await flush_until(device, online=True)
            await connection.__aexit__(None, None, None)
    finally:
        await device.async_shutdown()
