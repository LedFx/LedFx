"""Real LedFx adapter lifecycle plus independent local UDP wire checks."""

import asyncio
import contextlib
import errno
import logging
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
from typing import TypeVar
from unittest.mock import AsyncMock, patch

import numpy as np
import pytest
from led_protocols import (
    DDPSender,
    OPCSender,
    OSCSender,
    UDPRealtimeSender,
)

from ledfx.devices import Device
from ledfx.devices.context import DeviceContext
from ledfx.devices.ddp import DDPDevice, check_ddp_config
from ledfx.devices.native_packet import (
    NativePacketDevice,
    PacedOutput,
)
from ledfx.devices.open_pixel_control import OpenPixelControl
from ledfx.devices.osc import OSCServerDevice
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.devices.udp import (
    HYPERHDR_WAITS_S,
    MOST_HYPERHDR_PIXELS,
    MOST_WHITE_PIXELS,
    UDPRealtimeDevice,
    check_udp_realtime_config,
    keepalive_interval,
)
from ledfx.devices.wled import WLEDDevice
from ledfx.errors import AddressInUse, RefusedConfig
from ledfx.events import Event
from ledfx.messages import BadValue, message_in
from tests.native_sender_helpers import (
    NativeSender,
    native_sender,
    sender_that_receives,
)
from tests.test_utilities.device_context import device_context, device_context_parts
from tests.test_utilities.device_output import (
    settle,
    use_fast_retries,
)
from tests.test_utilities.fake_wled import fake_wled
from tests.test_utilities.sentences import refused_with

TDevice = TypeVar(
    "TDevice", bound=DDPDevice | OpenPixelControl | OSCServerDevice | UDPRealtimeDevice
)

# Seconds a test waits for a lost output to be reopened.
RETRY_WAIT_S = 3


def device(cls: type[TDevice], context: DeviceContext | None = None) -> TDevice:
    """A device of cls on the test's running loop, given context or a new
    one. Call from an async test."""
    settings: dict[str, str | int] = {
        "name": "test",
        "ip_address": "127.0.0.1",
        "pixel_count": 1,
    }
    if issubclass(cls, OpenPixelControl):
        settings["sync_mode"] = "UDP"
    d = cls(
        context if context is not None else device_context(),
        cls.config_model().model_validate(settings),
    )
    d._virtuals_objs = []
    return d


def make_capture(
    d: DDPDevice | OpenPixelControl | OSCServerDevice | UDPRealtimeDevice,
    destination: IPv4Address,
) -> DDPSender | OPCSender | PacedOutput[OSCSender] | PacedOutput[UDPRealtimeSender]:
    if isinstance(d, DDPDevice):
        return DDPSender._test_sender(
            d.pixel_count * 3,
            destination=destination,
            mode="capture",
            destination_id=d.config.destination_id,
            port=d.config.port,
            rgb_order=d.config.rgb_order,
            white_mode=d.config.white_mode,
        )
    if isinstance(d, OSCServerDevice):
        return PacedOutput(
            OSCSender._test_sender(
                destination=destination,
                pixel_count=d.pixel_count,
                path=d.config.path,
                send_type=d.config.send_type,
                starting_addr=d.config.starting_addr,
                mode="capture",
            )
        )
    if isinstance(d, UDPRealtimeDevice):
        return PacedOutput(
            UDPRealtimeSender._test_sender(
                destination=destination,
                pixel_count=d.pixel_count,
                packet_type=d.config.udp_packet_type,
                timeout=d.config.timeout,
                minimise_traffic=d.config.minimise_traffic,
                keepalive_interval=keepalive_interval(d.config),
                rgb_order=d.config.rgb_order,
                white_mode=d.config.white_mode,
                mode="capture",
            )
        )
    return OPCSender._test_sender(
        d.pixel_count,
        destination=destination,
        mode="capture",
        channel=d.config.channel,
    )


class CaptureSenders:
    """Builds capture senders from a device's config, in place of its
    _make_sender, and keeps every one built (unwrapped), oldest first."""

    def __init__(
        self, device: DDPDevice | OpenPixelControl | OSCServerDevice | UDPRealtimeDevice
    ) -> None:
        self.device = device
        self.built: list[NativeSender] = []

    def make_sender(
        self, destination: IPv4Address
    ) -> (
        DDPSender | OPCSender | PacedOutput[OSCSender] | PacedOutput[UDPRealtimeSender]
    ):
        sender = make_capture(self.device, destination)
        self.built.append(native_sender(sender))
        return sender


