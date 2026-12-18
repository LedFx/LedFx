import asyncio
from ipaddress import IPv4Address
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from ledfx_senders import E131Sender, Frame
from ledfx_senders.e131 import ChannelLayout

from ledfx.devices.e131 import E131Device
from ledfx.devices.output_supervisor import OutputNotReady
from tests.native_sender_helpers import published_sender
from tests.test_utilities.device_output import device_core, settle


def device() -> E131Device:
    """An E1.31 device on the test's running loop. Call from an async test."""
    result = E131Device(
        device_core(),
        E131Device.config_model().model_validate(
            {"name": "test", "ip_address": "multicast", "pixel_count": 1}
        ),
    )
    result._virtuals_objs = []
    return result


def capture(
    layout: ChannelLayout, *, destination: str, source_name: str, priority: int = 100
) -> E131Sender:
    return E131Sender._test_sender(
        layout,
        mode="capture",
        destination=destination,
        source_name=source_name,
        priority=priority,
    )


async def test_multicast_activation_and_transactional_replacement():
    d = device()
    with patch("ledfx.devices.e131.E131Sender", side_effect=capture):
        d.activate()
        await settle(d)
        old = published_sender(d)
        assert old is not None
        assert d._pixels is not None
        assert d.is_active() and d._pixels.shape == (1, 3)
        d.flush(np.ones((1, 3)))
        d.update_config({"pixel_count": 171})
        await settle(d)
        assert old.closed and published_sender(d) is not old
        d.flush(np.ones((171, 3)))
        current = published_sender(d)
        assert current is not None
        assert getattr(d.config, "channel_count") == 513  # noqa: B009 - stored extra
        d.deactivate()
        await settle(d)
        assert current.closed and published_sender(d) is None


async def test_a_sender_that_cannot_be_built_takes_the_device_offline():
    # Building a sender is part of opening the output: a failure is retried
    # with backoff, and no longer rejects the config. The out-of-date
    # sender closes, as it was built for the config the device no longer has.
    d = device()
    with patch("ledfx.devices.e131.E131Sender", side_effect=capture):
        d.activate()
        await settle(d)
    current = published_sender(d)
    assert current is not None
    with patch("ledfx.devices.e131.E131Sender", side_effect=OSError("bind failed")):
        d.update_config({"pixel_count": 2})
        await settle(d)
    assert d.pixel_count == 2
    assert published_sender(d) is None and current.closed
    assert not d.online and d.is_activation_requested()
    d.deactivate()
    await settle(d)


@pytest.mark.parametrize(
    "change",
    [
        {"universe": 7},
        {"universe_size": 512},
        {"channel_offset": 513},
        {"packet_priority": 150},
        # An IP literal is used as it is: no lookup.
        {"ip_address": "127.0.0.1"},
    ],
)
async def test_output_changes_replace_sender_and_cid(
    change: dict[str, object],
) -> None:
    d = device()
    with patch("ledfx.devices.e131.E131Sender", side_effect=capture):
        d.activate()
        await settle(d)
        old = published_sender(d)
        assert old is not None
        d.flush(np.ones((1, 3)))
        old_cid = old._engine.captures()[0][0][22:38]
        d.update_config(change)
        await settle(d)
        new = published_sender(d)
        assert new is not None
        assert old.closed and new is not old
        d.flush(np.ones((1, 3)))
        assert new._engine.captures()[0][0][22:38] != old_cid
        d.deactivate()
        await settle(d)


async def test_unresolved_reconfiguration_and_deactivation_cannot_resurrect():
    d = device()
    d.update_config({"ip_address": "first.invalid"})
    started = asyncio.Event()
    release = asyncio.Event()

    async def resolve(*args: object) -> IPv4Address:
        started.set()
        await release.wait()
        return IPv4Address("127.0.0.1")

    with (
        patch("ledfx.devices.look_up", side_effect=resolve),
        patch("ledfx.devices.e131.E131Sender", side_effect=capture) as factory,
    ):
        d.activate()
        await started.wait()
        d.update_config({"pixel_count": 171, "ip_address": "second.invalid"})
        d.deactivate()
        release.set()
        await settle(d)
        assert published_sender(d) is None and not d.is_active()
        assert d._destination is None
        factory.assert_not_called()


