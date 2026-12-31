import asyncio
import threading
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
from ledfx_senders import E131Sender, SharedE131Sender
from ledfx_senders.e131 import ChannelLayout, E131Destinations
from pydantic import ValidationError

from ledfx.configuration.lenient import lenient_validate
from ledfx.devices.context import DeviceContext
from ledfx.devices.e131 import E131Device, channel_layout
from ledfx.devices.output_supervisor import OutputNotReady
from tests.native_sender_helpers import CapturedE131Senders, sender_that_receives
from tests.test_utilities.device_context import device_context, device_context_parts
from tests.test_utilities.device_output import reason_offline, settle
from tests.test_utilities.fake_ledfx import core_device_frames
from tests.test_utilities.waiting import until


def device(context: DeviceContext | None = None) -> E131Device:
    """An E1.31 device on context, or on a new one on the test's running
    loop. Call from an async test."""
    result = E131Device(
        context if context is not None else device_context(),
        E131Device.Config.model_validate(
            {"name": "test", "transmission": "multicast", "pixel_count": 1}
        ),
    )
    result._virtuals_objs = []
    return result


def unicast_capture_sender() -> E131Sender:
    """A sender to 127.0.0.1 that records its packets."""
    return E131Sender._test_sender(
        ChannelLayout(3, 1, 510, 0),
        E131Destinations.unicast(IPv4Address("127.0.0.1")),
        source_name="strip",
        mode="capture",
    )