@pytest.mark.parametrize(
    "cls", [DDPDevice, OpenPixelControl, OSCServerDevice, UDPRealtimeDevice]
)
async def test_transactional_replacement_and_close(
    cls: type[DDPDevice]
    | type[OpenPixelControl]
    | type[OSCServerDevice]
    | type[UDPRealtimeDevice],
) -> None:
    d = device(cls)
    senders = CaptureSenders(d)
    with patch.object(d, "_make_sender", side_effect=senders.make_sender):
        d.activate()
        await settle(d)
        old = sender_that_receives(d, senders.built)
        assert old is not None
        assert old is not None and not hasattr(d, "_sock")
        d.flush(np.ones((1, 3)))
        d.update_config({"name": "renamed"})
        await settle(d)
        assert sender_that_receives(d, senders.built) is old
        d.update_config({"pixel_count": 481})
        await settle(d)
        current = sender_that_receives(d, senders.built)
        assert current is not None
        assert old.closed and current is not old
        assert d._pixels is not None
        assert d._pixels.shape == (481, 3)
        d.flush(np.ones((481, 3)))
        d.deactivate()
        await settle(d)
        assert current.closed and sender_that_receives(d, senders.built) is None
        d.deactivate()
        await settle(d)


# OSC validates a config by building a sender from it, so a sender that
# cannot be built rejects its config (test_osc_invalid_native_path...).
@pytest.mark.parametrize("cls", [DDPDevice, OpenPixelControl, UDPRealtimeDevice])
async def test_a_sender_that_cannot_be_built_takes_the_device_offline(
    cls: type[DDPDevice] | type[OpenPixelControl] | type[UDPRealtimeDevice],
) -> None:
    # Building a sender is part of opening the output: a failure is retried
    # with backoff, and no longer rejects the config. The out-of-date
    # sender closes, as it was built for the config the device no longer has.
    d = device(cls)
    senders = CaptureSenders(d)
    with patch.object(d, "_make_sender", side_effect=senders.make_sender):
        d.activate()
        await settle(d)
    current = sender_that_receives(d, senders.built)
    assert current is not None
    with patch.object(d, "_make_sender", side_effect=OSError("bind failed")):
        d.update_config({"pixel_count": 2})
        await settle(d)
    assert d.pixel_count == 2
    assert sender_that_receives(d, senders.built) is None and current.closed
    assert not d.online and d.is_active()
    d.deactivate()
    await settle(d)


