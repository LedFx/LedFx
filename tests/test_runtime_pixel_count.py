"""Regressions for changing a device's pixel count while LedFx runs."""

import asyncio
import threading
from collections.abc import Iterator
from ipaddress import IPv4Address
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import VirtualConfig
from ledfx.devices import Device
from ledfx.devices.e131 import E131Device, channel_layout
from ledfx.effect_transition import Transition
from ledfx.events import DeviceGeometryChangedEvent, Event
from ledfx.transitions import Transitions
from ledfx.virtuals import Virtual
from tests.native_sender_helpers import CapturedE131Senders, sender_that_receives
from tests.test_utilities.device_context import device_context, device_context_parts
from tests.test_utilities.device_output import settle


@pytest.fixture
def idle_loop() -> Iterator[asyncio.AbstractEventLoop]:
    """A loop that never runs: what a device schedules on it never happens."""
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


def _e131(pixel_count: int, loop: asyncio.AbstractEventLoop) -> E131Device:
    """An E1.31 device on loop, which never runs: activating it sizes its
    buffer, and opens no sender."""
    config = E131Device.Config.model_validate(
        {"name": "e131", "ip_address": "10.0.0.1", "pixel_count": pixel_count}
    )
    device = E131Device(device_context(loop=loop), config)
    device._virtuals_objs = []
    return device


def _e131_on_loop(pixel_count: int) -> E131Device:
    """An E1.31 device whose output opens on the test's running loop."""
    config = E131Device.Config.model_validate(
        {"name": "e131", "ip_address": "10.0.0.1", "pixel_count": pixel_count}
    )
    device = E131Device(device_context(), config)
    device._virtuals_objs = []
    return device


async def test_e131_pixel_count_change_resizes_channels() -> None:
    device = _e131_on_loop(100)
    senders = CapturedE131Senders()
    with patch("ledfx.devices.e131.SharedE131Sender", senders):
        device.activate()
        await settle(device)
        old = sender_that_receives(device, senders.built)
        assert old is not None
        device.update_config({"pixel_count": 200})
        await settle(device)
        assert getattr(device.config, "channel_count") == 600  # noqa: B009 - stored extra
        assert getattr(device.config, "universe_end") == 2  # noqa: B009 - stored extra
        assert len(senders.built) == 2 and old.closed
        sender = sender_that_receives(device, senders.built)
        assert sender is not None
        assert channel_layout(device.config).universes == (1, 2)
        device.flush(np.zeros((200, 3)))
        device.deactivate()
        await settle(device)


def test_pixel_count_change_resizes_device_buffer(
    idle_loop: asyncio.AbstractEventLoop,
) -> None:
    # LEDFX-V2-REL-1WD: _pixels kept its old length, so clearing a segment
    # sized for the new count raised a broadcast error.
    device = _e131(1, idle_loop)
    Device.activate(device)  # the buffer only; no sACN sender
    device.update_config({"pixel_count": 4})

    assert device._pixels is not None
    assert device._pixels.shape == (4, 3)
    device._segments = [["v", 0, 3]]
    device.clear_virtual_segments("v")


def test_transition_follows_effective_pixel_count() -> None:
    # LEDFX-V2-REL-4SD: the dissolve mask kept the old length after the
    # effective pixel count changed, so every transition frame raised.
    virtual = object.__new__(Virtual)
    virtual._id = VirtualId("v")
    virtual._ledfx = MagicMock()
    virtual._ledfx.config.global_brightness = 1
    virtual._config = VirtualConfig.model_validate({"name": "v"})
    virtual._segments = []
    virtual._paused = False
    virtual.lock = threading.Lock()
    virtual._dmx_wash = None
    virtual._color_override_lut = virtual._color_override_frame = None
    virtual._active_effect = MagicMock()
    virtual._active_effect.get_pixels.return_value = np.zeros((1, 3))
    leaving = MagicMock(is_active=True)
    leaving.get_pixels.return_value = np.zeros((1, 3))
    virtual._transition = Transition(leaving, 1, first_step_s=0.1)
    virtual.transitions = Transitions(2)

    virtual.assemble_frame()
    assert virtual.transitions.pixel_count == 1