class LoopbackE131Senders:
    """Stands in for SharedE131Sender: its senders send every packet to port
    on 127.0.0.1 instead of to the groups."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.built: list[SharedE131Sender] = []

    def __call__(
        self, destinations: E131Destinations, *, source_name: str
    ) -> SharedE131Sender:
        sender = SharedE131Sender._test_sender(
            destinations,
            source_name=source_name,
            mode="socket",
            override_destination=(IPv4Address("127.0.0.1"), self.port),
        )
        self.built.append(sender)
        return sender


async def test_multicast_activation_and_transactional_replacement():
    senders = CapturedE131Senders()
    d = device()
    with patch("ledfx.devices.e131.SharedE131Sender", senders):
        d.activate()
        await settle(d)
        old = sender_that_receives(d, senders.built)
        assert old is not None
        assert d._pixels is not None
        assert d.is_active() and d._pixels.shape == (1, 3)
        d.flush(np.ones((1, 3)))
        d.update_config({"pixel_count": 171})
        await settle(d)
        assert old.closed and sender_that_receives(d, senders.built) is not old
        d.flush(np.ones((171, 3)))
        current = sender_that_receives(d, senders.built)
        assert current is not None
        assert getattr(d.config, "channel_count") == 513  # noqa: B009 - stored extra
        d.deactivate()
        await settle(d)
        assert current.closed and sender_that_receives(d, senders.built) is None


async def test_a_sender_that_cannot_be_built_takes_the_device_offline():
    # Building a sender is part of opening the output: a failure is retried
    # with backoff, and no longer rejects the config. The out-of-date
    # sender closes, as it was built for the config the device no longer has.
    senders = CapturedE131Senders()
    d = device()
    with patch("ledfx.devices.e131.SharedE131Sender", senders):
        d.activate()
        await settle(d)
    current = sender_that_receives(d, senders.built)
    assert current is not None
    with patch(
        "ledfx.devices.e131.SharedE131Sender", side_effect=OSError("bind failed")
    ):
        d.update_config({"pixel_count": 2})
        await settle(d)
    assert d.pixel_count == 2
    assert sender_that_receives(d, senders.built) is None and current.closed
    assert not d.online and d.is_active()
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
        {"transmission": "unicast", "ip_address": "127.0.0.1"},
    ],
)
async def test_output_changes_replace_sender_and_cid(
    change: dict[str, object],
) -> None:
    senders = CapturedE131Senders()
    d = device()
    with patch("ledfx.devices.e131.SharedE131Sender", senders):
        d.activate()
        await settle(d)
        old = sender_that_receives(d, senders.built)
        assert old is not None
        d.flush(np.ones((1, 3)))
        old_cid = old._engine.captures()[0][0][22:38]
        d.update_config(change)
        await settle(d)
        new = sender_that_receives(d, senders.built)
        assert new is not None
        assert old.closed and new is not old
        d.flush(np.ones((1, 3)))
        assert new._engine.captures()[0][0][22:38] != old_cid
        d.deactivate()
        await settle(d)


async def test_unresolved_reconfiguration_and_deactivation_cannot_resurrect():
    senders = CapturedE131Senders()
    d = device()
    d.update_config({"transmission": "unicast", "ip_address": "first.invalid"})
    started = asyncio.Event()
    release = asyncio.Event()

    async def resolve(*args: object) -> IPv4Address:
        started.set()
        await release.wait()
        return IPv4Address("127.0.0.1")

    with (
        patch("ledfx.devices.context.look_up", side_effect=resolve),
        patch("ledfx.devices.e131.SharedE131Sender", senders),
    ):
        d.activate()
        await started.wait()
        d.update_config({"pixel_count": 171, "ip_address": "second.invalid"})
        d.deactivate()
        release.set()
        await settle(d)
        assert sender_that_receives(d, senders.built) is None and not d.is_active()
        assert d.destination is None
        assert senders.built == []


async def test_unresolved_layout_change_activates_latest_layout():
    from unittest.mock import AsyncMock

    senders = CapturedE131Senders()
    d = device()
    d.update_config({"transmission": "unicast", "ip_address": "test.invalid"})
    with (
        patch(
            "ledfx.devices.context.look_up",
            new=AsyncMock(return_value=IPv4Address("127.0.0.1")),
        ),
        patch("ledfx.devices.e131.SharedE131Sender", senders),
    ):
        d.activate()
        d.update_config({"pixel_count": 171})
        await settle(d)
        assert d.is_active()
        sender = sender_that_receives(d, senders.built)
        assert sender is not None
        assert channel_layout(d.config).channel_count == 513
        assert d._pixels is not None
        assert d._pixels.shape == (171, 3)
        d.deactivate()
        await settle(d)


async def test_a_replaced_sender_stops_being_serviced_and_its_replacement_starts():
    senders = CapturedE131Senders()
    d = device()
    with patch("ledfx.devices.e131.SharedE131Sender", senders):
        d.activate()
        await settle(d)
        first_sender = sender_that_receives(d, senders.built)
        assert first_sender is not None
        d.update_config({"pixel_count": 2})
        await settle(d)
        current = sender_that_receives(d, senders.built)
        assert current is not None and current is not first_sender
        assert first_sender.closed
        with (
            patch.object(first_sender, "service") as old_service,
            patch.object(current, "service") as new_service,
        ):
            # Twice: a whole period, in which the old one would be serviced too.
            await until(lambda: new_service.call_count >= 2)
        old_service.assert_not_called()
        d.deactivate()
        await settle(d)


async def test_maintenance_awaits_executor_and_stale_work_keeps_old_identity(
    monkeypatch: pytest.MonkeyPatch,
):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    senders = CapturedE131Senders()
    with (
        ThreadPoolExecutor(max_workers=2) as executor,
        patch("ledfx.devices.e131.SharedE131Sender", senders),
    ):
        d = device(device_context(executor=executor))
        d.activate()
        await settle(d)
        old = sender_that_receives(d, senders.built)
        assert old is not None
        started, release = threading.Event(), threading.Event()
        calls = []

        def service(now: float | None = None) -> None:
            calls.append(old)
            started.set()
            assert release.wait(3)
            old_service()

        old_service = old.service
        monkeypatch.setattr(old, "service", service)
        await asyncio.wait_for(asyncio.to_thread(started.wait), 2)
        await asyncio.sleep(0.3)
        assert calls == [old]
        d.update_config({"pixel_count": 2})
        # The old sender gets no frames once the config changed, and closes
        # only once its service call has returned. The new one opens after.
        assert sender_that_receives(d, senders.built) is None
        await asyncio.sleep(0.3)
        assert not old.closed and sender_that_receives(d, senders.built) is None
        release.set()
        await settle(d)
        new = sender_that_receives(d, senders.built)
        assert old.closed and new is not None and not new.closed
        assert calls == [old]
        d.deactivate()
        await settle(d)


async def test_flush_config_deactivate_contention_preserves_ownership(
    monkeypatch: pytest.MonkeyPatch,
):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    senders = CapturedE131Senders()
    d = device()
    with patch("ledfx.devices.e131.SharedE131Sender", senders):
        d.activate()
        await settle(d)
        old = sender_that_receives(d, senders.built)
        assert old is not None
        started, release = threading.Event(), threading.Event()
        send = old.send

        def blocked_send() -> None:
            started.set()
            assert release.wait(3)
            send()

        monkeypatch.setattr(old, "send", blocked_send)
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
        assert (
            old.closed
            and sender_that_receives(d, senders.built) is None
            and not d.is_active()
        )


@pytest.mark.parametrize("dtype", [np.uint8, np.float32, np.float64])
async def test_numpy_frames_and_stale_frame_drop(dtype: type[np.generic]) -> None:
    senders = CapturedE131Senders()
    d = device()
    with patch("ledfx.devices.e131.SharedE131Sender", senders):
        d.activate()
        await settle(d)
        sender = sender_that_receives(d, senders.built)
        assert sender is not None
        first = len(sender._engine.captures())
        d.flush(np.array([[10, 20, 30]], dtype=dtype))
        assert sender._engine.captures()[first][0][126:129] == bytes([10, 20, 30])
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
        senders = LoopbackE131Senders(receiver.getsockname()[1])
        with patch("ledfx.devices.e131.SharedE131Sender", senders):
            d.activate()
            await settle(d)
            d.flush(np.array([[9, 8, 7]], dtype=float))
            data = receiver.recv(2048)
            sync = receiver.recv(2048)
            assert data[126:129] == bytes([9, 8, 7])
            assert len(sync) == 49
            # The one sender built is the one that sent: service it now.
            [sender] = senders.built
            sender.service()
            assert len(receiver.recv(2048)) == 122
            d.deactivate()
            await settle(d)
            assert not d.is_active()


async def test_shutdown_releases_the_sender_before_the_loop_stops():
    senders = CapturedE131Senders()
    d = device()
    with patch("ledfx.devices.e131.SharedE131Sender", senders):
        d.activate()
        await settle(d)
        sender = sender_that_receives(d, senders.built)
        assert sender is not None
        d.deactivate()
        await d.async_shutdown()
        assert (
            sender.closed
            and sender_that_receives(d, senders.built) is None
            and not d.is_active()
        )


async def test_a_close_cancelled_by_the_core_still_closes_the_sender(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A maintenance call that hangs holds the close up past shutdown's
    wait, and the core then cancels every task left. The sender closes once
    the call returns, and not under it."""
    monkeypatch.setattr(E131Device, "OUTPUT_CLOSE_TIMEOUT_S", 0.05)
    senders = CapturedE131Senders()
    d = device()
    with patch("ledfx.devices.e131.SharedE131Sender", senders):
        d.activate()
        await settle(d)
    [sender] = senders.built
    servicing, let_it_return = threading.Event(), threading.Event()
    closed_when_it_returned: list[bool] = []

    def hung_service() -> None:
        servicing.set()
        assert let_it_return.wait(2), "the test did not release the call"
        closed_when_it_returned.append(sender.closed)

    with patch.object(sender, "service", hung_service):
        assert await asyncio.to_thread(servicing.wait, 2)
        await d.async_shutdown()
        # As LedFxCore.async_stop does.
        left_over = asyncio.all_tasks() - {asyncio.current_task()}
        for task in left_over:
            task.cancel()
        await asyncio.sleep(0.05)
        let_it_return.set()
        await asyncio.wait(left_over)
    assert closed_when_it_returned == [False]
    assert sender.closed