async def test_a_stored_config_that_cannot_build_a_sender_waits_for_a_change(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Stored before the check existed: more pixels than one OPC frame
    # holds. It can never open, so it is not retried until it changes.
    use_fast_retries(monkeypatch)
    d = OpenPixelControl(
        device_context(),
        OpenPixelControl.Config.model_validate(
            {
                "name": "test",
                "ip_address": "127.0.0.1",
                "pixel_count": 21835,
                "sync_mode": "UDP",
            }
        ),
    )
    d._virtuals_objs = []
    with caplog.at_level(logging.DEBUG, logger="ledfx.devices.output_supervisor"):
        d.activate()
        await settle(d)
        await asyncio.sleep(0.2)  # past the first retries
    assert not d.online
    [warning] = caplog.records
    assert warning.levelno == logging.WARNING
    assert warning.exc_info is None
    d.deactivate()
    await settle(d)


def hyperhdr_config(**changes: object) -> UDPRealtimeDevice.Config:
    return UDPRealtimeDevice.Config.model_validate(
        {
            "name": "test",
            "ip_address": "127.0.0.1",
            "pixel_count": MOST_HYPERHDR_PIXELS,
            "udp_packet_type": "RGB (HyperHDR)",
            **changes,
        }
    )


def test_every_frame_for_hyperhdr_is_one_that_it_reads() -> None:
    # HyperHDR drops a datagram that is longer than 1500 bytes or not whole RGB
    # values, and takes each other one for a whole frame.
    check_udp_realtime_config(hyperhdr_config())
    with pytest.raises(BadValue):
        check_udp_realtime_config(hyperhdr_config(pixel_count=MOST_HYPERHDR_PIXELS + 1))
    sender = UDPRealtimeSender._test_sender(
        destination="127.0.0.1",
        pixel_count=MOST_HYPERHDR_PIXELS,
        packet_type="RGB (HyperHDR)",
        timeout=1,
        minimise_traffic=False,
        mode="capture",
    )
    frame = np.arange(MOST_HYPERHDR_PIXELS * 3).reshape(-1, 3) % 256
    sender.send(frame, now=0)
    [(packet, _)] = sender._engine.captures()
    assert packet == frame.astype(np.uint8).tobytes()
    assert len(packet) <= 1500


async def test_the_limit_of_hyperhdr_holds_for_its_format_only() -> None:
    d = UDPRealtimeDevice(
        device_context(), hyperhdr_config(pixel_count=600, udp_packet_type="DRGB")
    )
    d._virtuals_objs = []
    d.activate()
    await settle(d)
    with pytest.raises(BadValue) as refused:
        d.update_config({"udp_packet_type": "RGB (HyperHDR)"})
    message = message_in(refused.value.told)
    assert message is not None
    assert message.key == "hyperhdr_too_many_pixels"
    assert d.config.udp_packet_type == "DRGB"
    d.update_config({"udp_packet_type": "RGB (HyperHDR)", "pixel_count": 500})
    assert d.config.udp_packet_type == "RGB (HyperHDR)"
    d.deactivate()
    await settle(d)


@pytest.mark.parametrize(
    "cls", [DDPDevice, OpenPixelControl, OSCServerDevice, UDPRealtimeDevice]
)
async def test_configuration_validation_preserves_live_sender(
    cls: type[DDPDevice]
    | type[OpenPixelControl]
    | type[OSCServerDevice]
    | type[UDPRealtimeDevice],
) -> None:
    d = device(cls)
    senders = CaptureSenders(d)
    with patch.object(d, "_make_sender", side_effect=senders.make_sender):
        d.activate()
        await settle(d)
        old = sender_that_receives(d, senders.built)
        assert old is not None
        with pytest.raises(ValueError):
            d.update_config(
                {"pixel_count": 21835 if cls is OpenPixelControl else 2**32}
            )
        await settle(d)
        assert (
            sender_that_receives(d, senders.built) is old
            and not old.closed
            and d.pixel_count == 1
        )
        d.deactivate()
        await settle(d)


@pytest.mark.parametrize(
    "cls", [DDPDevice, OpenPixelControl, OSCServerDevice, UDPRealtimeDevice]
)
async def test_pending_resolution_cannot_resurrect(
    cls: type[DDPDevice]
    | type[OpenPixelControl]
    | type[OSCServerDevice]
    | type[UDPRealtimeDevice],
) -> None:
    d = device(cls)
    entered, release = asyncio.Event(), asyncio.Event()

    async def resolve(*args: object) -> IPv4Address:
        entered.set()
        await release.wait()
        return IPv4Address("127.0.0.1")

    senders = CaptureSenders(d)
    with (
        patch("ledfx.devices.context.look_up", side_effect=resolve),
        patch.object(d, "_make_sender", side_effect=senders.make_sender),
    ):
        d.activate()
        await entered.wait()
        d.deactivate()
        release.set()
        await settle(d)
    assert senders.built == [] and d.destination is None and not d.is_active()


@pytest.mark.parametrize(
    "cls", [DDPDevice, OpenPixelControl, OSCServerDevice, UDPRealtimeDevice]
)
async def test_virtual_callbacks_run_outside_ownership(
    cls: type[DDPDevice]
    | type[OpenPixelControl]
    | type[OSCServerDevice]
    | type[UDPRealtimeDevice],
) -> None:
    parts = device_context_parts()
    d = device(cls, parts.context)

    def check(event: Event) -> None:
        # The device's callback into the virtuals is now the geometry event.
        with ThreadPoolExecutor(max_workers=1) as pool:
            acquired = pool.submit(d.device_lock.acquire, True, 1).result(timeout=2)
            assert acquired
            pool.submit(d.device_lock.release).result(timeout=2)

    parts.events.check_on_fire = check
    d.update_config({"name": "changed"})
    assert len(parts.events.fired) == 1


class QuietSpellClock:
    """The clock a ConnectionlessOutput times its quiet spell with, moved
    by the test."""

    def __init__(self) -> None:
        self.now = 0.0

    def time(self) -> float:
        return self.now


async def test_ddp_offline_and_recovery_events(monkeypatch: pytest.MonkeyPatch):
    # Online again only after a spell with no failed send.
    monkeypatch.setattr("ledfx.devices.native_packet.QUIET_BEFORE_REACHABLE_S", 2.0)
    clock = QuietSpellClock()
    monkeypatch.setattr("ledfx.devices.native_packet.reachability_clock", clock.time)
    parts = device_context_parts()
    d = device(DDPDevice, parts.context)
    senders = CaptureSenders(d)
    with patch.object(d, "_make_sender", side_effect=senders.make_sender):
        d.activate()
        await settle(d)
        # Count only the events the failed and recovered sends fire.
        parts.events.fired.clear()
        [sender] = senders.built
        with patch.object(sender, "send", side_effect=OSError("UDP failed")):
            d.flush(np.zeros((1, 3)))
            d.flush(np.zeros((1, 3)))
        # Offline once, however many sends fail; the sender stays open.
        # The event fires on the loop.
        assert not d.online and senders.built == [sender] and not sender.closed
        await asyncio.sleep(0)
        assert len(parts.events.fired) == 1
        clock.now = 1.9  # just short of the quiet spell
        d.flush(np.zeros((1, 3)))
        assert not d.online
        clock.now = 2.0
        d.flush(np.zeros((1, 3)))
        assert d.online
        await asyncio.sleep(0)
        assert len(parts.events.fired) == 2
        d.deactivate()
        await settle(d)


@pytest.mark.parametrize(
    "cls", [DDPDevice, OpenPixelControl, OSCServerDevice, UDPRealtimeDevice]
)
async def test_close_waits_for_inflight_send(
    cls: type[DDPDevice]
    | type[OpenPixelControl]
    | type[OSCServerDevice]
    | type[UDPRealtimeDevice],
) -> None:
    d = device(cls)
    senders = CaptureSenders(d)
    entered, release, closed = threading.Event(), threading.Event(), threading.Event()

    def send(_: object, **kwargs: object) -> None:
        entered.set()
        assert release.wait(3)

    with patch.object(d, "_make_sender", side_effect=senders.make_sender):
        d.activate()
        await settle(d)
        old = sender_that_receives(d, senders.built)
        assert old is not None
        with (
            patch.object(old, "send", side_effect=send),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            inflight = pool.submit(d.flush, np.zeros((1, 3)))
            assert entered.wait(1)

            def close() -> None:
                d.deactivate()
                closed.set()

            closing = pool.submit(close)
            assert not closed.wait(0.05)
            release.set()
            inflight.result(timeout=2)
            closing.result(timeout=2)
        await settle(d)
        assert old.closed and closed.is_set()


async def test_wled_delegates_to_native_ddp_loopback():
    d = WLEDDevice(
        device_context(),
        WLEDDevice.Config.model_validate(
            {
                "name": "wled",
                "ip_address": "127.0.0.1",
                "pixel_count": 481,
                "sync_mode": "DDP",
            }
        ),
    )
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver,
        patch("ledfx.devices.wled.WLED", return_value=fake_wled(481)),
    ):
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(1)
        d.sync_modes.ddp.port = receiver.getsockname()[1]
        d.activate()
        await settle(d)
        d.flush(np.ones((481, 3)))
        # DDP headers: the WLED device sends through a DDP sender.
        first = receiver.recvfrom(65535)[0]
        final = receiver.recvfrom(65535)[0]
        assert first[:4] == bytes([0x40, 2, 11, 1]) and len(first) == 1450
        assert final[:4] == bytes([0x41, 2, 11, 1]) and final[4:8] == (1440).to_bytes(
            4, "big"
        )
        assert first[10:] + final[10:] == bytes([1]) * 1443
        d.deactivate()
        await settle(d)
        # The sender is closed: a frame after deactivating sends nothing.
        d.flush(np.full((481, 3), 2))
        receiver.settimeout(0.1)
        with pytest.raises(TimeoutError):
            receiver.recvfrom(65535)


def test_shared_base_is_not_registered():
    assert NativePacketDevice not in Device.registry().values()
    assert DDPDevice in Device.registry().values()
    assert OpenPixelControl in Device.registry().values()


async def test_wled_udp_uses_native_sender_and_full_static_refresh() -> None:
    d = WLEDDevice(
        device_context(),
        WLEDDevice.Config.model_validate(
            {
                "name": "test",
                "ip_address": "127.0.0.1",
                "pixel_count": 970,
                "sync_mode": "UDP",
            }
        ),
    )
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver,
        patch("ledfx.devices.wled.WLED", return_value=fake_wled(970)),
    ):
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(1)
        d.sync_modes.udp.port = receiver.getsockname()[1]
        d.activate()
        await settle(d)
        # Only around the sends: the patch replaces time.monotonic for every
        # module, the event loop's clock too.
        with patch("ledfx.devices.native_packet.time.monotonic", return_value=0):
            d.flush(np.ones((970, 3)))
        first = [receiver.recvfrom(65535)[0] for _ in range(2)]
        with patch("ledfx.devices.native_packet.time.monotonic", return_value=2):
            d.flush(np.ones((970, 3)))
        assert [receiver.recvfrom(65535)[0] for _ in range(2)] == first
        assert [int.from_bytes(p[2:4], "big") for p in first] == [0, 485]
        # WLED on an ESP32 reads 1460 bytes of a packet and drops the rest.
        assert max(len(p) for p in first) <= 1460
        d.deactivate()
        await settle(d)