async def test_unresolved_layout_change_activates_latest_layout():
    from unittest.mock import AsyncMock

    d = device()
    d.update_config({"ip_address": "test.invalid"})
    with (
        patch(
            "ledfx.devices.look_up",
            new=AsyncMock(return_value=IPv4Address("127.0.0.1")),
        ),
        patch("ledfx.devices.e131.E131Sender", side_effect=capture),
    ):
        d.activate()
        d.update_config({"pixel_count": 171})
        await settle(d)
        assert d.is_active()
        sender = published_sender(d)
        assert sender is not None
        assert sender.layout.channel_count == 513
        assert d._pixels is not None
        assert d._pixels.shape == (171, 3)
        d.deactivate()
        await settle(d)


async def test_a_replaced_sender_stops_being_serviced_and_its_replacement_starts():
    d = device()
    with patch("ledfx.devices.e131.E131Sender", side_effect=capture):
        d.activate()
        await settle(d)
        first_sender = published_sender(d)
        assert first_sender is not None
        d.update_config({"pixel_count": 2})
        await settle(d)
        current = published_sender(d)
        assert current is not None and current is not first_sender
        assert first_sender.closed
        with (
            patch.object(first_sender, "service") as old_service,
            patch.object(current, "service") as new_service,
        ):
            await asyncio.sleep(0.6)
        old_service.assert_not_called()
        new_service.assert_called()
        d.deactivate()
        await settle(d)


async def test_maintenance_awaits_executor_and_stale_work_keeps_old_identity():
    import threading
    from concurrent.futures import ThreadPoolExecutor

    d = device()
    with (
        ThreadPoolExecutor(max_workers=2) as executor,
        patch("ledfx.devices.e131.E131Sender", side_effect=capture),
    ):
        d._ledfx.thread_executor = executor
        d.activate()
        await settle(d)
        old = published_sender(d)
        assert old is not None
        started, release = threading.Event(), threading.Event()
        calls = []

        def service(now: float | None = None) -> None:
            calls.append(old)
            started.set()
            assert release.wait(3)
            old_service()

        old_service = old.service
        old.service = service
        await asyncio.wait_for(asyncio.to_thread(started.wait), 2)
        await asyncio.sleep(0.3)
        assert calls == [old]
        d.update_config({"pixel_count": 2})
        # The old sender gets no frames once the config changed, and closes
        # only once its service call has returned. The new one opens after.
        assert published_sender(d) is None
        await asyncio.sleep(0.3)
        assert not old.closed and published_sender(d) is None
        release.set()
        await settle(d)
        new = published_sender(d)
        assert old.closed and new is not None and not new.closed
        assert calls == [old]
        d.deactivate()
        await settle(d)


async def test_flush_config_deactivate_contention_preserves_ownership():
    import threading
    from concurrent.futures import ThreadPoolExecutor

    d = device()
    with patch("ledfx.devices.e131.E131Sender", side_effect=capture):
        d.activate()
        await settle(d)
        old = published_sender(d)
        assert old is not None
        started, release = threading.Event(), threading.Event()
        send = old.send

        def blocked_send(frame: Frame) -> None:
            started.set()
            assert release.wait(3)
            send(frame)

        old.send = blocked_send
        with ThreadPoolExecutor(max_workers=3) as executor:
            flushing = executor.submit(d.flush, np.ones((1, 3)))
            assert started.wait(2)
            updating = executor.submit(d.update_config, {"pixel_count": 2})
            stopping = executor.submit(d.deactivate)
            # Closing runs on this loop: not under the frame in flight.
            assert not old.closed
            release.set()
            for future in (flushing, updating, stopping):
                future.result(timeout=3)
        await settle(d)
        assert old.closed and published_sender(d) is None and not d.is_active()


@pytest.mark.parametrize("dtype", [np.uint8, np.float32, np.float64])
async def test_numpy_frames_and_stale_frame_drop(dtype: type[np.generic]) -> None:
    d = device()
    with patch("ledfx.devices.e131.E131Sender", side_effect=capture):
        d.activate()
        await settle(d)
        sender = published_sender(d)
        assert sender is not None
        d.flush(np.array([[10, 20, 30]], dtype=dtype))
        assert sender._engine.captures()[0][0][126:129] == bytes([10, 20, 30])
        count = len(sender._engine.captures())
        d.flush(np.zeros((2, 3), dtype=dtype))
        assert len(sender._engine.captures()) == count
        d.deactivate()
        await settle(d)