async def test_resolution_failure_marks_current_device_offline():
    from unittest.mock import AsyncMock

    d = device()
    d.update_config({"transmission": "unicast", "ip_address": "invalid.example"})
    with patch(
        "ledfx.devices.context.look_up",
        new=AsyncMock(side_effect=OutputNotReady("DNS failed")),
    ):
        await d.resolve_address()
    assert not d.online and d.destination is None


async def test_attached_virtual_render_and_config_callbacks_do_not_invert_locks():
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from types import TracebackType

    from ledfx.configuration.models import VirtualConfig
    from ledfx.events import Event
    from ledfx.virtuals import Virtual

    parts = device_context_parts()
    d = device(parts.context)
    d.__dict__["_id"] = "device"
    # The virtual's own core: it finds the device through it.
    virtual_core = MagicMock()
    virtual = Virtual(
        virtual_core,
        VirtualConfig.model_validate({"name": "attached"}),
        device_frames=core_device_frames(virtual_core),
    )
    virtual.__dict__["_id"] = "attached"
    virtual.is_device = d.id
    virtual._segments = [[d.id, 0, 0, False]]
    virtual_core.devices.get.return_value = d
    virtual_core.config_store.virtual_entry.return_value = None
    virtual_core.virtuals.__iter__.return_value = (virtual.id,)
    virtual_core.virtuals.get.return_value = virtual
    parts.virtuals.by_id[virtual.id] = virtual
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

    parts.events.check_on_fire = report_geometry

    def render() -> None:
        with lock:
            rendering.set()
            assert callback.wait(2)
            d.flush(np.zeros((1, 3)))

    with (
        patch.object(virtual, "lock", lock),
        patch("ledfx.devices.e131.SharedE131Sender", CapturedE131Senders()),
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

    senders = CapturedE131Senders()
    d = device()
    d.update_config({"transmission": "unicast", "ip_address": "fixture.local"})
    with (
        patch("ledfx.devices.e131.SharedE131Sender", senders),
        patch("ledfx.devices.context.look_up", return_value=IPv4Address("127.0.0.1")),
    ):
        d.activate()
        await settle(d)
    with patch("ledfx.devices.e131.SharedE131Sender", senders):
        old = sender_that_receives(d, senders.built)
        assert old is not None and d._pixels is not None
        d._pixels[:] = [17, 34, 51]
        pixels = d._pixels

        def acquire_and_check() -> None:
            assert d.device_lock.acquire(timeout=1), "the lookup kept the lock"
            try:
                assert d.destination == IPv4Address("127.0.0.2")
                assert sender_that_receives(d, senders.built) is not old and old.closed
            finally:
                d.device_lock.release()

        try:
            with patch(
                "ledfx.devices.context.look_up", return_value=IPv4Address("127.0.0.2")
            ):
                await d.resolve_address()
                await settle(d)
            with ThreadPoolExecutor(max_workers=1) as executor:
                executor.submit(acquire_and_check).result(timeout=2)
            current = sender_that_receives(d, senders.built)
            assert current is not None
            assert d._pixels is pixels
            np.testing.assert_array_equal(pixels, [[17, 34, 51]])
            first = len(current._engine.captures())
            d.flush(pixels)
            packet, destination = current._engine.captures()[first]
            assert destination == "127.0.0.2:5568"
            assert packet[126:129] == bytes([17, 34, 51])
        finally:
            d.deactivate()
            await settle(d)


async def test_a_failed_reopen_for_a_new_address_takes_the_device_offline() -> None:
    # The sender for the old address closes: the address it sends to is no
    # longer the device's. The device stays wanted and retries.
    senders = CapturedE131Senders()
    d = device()
    d.update_config({"transmission": "unicast", "ip_address": "fixture.local"})
    with (
        patch("ledfx.devices.e131.SharedE131Sender", senders),
        patch("ledfx.devices.context.look_up", return_value=IPv4Address("127.0.0.1")),
    ):
        d.activate()
        await settle(d)
    old = sender_that_receives(d, senders.built)
    assert old is not None
    try:
        with (
            patch(
                "ledfx.devices.context.look_up", return_value=IPv4Address("127.0.0.2")
            ),
            patch(
                "ledfx.devices.e131.SharedE131Sender",
                side_effect=OSError("candidate failed"),
            ),
        ):
            await d.resolve_address()
            await settle(d)
        assert d.destination == IPv4Address("127.0.0.2") and not d.online
        assert sender_that_receives(d, senders.built) is None
        assert old.closed and d.is_active()
        sent_before = len(old._engine.captures())
        d.flush(np.array([[17, 34, 51]], dtype=float))
        assert len(old._engine.captures()) == sent_before
    finally:
        d.deactivate()
        await settle(d)


async def test_unchanged_dns_preserves_live_sender_and_frame_buffer() -> None:
    senders = CapturedE131Senders()
    d = device()
    d.update_config({"transmission": "unicast", "ip_address": "fixture.local"})
    with (
        patch("ledfx.devices.e131.SharedE131Sender", senders),
        patch("ledfx.devices.context.look_up", return_value=IPv4Address("127.0.0.1")),
    ):
        d.activate()
        await settle(d)
    old, pixels = sender_that_receives(d, senders.built), d._pixels
    assert old is not None
    try:
        with (
            patch(
                "ledfx.devices.context.look_up", return_value=IPv4Address("127.0.0.1")
            ),
            patch("ledfx.devices.e131.SharedE131Sender", senders),
        ):
            await d.resolve_address()
            await settle(d)
        assert senders.built == [old]
        assert sender_that_receives(d, senders.built) is old and not old.closed
        assert d._pixels is pixels
    finally:
        d.deactivate()
        await settle(d)


async def test_inactive_dns_only_caches_endpoint_until_activation() -> None:
    senders = CapturedE131Senders()
    d = device()
    d.update_config({"transmission": "unicast", "ip_address": "fixture.local"})
    with (
        patch("ledfx.devices.context.look_up", return_value=IPv4Address("127.0.0.2")),
        patch("ledfx.devices.e131.SharedE131Sender", senders),
    ):
        await d.resolve_address()
    assert senders.built == []
    assert d.destination == IPv4Address("127.0.0.2") and d.online
    assert not d.is_active() and sender_that_receives(d, senders.built) is None
    assert not d.is_active()


async def test_public_dns_stale_completion_cannot_resurrect_deactivated_sender() -> (
    None
):
    senders = CapturedE131Senders()
    d = device()
    d.update_config({"transmission": "unicast", "ip_address": "fixture.local"})
    with (
        patch("ledfx.devices.e131.SharedE131Sender", senders),
        patch("ledfx.devices.context.look_up", return_value=IPv4Address("127.0.0.1")),
    ):
        d.activate()
        await settle(d)
    old = sender_that_receives(d, senders.built)
    assert old is not None

    async def resolve(*args: object) -> IPv4Address:
        d.deactivate()
        return IPv4Address("127.0.0.2")

    with (
        patch("ledfx.devices.context.look_up", side_effect=resolve),
        patch("ledfx.devices.e131.SharedE131Sender", senders),
    ):
        await d.resolve_address()
        await settle(d)
    assert senders.built == [old]
    # The lookup still records what the address resolved to: it opens
    # nothing, as output is no longer wanted.
    assert (
        d.destination == IPv4Address("127.0.0.2")
        and sender_that_receives(d, senders.built) is None
    )
    assert old.closed and not d.is_active()


def e131_config(settings: dict[str, object]) -> E131Device.Config:
    return E131Device.Config.model_validate({"name": "strip", **settings})


@pytest.mark.parametrize("address", [{}, {"ip_address": None}, {"ip_address": ""}])
def test_unicast_needs_an_address(address: dict[str, object]) -> None:
    with pytest.raises(ValidationError, match="unicast needs an ip_address") as refused:
        e131_config({"transmission": "unicast", **address})
    assert [error["loc"] for error in refused.value.errors()] == [("ip_address",)]
    assert e131_config({"transmission": "multicast", **address}).ip_address is None


@pytest.mark.parametrize("address", ["239.255.0.1", "multicast", "MULTICAST"])
def test_a_multicast_address_points_at_multicast_transmission(address: str) -> None:
    with pytest.raises(ValidationError, match='transmission "multicast"') as refused:
        e131_config({"transmission": "unicast", "ip_address": address})
    assert [error["loc"] for error in refused.value.errors()] == [("ip_address",)]
    # Multicast doesn't use the address, so a device stored with it still loads.
    multicast = e131_config({"transmission": "multicast", "ip_address": address})
    assert multicast.ip_address == address.lower()


def test_a_stored_multicast_address_is_the_reason_it_does_not_load() -> None:
    quarantined: list[tuple[object, list[str]]] = []
    stored: dict[str, object] = {"name": "strip", "ip_address": "239.255.0.1"}
    config = lenient_validate(
        E131Device.Config,
        stored,
        "",
        lambda _path, value, reasons: quarantined.append((value, reasons)),
    )
    assert config is None
    [(value, reasons)] = quarantined
    assert value == stored
    assert "239.255.0.1 is not a unicast address" in reasons[0]
    assert reasons[1:] == ["unicast needs an ip_address"]


@pytest.mark.parametrize("address", ["239.1.2.3", "224.0.0.5"])
async def test_unicast_to_a_fixed_group_loads_but_does_not_open(
    address: str, caplog: pytest.LogCaptureFixture
) -> None:
    # LedFx sent to such a group before ledfx-senders 0.6: a device stored
    # with one still loads, and says why it does not stream.
    senders = CapturedE131Senders()
    d = device()
    d.update_config({"transmission": "unicast", "ip_address": address})
    with (
        patch("ledfx.devices.e131.SharedE131Sender", senders),
        caplog.at_level("WARNING", logger="ledfx.devices"),
    ):
        d.activate()
        await settle(d)
    assert senders.built == []
    assert reason_offline(d) == (
        "The address of this device is a multicast group, not one device. "
        'Under "Send to", choose "To the whole network (multicast)".'
    )
    assert f"{address} is not a unicast address" in caplog.text
    await d.async_shutdown()


@pytest.mark.parametrize("group", ["239.255.0.1", "239.1.2.3"])
async def test_a_host_name_for_a_multicast_group_is_not_sent_to(
    group: str, caplog: pytest.LogCaptureFixture
) -> None:
    # Unicast refuses an sACN group typed in; a group a host name resolves
    # to is refused when the output opens.
    senders = CapturedE131Senders()
    d = device()
    d.update_config({"transmission": "unicast", "ip_address": "fixture.local"})
    with (
        patch("ledfx.devices.e131.SharedE131Sender", senders),
        patch("ledfx.devices.context.look_up", return_value=IPv4Address(group)),
        caplog.at_level("WARNING", logger="ledfx.devices"),
    ):
        d.activate()
        await settle(d)
    assert senders.built == []
    assert not d.online
    assert 'transmission "multicast"' in caplog.text
    await d.async_shutdown()


def test_multicast_needs_no_address() -> None:
    config = e131_config({"transmission": "multicast"})
    assert config.ip_address is None
    stored = config.as_dict()
    assert stored["transmission"] == "multicast"
    assert e131_config(stored) == config


def test_the_schema_offers_both_transmissions_and_an_optional_address() -> None:
    schema = E131Device.Config.model_json_schema()
    properties = schema["properties"]
    assert properties["transmission"]["enum"] == ["unicast", "multicast"]
    assert properties["transmission"]["default"] == "unicast"
    assert {"type": "string"} in properties["ip_address"]["anyOf"]
    assert "ip_address" not in schema.get("required", [])


async def test_multicast_connects_without_a_lookup() -> None:
    senders = CapturedE131Senders()
    d = device()
    with (
        patch(
            "ledfx.devices.context.look_up",
            AsyncMock(side_effect=AssertionError("no lookup for multicast")),
        ),
        patch("ledfx.devices.e131.SharedE131Sender", senders),
    ):
        d.activate()
        await settle(d)
    assert d.online and sender_that_receives(d, senders.built) is not None
    assert senders.destinations == [E131Destinations.multicast()]
    assert d.destination is None
    d.deactivate()
    await settle(d)


async def test_a_broadcast_address_is_sent_to_as_a_broadcast() -> None:
    senders = CapturedE131Senders()
    d = device()
    d.update_config({"transmission": "unicast", "ip_address": "192.0.2.255"})
    with (
        patch("ledfx.devices.e131.SharedE131Sender", senders),
        patch("ledfx.devices.e131.check_if_ip_is_broadcast", return_value=True),
    ):
        d.activate()
        await settle(d)
    assert senders.destinations == [
        E131Destinations.broadcast(IPv4Address("192.0.2.255"))
    ]
    d.deactivate()
    await settle(d)


async def test_the_limited_broadcast_address_is_sent_to_as_a_broadcast() -> None:
    senders = CapturedE131Senders()
    d = device()
    d.update_config({"transmission": "unicast", "ip_address": "255.255.255.255"})
    with patch("ledfx.devices.e131.SharedE131Sender", senders):
        d.activate()
        await settle(d)
    assert senders.destinations == [
        E131Destinations.broadcast(IPv4Address("255.255.255.255"))
    ]
    d.deactivate()
    await settle(d)


async def test_switching_transmission_reopens_the_output() -> None:
    senders = CapturedE131Senders()
    d = device()
    d.update_config({"transmission": "unicast", "ip_address": "127.0.0.1"})
    with patch("ledfx.devices.e131.SharedE131Sender", senders):
        d.activate()
        await settle(d)
        unicast = sender_that_receives(d, senders.built)
        to_the_device = E131Destinations.unicast(IPv4Address("127.0.0.1"))
        assert senders.destinations == [to_the_device]
        assert d.destination == IPv4Address("127.0.0.1")
        d.update_config({"transmission": "multicast"})
        await settle(d)
    assert unicast is not None and unicast.closed
    assert senders.destinations == [to_the_device, E131Destinations.multicast()]
    assert sender_that_receives(d, senders.built) is not None and d.destination is None
    d.deactivate()
    await settle(d)


async def test_failing_maintenance_warns_once_until_it_works_again(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import logging

    from ledfx.devices.e131 import start_e131_output

    sender = unicast_capture_sender()
    working_service = sender.service

    def failing_service(now: float | None = None) -> None:
        raise OSError("network is unreachable")

    def levels() -> list[int]:
        return [
            record.levelno
            for record in caplog.records
            if record.name == "ledfx.devices.e131" and "maintenance" in record.message
        ]

    monkeypatch.setattr(sender, "service", failing_service)
    output = start_e131_output(sender, device_context(), "strip")
    try:
        with caplog.at_level(logging.DEBUG, logger="ledfx.devices.e131"):
            await until(lambda: len(levels()) >= 3)
            monkeypatch.setattr(sender, "service", working_service)
            await until(lambda: logging.INFO in levels())
    finally:
        await output.stop_service()
        output.close()
    first, *between, last = levels()
    assert (first, last) == (logging.WARNING, logging.INFO)
    assert set(between) == {logging.DEBUG}


async def test_editing_the_unused_address_keeps_a_multicast_output_open() -> None:
    # Multicast keeps ip_address for a switch back to unicast, unused.
    d = device()
    senders = CapturedE131Senders()
    with patch("ledfx.devices.e131.SharedE131Sender", senders):
        d.activate()
        await settle(d)
        d.update_config({"ip_address": "192.0.2.9"})
        await settle(d)
        assert len(senders.built) == 1
        d.deactivate()
        await settle(d)


async def cancel_until_done(tasks: set[asyncio.Task[object]]) -> None:
    """Cancel tasks until they end, for at most about 5 s. A service task
    that loses its cancel (the bug the next test catches) would otherwise
    loop on and hang the test's teardown."""
    for _attempt in range(50):
        if not tasks:
            return
        for task in tasks:
            task.cancel()
        _done, tasks = await asyncio.wait(tasks, timeout=0.1)


async def test_stopping_the_service_returns_when_the_call_in_flight_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """stop_service cancels the service task while a service call runs; that
    call then fails. The task must still end, and stop_service return."""
    from ledfx.devices.e131 import start_e131_output

    sender = unicast_capture_sender()
    in_flight = threading.Event()
    # Set once the stop has cancelled the service task: the call fails
    # only after the cancel, however late the test resumes.
    cancel_requested = threading.Event()

    def failing_after_the_cancel(now: float | None = None) -> None:
        in_flight.set()
        assert cancel_requested.wait(2)
        raise OSError("network is unreachable")

    monkeypatch.setattr(sender, "service", failing_after_the_cancel)
    tasks_before = asyncio.all_tasks()
    output = start_e131_output(sender, device_context(), "strip")
    try:
        assert await asyncio.to_thread(in_flight.wait, 2)
        stop = asyncio.ensure_future(output.stop_service())
        # stop_service cancels the service task before its first await.
        await asyncio.sleep(0)
        cancel_requested.set()
        # Bounded: a stop that never returns fails here, not at the job's
        # timeout.
        await asyncio.wait_for(stop, timeout=2)
        # The stop returned after the service task ended: nothing the test
        # started is still running.
        assert asyncio.all_tasks() - tasks_before == set()
    finally:
        await cancel_until_done(asyncio.all_tasks() - tasks_before)
        output.close()