@pytest.mark.parametrize(
    "cls", [DDPDevice, OpenPixelControl, OSCServerDevice, UDPRealtimeDevice]
)
async def test_unchanged_dns_preserves_native_sender_and_frame(
    cls: type[TDevice],
) -> None:
    d = device(cls)
    senders = CaptureSenders(d)
    with patch.object(d, "_make_sender", side_effect=senders.make_sender):
        d.activate()
        await settle(d)
    built_before = len(senders.built)
    old = senders.built[-1]
    pixels = d._pixels
    assert pixels is not None
    pixels[:] = [[17, 34, 51]]
    d.flush(pixels)
    try:
        with patch(
            "ledfx.devices.context.look_up", return_value=IPv4Address("127.0.0.1")
        ):
            await d.resolve_address()
            await settle(d)
        # No sender was built for the unchanged address.
        assert len(senders.built) == built_before and not old.closed
        assert d._pixels is pixels
        np.testing.assert_array_equal(pixels, [[17, 34, 51]])
        pixels[:] = [[18, 35, 52]]
        d.flush(pixels)
        if isinstance(old, DDPSender):
            packets = old._engine.captures()
            assert [packet[0][1] & 0x0F for packet in packets] == [2, 3]
    finally:
        d.deactivate()
        await settle(d)


