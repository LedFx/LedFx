"""Art-Net adapter ownership and transactional replacement."""

import threading
from ipaddress import IPv4Address
from unittest.mock import MagicMock, patch

import numpy as np

from ledfx.devices.artnet import ArtNetDevice
from ledfx.events import Event
from tests.native_sender_helpers import (
    CaptureArtNet,
    RecordingArtNet,
    capture_packets,
    make_device,
    sender_that_receives,
)
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import settle


async def test_busy_artnet_skips_without_layout_or_sender_mutation() -> None:
    device = await make_device(CaptureArtNet, 4)
    [original] = device.built
    entered, release = threading.Event(), threading.Event()

    def hold_device_lock() -> None:
        with device.device_lock:
            entered.set()
            assert release.wait(3)

    worker = threading.Thread(target=hold_device_lock)
    worker.start()
    assert entered.wait(3)
    try:
        device.flush(np.ones((4, 3)))
        assert device.built == [original] and not original.closed
        assert capture_packets(device) == []
    finally:
        release.set()
        worker.join(3)
    assert not worker.is_alive()
    device.flush(np.ones((4, 3)))
    assert len(capture_packets(device)) == 1
    await device.async_shutdown()


async def test_artnet_sends_while_only_the_config_lock_is_held() -> None:
    # A config change takes device_lock before it changes anything the
    # output is opened from, so the config lock alone is no reason to skip.
    device = await make_device(CaptureArtNet, 4)
    with device.lock:
        device.flush(np.ones((4, 3)))
    assert len(capture_packets(device)) == 1
    await device.async_shutdown()


def test_artnet_callback_can_take_ownership_after_config_publication() -> None:
    ledfx = MagicMock()
    device = ArtNetDevice(
        ledfx,
        ArtNetDevice.Config.model_validate(
            {"name": "test", "ip_address": "127.0.0.1", "pixel_count": 4}
        ),
    )
    done = threading.Event()

    def report_geometry(event: Event) -> None:
        # The device's callback into the virtuals is now this event.
        def owner() -> None:
            with device.lock, device.device_lock:
                done.set()

        worker = threading.Thread(target=owner)
        worker.start()
        assert done.wait(2)
        worker.join(2)

    ledfx.events.fire_event.side_effect = report_geometry
    device.update_config({"name": "new name"})
    assert done.is_set()


async def test_artnet_dns_transaction_success_and_failure() -> None:
    """Use real native constructors; only inject the failed candidate call."""
    from concurrent.futures import ThreadPoolExecutor

    device = RecordingArtNet(
        device_context(),
        ArtNetDevice.Config.model_validate(
            {"name": "dns", "ip_address": "127.0.0.1", "pixel_count": 4}
        ),
    )
    device.activate()
    await settle(device)
    old = sender_that_receives(device, device.built)
    assert old is not None
    try:
        with patch(
            "ledfx.devices.context.look_up", return_value=IPv4Address("127.0.0.2")
        ):
            await device.resolve_address()
            await settle(device)

        def take_lock() -> None:
            with device.device_lock:
                assert device.destination == IPv4Address("127.0.0.2")

        # The lookup and the reopen leave the lock free.
        with ThreadPoolExecutor(1) as pool:
            pool.submit(take_lock).result(timeout=2)
        assert old.closed and sender_that_receives(device, device.built) is not old
        current = sender_that_receives(device, device.built)
        assert current is not None
        # A sender for the next address cannot be built: the device goes
        # offline, and the sender for the old address closes, as it was
        # opened for an address the device no longer has.
        with (
            patch(
                "ledfx.devices.context.look_up",
                return_value=IPv4Address("127.0.0.3"),
            ),
            patch.object(
                device, "_make_sender", side_effect=OSError("candidate failed")
            ),
        ):
            await device.resolve_address()
            await settle(device)
        assert device.destination == IPv4Address("127.0.0.3") and not device.online
        assert sender_that_receives(device, device.built) is None and current.closed
    finally:
        device.deactivate()
        await settle(device)