async def test_real_adapter_loopback_captures_all_control_destinations():
    import socket

    d = device()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(2)
        destination = f"127.0.0.1:{receiver.getsockname()[1]}"

        def socket_sender(
            layout: ChannelLayout,
            *,
            destination: str,
            source_name: str,
            priority: int = 100,
        ) -> E131Sender:
            return E131Sender._test_sender(
                layout,
                destination=destination,
                source_name=source_name,
                priority=priority,
                mode="socket",
                override_destination=override,
            )

        override = destination
        with patch("ledfx.devices.e131.E131Sender", side_effect=socket_sender):
            d.activate()
            await settle(d)
            d.flush(np.array([[9, 8, 7]], dtype=float))
            data = receiver.recv(2048)
            sync = receiver.recv(2048)
            assert data[126:129] == bytes([9, 8, 7])
            assert len(sync) == 49
            sender = published_sender(d)
            assert sender is not None
            sender.service()
            assert len(receiver.recv(2048)) == 122
            d.deactivate()
            await settle(d)
            assert not d.is_active()


async def test_shutdown_releases_the_sender_before_the_loop_stops():
    d = device()
    with patch("ledfx.devices.e131.E131Sender", side_effect=capture):
        d.activate()
        await settle(d)
        sender = published_sender(d)
        assert sender is not None
        d.deactivate()
        await d.async_shutdown()
        assert sender.closed and published_sender(d) is None and not d.is_active()


async def test_resolution_failure_marks_current_device_offline():
    from unittest.mock import AsyncMock

    d = device()
    d.update_config({"ip_address": "invalid.example"})
    with patch(
        "ledfx.devices.look_up",
        new=AsyncMock(side_effect=OutputNotReady("DNS failed")),
    ):
        await d.resolve_address()
    assert not d.online and d._destination is None


async def test_attached_virtual_render_and_config_callbacks_do_not_invert_locks():
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from types import TracebackType

    from ledfx.configuration.models import VirtualConfig
    from ledfx.events import Event
    from ledfx.virtuals import Virtual

    d = device()
    d.__dict__["_id"] = "device"
    virtual = Virtual(d._ledfx, VirtualConfig.model_validate({"name": "attached"}))
    virtual.__dict__["_id"] = "attached"
    virtual.is_device = d.id
    virtual._segments = [[d.id, 0, 0, False]]
    d._ledfx.devices.get.return_value = d
    d._ledfx.config_store.virtual_entry.return_value = None
    d._ledfx.virtuals = MagicMock()
    d._ledfx.virtuals.__iter__.return_value = (virtual.id,)
    d._ledfx.virtuals.get.return_value = virtual
    rendering, callback = threading.Event(), threading.Event()

    class BoundedLock:
        def __init__(self) -> None:
            self.lock = threading.Lock()

        def __enter__(self) -> None:
            assert self.lock.acquire(timeout=2), "configuration/render lock cycle"

        def __exit__(
            self,
            exc_type: type[BaseException] | None,
            exc: BaseException | None,
            traceback: TracebackType | None,
        ) -> None:
            self.lock.release()

    lock = BoundedLock()

    def report_geometry(event: Event) -> None:
        # The device's callback into the virtuals is now this event.
        callback.set()

    d._ledfx.events.fire_event.side_effect = report_geometry

    def render() -> None:
        with lock:
            rendering.set()
            assert callback.wait(2)
            d.flush(np.zeros((1, 3)))

    with (
        patch.object(virtual, "lock", lock),
        patch("ledfx.devices.e131.E131Sender", side_effect=capture),
        ThreadPoolExecutor(max_workers=2) as executor,
    ):
        d.activate()
        await settle(d)
        rendered = executor.submit(render)
        assert rendering.wait(2)
        configured = executor.submit(d.update_config, {"pixel_count": 2})
        configured.result(timeout=4)
        rendered.result(timeout=4)
        assert callback.is_set() and d.pixel_count == 2
        d.deactivate()
        await settle(d)