@pytest.mark.parametrize(
    "cls", [DDPDevice, OpenPixelControl, OSCServerDevice, UDPRealtimeDevice]
)
async def test_native_stateful_resolved_destination_change(
    cls: type[TDevice],
) -> None:
    d = device(cls)
    senders = CaptureSenders(d)
    with patch.object(d, "_make_sender", side_effect=senders.make_sender):
        d.activate()
        await settle(d)
        old, pixels = sender_that_receives(d, senders.built), d._pixels
        assert pixels is not None
        pixels[:] = [[17, 34, 51]]
        try:
            with patch(
                "ledfx.devices.context.look_up",
                return_value=IPv4Address("127.0.0.2"),
            ):
                await d.resolve_address()
                await settle(d)
            assert (
                old is not None
                and old.closed
                and sender_that_receives(d, senders.built) is not old
            )
            assert d.destination == IPv4Address("127.0.0.2")
            assert d._pixels is pixels and d.is_active()
            np.testing.assert_array_equal(pixels, [[17, 34, 51]])
            d.flush(pixels)
            sender = sender_that_receives(d, senders.built)
            assert sender is not None
            assert sender._engine.captures()[0][1].startswith("127.0.0.2:")
        finally:
            d.deactivate()
            await settle(d)


@pytest.mark.parametrize(
    "mode", ["One_Argument", "Three_Arguments", "Three_Addresses", "All_To_One"]
)
async def test_osc_validation_closes_public_sender_without_publishing(
    mode: str,
) -> None:
    d = device(OSCServerDevice)
    d._config = d.config.model_copy(update={"send_type": mode})
    public_factory = d._make_sender
    probes: list[PacedOutput[OSCSender]] = []

    def make_probe(destination: IPv4Address) -> PacedOutput[OSCSender]:
        probe = public_factory(destination)
        probes.append(probe)
        return probe

    with (
        patch.object(d, "_make_sender", side_effect=make_probe),
        patch.object(OSCSender, "_test_sender", side_effect=AssertionError("test API")),
    ):
        d._validate_configuration()
    assert len(probes) == 1 and probes[0].sender.closed
    assert not d.is_active()