def test_shrinking_an_active_device_clears_its_old_segment(
    idle_loop: asyncio.AbstractEventLoop,
) -> None:
    # Shrinking resizes the buffer before the old segment is cleared.
    device = _e131(4, idle_loop)
    Device.activate(device)  # the buffer only; no sACN sender
    device._segments = [["v", 0, 3]]
    device.update_config({"pixel_count": 2})
    device.turn_unused_pixels_black()
    device.clear_virtual_segments("v")
    device.turn_unused_pixels_black()

    assert device._pixels is not None
    assert device._pixels.shape == (2, 3)


async def test_e131_ip_address_change_rebuilds_the_sender() -> None:
    device = _e131_on_loop(100)
    senders = CapturedE131Senders()
    with patch("ledfx.devices.e131.SharedE131Sender", senders):
        device.activate()
        await settle(device)
        old = sender_that_receives(device, senders.built)
        assert old is not None
        device.update_config({"ip_address": "10.0.0.2"})
        # The cached address is dropped at once, and the sender reopens to
        # the new one.
        assert device.destination is None
        await settle(device)
        assert old.closed and sender_that_receives(device, senders.built) is not None
        assert device.destination == IPv4Address("10.0.0.2")
        device.deactivate()
        await settle(device)


async def test_e131_layout_ending_on_a_universe_boundary_sends_every_channel() -> None:
    device = _e131_on_loop(170)
    device.update_config({"channel_offset": 1})
    senders = CapturedE131Senders()
    with patch("ledfx.devices.e131.SharedE131Sender", senders):
        device.activate()
        await settle(device)
        device.flush(np.full((170, 3), 255))
        [sender] = senders.built
        packets = sender._engine.captures()
        assert packets[1][0][126] == 255
        assert getattr(device.config, "universe_end") == 2  # noqa: B009 - stored extra
        device.deactivate()
        await settle(device)


async def test_networked_device_virtual_callbacks_run_after_publication_unlocks() -> (
    None
):
    from ledfx.devices.ddp import DDPDevice

    parts = device_context_parts()
    d = DDPDevice(
        parts.context,
        DDPDevice.Config.model_validate(
            {"name": "DDP", "ip_address": "127.0.0.1", "pixel_count": 1}
        ),
    )
    d.__dict__["_id"] = "ddp"
    await d.resolve_address()
    Device.activate(d)

    def assert_published_and_unlocked(event: Event) -> None:
        assert isinstance(event, DeviceGeometryChangedEvent)
        assert d.lock.acquire(blocking=False), "base lock leaked into virtual callbacks"
        try:
            assert d.pixel_count == 2
            assert d.destination is None
            assert d._pixels is not None and d._pixels.shape == (2, 3)
        finally:
            d.lock.release()

    # The device's callback into the virtuals is now the geometry event.
    parts.events.check_on_fire = assert_published_and_unlocked
    d.update_config({"pixel_count": 2, "ip_address": "127.0.0.2"})
    assert len(parts.events.fired) == 1
    Device.deactivate(d)


async def test_networked_device_failed_publication_restores_destination_and_config() -> (
    None
):
    import pytest

    from ledfx.devices.ddp import DDPDevice

    d = DDPDevice(
        device_context(),
        DDPDevice.Config.model_validate(
            {"name": "DDP", "ip_address": "127.0.0.1", "pixel_count": 1}
        ),
    )
    await d.resolve_address()
    d._virtuals_objs = []
    original = d._config
    with pytest.raises(ValueError):
        d.update_config({"pixel_count": 0, "ip_address": "127.0.0.2"})
    assert d.destination == IPv4Address("127.0.0.1") and d._config is original
    with (
        patch.object(DDPDevice, "config_updated", side_effect=OSError("setup failed")),
        pytest.raises(OSError),
    ):
        d.update_config({"pixel_count": 2, "ip_address": "127.0.0.2"})
    assert d.destination == IPv4Address("127.0.0.1") and d._config is original
    d.update_config({"pixel_count": 2})
    assert d.destination == IPv4Address("127.0.0.1") and d.pixel_count == 2