async def test_live_dns_replacement_retargets_wire_and_releases_callback_lock() -> None:
    from concurrent.futures import ThreadPoolExecutor

    d = device()
    d.update_config({"ip_address": "fixture.local"})
    with (
        patch("ledfx.devices.e131.E131Sender", side_effect=capture),
        patch("ledfx.devices.look_up", return_value=IPv4Address("127.0.0.1")),
    ):
        d.activate()
        await settle(d)
    with patch("ledfx.devices.e131.E131Sender", side_effect=capture):
        old = published_sender(d)
        assert old is not None and d._pixels is not None
        d._pixels[:] = [17, 34, 51]
        pixels = d._pixels

        def acquire_and_check() -> None:
            assert d.device_lock.acquire(timeout=1), "the lookup kept the lock"
            try:
                assert d._destination == IPv4Address("127.0.0.2")
                assert published_sender(d) is not old and old.closed
            finally:
                d.device_lock.release()

        try:
            with patch("ledfx.devices.look_up", return_value=IPv4Address("127.0.0.2")):
                await d.resolve_address()
                await settle(d)
            with ThreadPoolExecutor(max_workers=1) as executor:
                executor.submit(acquire_and_check).result(timeout=2)
            current = published_sender(d)
            assert current is not None
            assert d._pixels is pixels
            np.testing.assert_array_equal(pixels, [[17, 34, 51]])
            d.flush(pixels)
            packet, destination = current._engine.captures()[0]
            assert destination == "127.0.0.2:5568"
            assert packet[126:129] == bytes([17, 34, 51])
        finally:
            d.deactivate()
            await settle(d)


async def test_a_failed_reopen_for_a_new_address_takes_the_device_offline() -> None:
    # The sender for the old address closes: the address it sends to is no
    # longer the device's. The device stays wanted and retries.
    d = device()
    d.update_config({"ip_address": "fixture.local"})
    with (
        patch("ledfx.devices.e131.E131Sender", side_effect=capture),
        patch("ledfx.devices.look_up", return_value=IPv4Address("127.0.0.1")),
    ):
        d.activate()
        await settle(d)
    old = published_sender(d)
    assert old is not None
    try:
        with (
            patch("ledfx.devices.look_up", return_value=IPv4Address("127.0.0.2")),
            patch(
                "ledfx.devices.e131.E131Sender", side_effect=OSError("candidate failed")
            ),
        ):
            await d.resolve_address()
            await settle(d)
        assert d.destination == IPv4Address("127.0.0.2") and not d.online
        assert published_sender(d) is None and old.closed and d.is_active()
        d.flush(np.array([[17, 34, 51]], dtype=float))
        assert old._engine.captures() == []
    finally:
        d.deactivate()
        await settle(d)


async def test_unchanged_dns_preserves_live_sender_and_frame_buffer() -> None:
    d = device()
    d.update_config({"ip_address": "fixture.local"})
    with (
        patch("ledfx.devices.e131.E131Sender", side_effect=capture),
        patch("ledfx.devices.look_up", return_value=IPv4Address("127.0.0.1")),
    ):
        d.activate()
        await settle(d)
    old, pixels = published_sender(d), d._pixels
    assert old is not None
    try:
        with (
            patch("ledfx.devices.look_up", return_value=IPv4Address("127.0.0.1")),
            patch("ledfx.devices.e131.E131Sender") as constructor,
        ):
            await d.resolve_address()
            await settle(d)
        constructor.assert_not_called()
        assert published_sender(d) is old and not old.closed
        assert d._pixels is pixels
    finally:
        d.deactivate()
        await settle(d)


async def test_inactive_dns_only_caches_endpoint_until_activation() -> None:
    d = device()
    d.update_config({"ip_address": "fixture.local"})
    with (
        patch("ledfx.devices.look_up", return_value=IPv4Address("127.0.0.2")),
        patch("ledfx.devices.e131.E131Sender") as constructor,
    ):
        await d.resolve_address()
    constructor.assert_not_called()
    assert d.destination == IPv4Address("127.0.0.2") and d.online
    assert not d.is_active() and published_sender(d) is None
    assert not d.is_activation_requested()


async def test_public_dns_stale_completion_cannot_resurrect_deactivated_sender() -> (
    None
):
    d = device()
    d.update_config({"ip_address": "fixture.local"})
    with (
        patch("ledfx.devices.e131.E131Sender", side_effect=capture),
        patch("ledfx.devices.look_up", return_value=IPv4Address("127.0.0.1")),
    ):
        d.activate()
        await settle(d)
    old = published_sender(d)
    assert old is not None

    async def resolve(*args: object) -> IPv4Address:
        d.deactivate()
        return IPv4Address("127.0.0.2")

    with (
        patch("ledfx.devices.look_up", side_effect=resolve),
        patch("ledfx.devices.e131.E131Sender") as constructor,
    ):
        await d.resolve_address()
        await settle(d)
    constructor.assert_not_called()
    # The lookup still records what the address resolved to: it opens
    # nothing, as output is no longer wanted.
    assert d.destination == IPv4Address("127.0.0.2") and published_sender(d) is None
    assert old.closed and not d.is_active()