@pytest.mark.parametrize("path", ["missing-leading-slash", "/invalid\0path"])
async def test_osc_invalid_native_path_preserves_live_sender(path: str) -> None:
    d = device(OSCServerDevice)
    senders = CaptureSenders(d)
    with patch.object(d, "_make_sender", side_effect=senders.make_sender):
        d.activate()
        await settle(d)
    live = sender_that_receives(d, senders.built)
    assert live is not None
    try:
        with pytest.raises(ValueError):
            d.update_config({"path": path})
        assert sender_that_receives(d, senders.built) is live and not live.closed
        assert d.config.path == "/0/dmx/{address}"
    finally:
        d.deactivate()
        await settle(d)
    assert live.closed


async def test_osc_output_paths_and_refresh_rate_reconfigure_native() -> None:
    d = device(OSCServerDevice)
    senders = CaptureSenders(d)
    with patch.object(d, "_make_sender", side_effect=senders.make_sender):
        d.activate()
        await settle(d)
        old = sender_that_receives(d, senders.built)
        d.update_config({"path": "/new/{address:04d}", "starting_addr": 17})
        await settle(d)
        assert old is not None and old.closed
        d.flush(np.zeros((1, 3)))
        sender = senders.built[-1]
        assert sender._engine.captures()[0][0].startswith(b"/new/0017\0")
        d.deactivate()
        await settle(d)
    u = device(UDPRealtimeDevice)
    udp_senders = CaptureSenders(u)
    with patch.object(u, "_make_sender", side_effect=udp_senders.make_sender):
        u.activate()
        await settle(u)
        old = sender_that_receives(u, udp_senders.built)
        u.update_config({"refresh_rate": 30})
        await settle(u)
        assert old is not None and old.closed
        assert keepalive_interval(u.config) == 14 / 30
        u.deactivate()
        await settle(u)


@pytest.mark.parametrize("timeout", [1, 3, 10, 255])
async def test_hyperhdr_never_waits_three_seconds_for_a_still_picture(
    timeout: int,
) -> None:
    d = device(UDPRealtimeDevice)
    d.update_config({"udp_packet_type": "RGB (HyperHDR)", "timeout": timeout})
    assert keepalive_interval(d.config) <= timeout / 2
    # Even if one packet is lost.
    assert keepalive_interval(d.config) < HYPERHDR_WAITS_S / 2
    d.update_config({"udp_packet_type": "DRGB", "timeout": 10})
    assert keepalive_interval(d.config) > 4


@pytest.mark.parametrize(
    "change", [{"port": 9001}, {"path": "/other/{address}"}, {"starting_addr": 1}]
)
async def test_actual_osc_coexistence_rules(change: dict[str, object]) -> None:
    from ledfx.devices import DeviceManager

    registry = object.__new__(DeviceManager)
    existing = device(OSCServerDevice)
    vars(existing)["_type"] = "osc"  # RegistryLoader sets this creation metadata.
    config = existing.config.model_dump()
    with refused_with(AddressInUse, "osc_destination_taken"):
        registry.run_device_ip_tests("osc", config, existing)
    config.update(change)
    registry.run_device_ip_tests("osc", config, existing)


@pytest.mark.parametrize(
    "cls", [DDPDevice, OpenPixelControl, OSCServerDevice, UDPRealtimeDevice]
)
async def test_a_failed_reopen_for_a_new_address_takes_the_device_offline(
    cls: type[TDevice],
) -> None:
    # The sender for the old address closes: the address it sends to is no
    # longer the device's. The device stays wanted and retries.
    d = device(cls)
    senders = CaptureSenders(d)
    with patch.object(d, "_make_sender", side_effect=senders.make_sender):
        d.activate()
        await settle(d)
    old = sender_that_receives(d, senders.built)
    try:
        with (
            patch(
                "ledfx.devices.context.look_up",
                return_value=IPv4Address("127.0.0.2"),
            ),
            patch.object(d, "_make_sender", side_effect=OSError("candidate failed")),
        ):
            await d.resolve_address()
            await settle(d)
        assert d.destination == IPv4Address("127.0.0.2") and not d.online
        assert (
            sender_that_receives(d, senders.built) is None
            and old is not None
            and old.closed
        )
        assert d.is_active()
    finally:
        d.deactivate()
        await settle(d)


async def test_a_failed_refresh_leaves_a_streaming_device_online() -> None:
    # The frames it sends say whether the device answers, not a lookup.
    d = device(DDPDevice)
    with patch.object(d, "_make_sender", side_effect=CaptureSenders(d).make_sender):
        d.activate()
        await settle(d)
        with patch(
            "ledfx.devices.context.look_up",
            new=AsyncMock(side_effect=OutputNotReady("DNS failed")),
        ):
            await d.resolve_address()
        await settle(d)
        assert d.online
        d.flush(np.ones((1, 3)))
        assert d.online
        d.deactivate()
        await settle(d)


async def test_a_refresh_that_finds_a_new_address_looks_it_up_once() -> None:
    d = device(DDPDevice)
    lookups: list[str] = []

    async def resolve(host: str, *args: object) -> IPv4Address:
        lookups.append(host)
        return IPv4Address("127.0.0.2")

    with patch.object(d, "_make_sender", side_effect=CaptureSenders(d).make_sender):
        d.activate()
        await settle(d)
        with patch("ledfx.devices.context.look_up", side_effect=resolve):
            await d.resolve_address()
            await settle(d)
        assert lookups == ["127.0.0.1"] and d.destination == IPv4Address("127.0.0.2")
        d.deactivate()
        await settle(d)


async def test_a_sender_whose_every_send_fails_is_built_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A connected UDP socket keeps the source address it connected from:
    # after the host's own address changes (a DHCP renew), every send fails
    # until the device builds a new sender.
    use_fast_retries(monkeypatch)
    monkeypatch.setattr("ledfx.devices.native_packet.FAILING_BEFORE_LOST_S", 10.0)
    monkeypatch.setattr("ledfx.devices.native_packet.QUIET_BEFORE_REACHABLE_S", 2.0)
    clock = QuietSpellClock()
    monkeypatch.setattr("ledfx.devices.native_packet.reachability_clock", clock.time)
    parts = device_context_parts()
    d = device(DDPDevice, parts.context)
    senders = CaptureSenders(d)
    with patch.object(d, "_make_sender", side_effect=senders.make_sender):
        d.activate()
        await settle(d)
        [stale] = senders.built
        no_network = OSError(errno.ENETUNREACH, "Network is unreachable")
        with patch.object(stale, "send", side_effect=no_network):
            d.flush(np.zeros((1, 3)))
            clock.now = 9.9
            d.flush(np.zeros((1, 3)))
            assert senders.built == [stale] and not d.online
            await asyncio.sleep(0)
            # Count only what the rebuild announces from here on.
            parts.events.fired.clear()
            clock.now = 10.0
            d.flush(np.zeros((1, 3)))
        async with asyncio.timeout(RETRY_WAIT_S):
            while len(senders.built) < 2:
                await asyncio.sleep(0.01)
        await settle(d)
        fresh = senders.built[1]
        assert stale.closed
        with patch.object(fresh, "send", side_effect=no_network):
            d.flush(np.zeros((1, 3)))
        # Still out of reach: offline throughout, and nothing announced.
        await asyncio.sleep(0)
        assert not d.online and len(parts.events.fired) == 0
        clock.now = 12.0
        assert sender_that_receives(d, senders.built) is fresh
        await asyncio.sleep(0)
        assert d.online and len(parts.events.fired) == 1
        d.deactivate()
        await settle(d)


async def packets_sent(
    cls: type[DDPDevice] | type[UDPRealtimeDevice],
    pixels: list[list[int]],
    **settings: object,
) -> list[bytes]:
    """The packets that go out for one frame, from the sender the device builds."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(0.1)
        d = cls(
            device_context(),
            cls.config_model().model_validate(
                {
                    "name": "test",
                    "ip_address": "127.0.0.1",
                    "pixel_count": len(pixels),
                    "port": receiver.getsockname()[1],
                    **settings,
                }
            ),
        )
        d._virtuals_objs = []
        d.activate()
        await settle(d)
        try:
            d.flush(np.array(pixels, dtype=np.float64))
            packets: list[bytes] = []
            with contextlib.suppress(TimeoutError):
                while True:
                    packets.append(receiver.recvfrom(65535)[0])
            return packets
        finally:
            d.deactivate()
            await settle(d)


ORANGE_AND_TEAL = [[250, 120, 30], [10, 200, 180]]


async def test_ddp_without_the_new_settings_sends_what_it_always_sent() -> None:
    # Written out, not made with the sender: ledfx-senders 0.9.1, which had neither
    # setting, sends the same.
    [packet] = await packets_sent(DDPDevice, ORANGE_AND_TEAL)
    # The number 2: the sender counts up before it sends.
    header = bytes([0x41, 2, 0x0B, 1, 0, 0, 0, 0, 0, 6])
    assert packet == header + bytes([250, 120, 30, 10, 200, 180])


@pytest.mark.parametrize(
    ("packet_type", "expected"),
    [
        ("DRGB", [2, 1, 250, 120, 30, 10, 200, 180]),
        ("WARLS", [1, 1, 0, 250, 120, 30, 1, 10, 200, 180]),
        ("DRGBW", [3, 1, 250, 120, 30, 0, 10, 200, 180, 0]),
        ("DNRGB", [4, 1, 0, 0, 250, 120, 30, 10, 200, 180]),
        ("adaptive_smallest", [2, 1, 250, 120, 30, 10, 200, 180]),
        ("RGB (HyperHDR)", [250, 120, 30, 10, 200, 180]),
    ],
)
async def test_udp_realtime_without_the_new_settings_sends_what_it_always_sent(
    packet_type: str, expected: list[int]
) -> None:
    [packet] = await packets_sent(
        UDPRealtimeDevice, ORANGE_AND_TEAL, udp_packet_type=packet_type
    )
    assert packet == bytes(expected)


async def test_ddp_sends_white_as_a_fourth_channel_and_says_so() -> None:
    [packet] = await packets_sent(
        DDPDevice, ORANGE_AND_TEAL, rgb_order="GRB", white_mode="Accurate"
    )
    # The data type 0x1B says RGBW. White comes last, whatever the order.
    assert packet[:10] == bytes([0x41, 2, 0x1B, 1, 0, 0, 0, 0, 0, 8])
    assert packet[10:] == bytes([90, 220, 0, 30, 190, 0, 170, 10])


async def test_udp_realtime_sends_white_with_drgbw() -> None:
    [packet] = await packets_sent(
        UDPRealtimeDevice,
        ORANGE_AND_TEAL,
        udp_packet_type="DRGBW",
        rgb_order="GRB",
        white_mode="Brighter",
    )
    assert packet == bytes([3, 1, 120, 250, 30, 30, 200, 10, 180, 10])


async def test_udp_realtime_has_room_for_the_white_of_364_leds() -> None:
    # The first byte is the format. For more LEDs the sender takes DRGB (2).
    most = [[1, 2, 3]] * MOST_WHITE_PIXELS
    [packet] = await packets_sent(
        UDPRealtimeDevice, most, udp_packet_type="DRGBW", white_mode="Accurate"
    )
    assert packet == bytes([3, 1]) + bytes([0, 1, 2, 1]) * MOST_WHITE_PIXELS
    packets = await packets_sent(
        UDPRealtimeDevice, [*most, [1, 2, 3]], udp_packet_type="DRGBW"
    )
    assert {packet[0] for packet in packets} == {2}


@pytest.mark.parametrize(
    "without_room",
    [
        {"udp_packet_type": "DRGB", "pixel_count": 10},
        {"udp_packet_type": "DRGBW", "pixel_count": MOST_WHITE_PIXELS + 1},
    ],
)
async def test_udp_realtime_says_beside_white_leds_that_there_is_no_room(
    without_room: dict[str, object],
) -> None:
    d = device(UDPRealtimeDevice)
    d.update_config(without_room)
    with pytest.raises(RefusedConfig) as refused:
        d.update_config({"white_mode": "Accurate"})
    assert refused.value.setting == "white_mode"
    assert d.config.white_mode == "None"
    # And the other way round, once there is white.
    d.update_config(
        {"udp_packet_type": "DRGBW", "pixel_count": 300, "white_mode": "Accurate"}
    )
    with pytest.raises(RefusedConfig):
        d.update_config(without_room)
    assert d.pixel_count == 300


def test_ddp_with_white_has_room_for_fewer_leds() -> None:
    most = (2**32 - 1) // 4
    config = DDPDevice.Config.model_validate(
        {
            "name": "test",
            "ip_address": "127.0.0.1",
            "pixel_count": most,
            "white_mode": "Zero",
        }
    )
    check_ddp_config(config)
    with pytest.raises(BadValue):
        check_ddp_config(config.model_copy(update={"pixel_count": most + 1}))
