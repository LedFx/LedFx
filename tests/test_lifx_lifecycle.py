"""A LIFX device on the output lifecycle: detected once when it is added,
powered on when its output opens, sent each frame, and powered off and
closed when it stops."""

import asyncio
from collections.abc import Iterator
from concurrent.futures import Executor
from contextlib import contextmanager
from ipaddress import IPv4Address
from typing import Self
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
from lifx import Animator, Light, MultiZoneLight
from lifx.animation import AnimatorStats
from lifx.exceptions import LifxNetworkError, LifxTimeoutError
from lifx.network.connection import DeviceConnection
from lifx.protocol import packets
from typing_extensions import override

from ledfx.devices.addresses import Host
from ledfx.devices.lifx import LifxAnimatorOutput, LifxDevice
from ledfx.devices.output_supervisor import FrameDropped, OutputLost
from ledfx.events import DeviceGeometryChangedEvent
from tests.test_utilities.device_context import device_context, device_context_parts
from tests.test_utilities.device_output import reason_offline, settle, use_fast_retries
from tests.test_utilities.fake_lifx import FakeMatrix, tile

SERIAL = "d073d5000004"


class BulbRecord:
    """What the FakeBulbs were asked to do."""

    def __init__(self) -> None:
        self.clear()

    def clear(self) -> None:
        self.found_at: list[str] = []
        self.calls: list[str] = []
        self.colours: list[packets.Light.SetColor] = []
        self.sent = asyncio.Event()
        self.power_fails = False
        self.power_off_fails = False
        # Cleared, a power off waits for it.
        self.release_power_off = asyncio.Event()
        self.release_power_off.set()
        self.power_off_started = asyncio.Event()
        # Raised by every colour sent from now on, if set.
        self.send_error: LifxNetworkError | None = None
        # Cleared, a colour's send waits for it.
        self.release_sends = asyncio.Event()
        self.release_sends.set()
        # Set when a colour's send starts, before it waits.
        self.send_started = asyncio.Event()
        # Sends cancelled while they waited.
        self.cancelled_sends = 0


BULBS = BulbRecord()


class RecordingConnection(DeviceConnection):
    """Records the packets sent through it instead of sending them."""

    @override
    async def send_packet(
        self,
        packet: packets.Light.SetColor,
        source: int | None = None,
        sequence: int = 0,
        ack_required: bool = False,
        res_required: bool = False,
    ) -> None:
        BULBS.send_started.set()
        try:
            await BULBS.release_sends.wait()
        except asyncio.CancelledError:
            BULBS.cancelled_sends += 1
            raise
        if BULBS.send_error is not None:
            raise BULBS.send_error
        BULBS.colours.append(packet)
        BULBS.sent.set()


class FakeBulb(Light):
    """A bulb that answers without a network, and records what it is
    asked in BULBS."""

    def __init__(self, serial: str, ip: str, port: int) -> None:
        super().__init__(serial=serial, ip=ip, port=port)
        self.connection = RecordingConnection(serial=serial, ip=ip, port=port)

    @override
    async def __aenter__(self) -> Self:
        return self

    @override
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> None:
        return None

    @override
    async def ensure_capabilities(self) -> None:
        BULBS.calls.append("capabilities")

    @override
    async def set_power(self, level: bool | int, duration: float = 0.0) -> None:
        if BULBS.power_fails:
            raise LifxTimeoutError("no response")
        BULBS.calls.append(f"power {level}")

    @override
    async def close(self) -> None:
        BULBS.calls.append("close")


async def find_bulb(ip: str, port: int) -> FakeBulb:
    BULBS.found_at.append(ip)
    return FakeBulb(serial=SERIAL, ip=ip, port=port)


@contextmanager
def a_bulb_on_the_network() -> Iterator[None]:
    """find_by_ip finds a FakeBulb, which the device then connects to as
    its own class."""
    BULBS.clear()
    with (
        patch("ledfx.devices.lifx.find_by_ip", new=find_bulb),
        patch.dict("ledfx.devices.lifx.LIFX_CLASS_MAP", {"FakeBulb": FakeBulb}),
    ):
        yield


def bulb_device() -> LifxDevice:
    config = LifxDevice.Config.model_validate(
        {"name": "bulb", "ip_address": "127.0.0.1", "refresh_rate": 30}
    )
    return LifxDevice(device_context(), config)


async def test_a_bulb_is_detected_once_then_powered_on_and_sent_each_colour() -> None:
    with a_bulb_on_the_network():
        device = bulb_device()
        await device.async_initialize()
        device.activate()
        await settle(device)
        device.flush(np.array([[255.0, 0.0, 0.0]]))
        await asyncio.wait_for(BULBS.sent.wait(), 2)
        assert device.online
        # Detected when added; the first connect does not detect again.
        assert BULBS.found_at == ["127.0.0.1"]
        assert BULBS.calls == ["capabilities", "power True"]
        (packet,) = BULBS.colours
        assert packet.color.brightness == 65535
        # A bulb fades to each colour over a frame, less 2 ms.
        assert packet.duration == device.frame_duration_ms == 1000 // 20 - 2
        await device.async_shutdown()


async def test_a_bulb_is_powered_off_and_closed_when_it_stops() -> None:
    with a_bulb_on_the_network():
        device = bulb_device()
        device.activate()
        await settle(device)
        device.deactivate()
        await settle(device)
        assert BULBS.calls == ["capabilities", "power True", "power False", "close"]
        device.flush(np.array([[255.0, 0.0, 0.0]]))
        await asyncio.sleep(0)
        assert BULBS.colours == []
        await device.async_shutdown()


async def test_a_bulb_that_does_not_answer_is_offline_and_closed() -> None:
    with a_bulb_on_the_network():
        BULBS.power_fails = True
        device = bulb_device()
        device.activate()
        await settle(device)
        assert not device.online
        assert BULBS.calls == ["capabilities", "close"]
        await device.async_shutdown()


class AddressMovedDuringTheLookUp:
    """Looks addresses up as themselves; while the first lookup runs, the
    device's address changes to MOVED_TO."""

    MOVED_TO = "127.0.0.2"

    def __init__(self, device: LifxDevice) -> None:
        self.device = device
        self.looked_up: list[str] = []

    async def look_up(self, address: Host, executor: Executor | None) -> IPv4Address:
        self.looked_up.append(address)
        if len(self.looked_up) == 1:
            self.device.update_config({"ip_address": self.MOVED_TO})
        return IPv4Address(address)


async def test_a_bulb_that_moves_while_it_is_looked_up_is_detected_at_the_new_address() -> (
    None
):
    with a_bulb_on_the_network():
        device = bulb_device()
        lookups = AddressMovedDuringTheLookUp(device)
        with patch("ledfx.devices.context.look_up", new=lookups.look_up):
            await device.async_initialize()
        assert BULBS.found_at == [AddressMovedDuringTheLookUp.MOVED_TO]
        await device.async_shutdown()


async def test_a_detected_size_refits_the_virtuals() -> None:
    with a_bulb_on_the_network():
        config = LifxDevice.Config.model_validate(
            {"name": "bulb", "ip_address": "127.0.0.1", "pixel_count": 5}
        )
        parts = device_context_parts()
        device = LifxDevice(parts.context, config)
        await device.async_initialize()
        # A bulb has one pixel: its virtuals are fitted to that.
        assert device.pixel_count == 1
        fired = parts.events.fired
        refits = [
            event
            for event in fired
            if isinstance(event, DeviceGeometryChangedEvent) and event.rows is None
        ]
        assert [event.device_id for event in refits] == [device.id]
        await device.async_shutdown()


async def test_a_bulb_whose_colours_cannot_be_sent_is_reopened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_fast_retries(monkeypatch)
    with a_bulb_on_the_network():
        device = bulb_device()
        device.activate()
        await settle(device)
        assert device.online
        BULBS.send_error = LifxNetworkError("network is unreachable")
        device.flush(np.array([[255.0, 0.0, 0.0]]))
        async with asyncio.timeout(2):
            while BULBS.calls.count("power True") < 2:
                await asyncio.sleep(0.01)
        # The lost output was powered off and closed before the reopen.
        assert BULBS.calls[:4] == [
            "capabilities",
            "power True",
            "power False",
            "close",
        ]
        await device.async_shutdown()


async def test_a_colour_still_sending_when_the_bulb_stops_is_cancelled() -> None:
    with a_bulb_on_the_network():
        device = bulb_device()
        device.activate()
        await settle(device)
        BULBS.release_sends.clear()
        device.flush(np.array([[255.0, 0.0, 0.0]]))
        await asyncio.wait_for(BULBS.send_started.wait(), 2)
        device.deactivate()
        await settle(device)
        assert BULBS.cancelled_sends == 1
        BULBS.release_sends.set()
        await asyncio.sleep(0.01)
        assert BULBS.colours == []
        await device.async_shutdown()


def test_an_animator_frame_that_cannot_be_sent_loses_the_output() -> None:
    animator = MagicMock(spec=Animator)
    animator.pixel_count = 1
    animator.send_frame.side_effect = LifxNetworkError("network is unreachable")
    output = LifxAnimatorOutput(MagicMock(spec=Light), animator, "strip")
    with pytest.raises(OutputLost, match="network is unreachable"):
        output.send(np.array([[255.0, 0.0, 0.0]]))


class FakeStripWithoutExtendedMultizone(MultiZoneLight):
    """A strip of an unknown product, so without extended multizone, that
    answers without a network and records what it is asked in BULBS."""

    @override
    async def __aenter__(self) -> Self:
        return self

    @override
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> None:
        return None

    @override
    async def ensure_capabilities(self) -> None:
        BULBS.calls.append("capabilities")

    @override
    async def get_zone_count(self) -> int:
        return 8

    @override
    async def set_power(self, level: bool | int, duration: float = 0.0) -> None:
        BULBS.calls.append(f"power {level}")

    @override
    async def close(self) -> None:
        BULBS.calls.append("close")


async def find_strip(ip: str, port: int) -> FakeStripWithoutExtendedMultizone:
    BULBS.found_at.append(ip)
    return FakeStripWithoutExtendedMultizone(serial=SERIAL, ip=ip, port=port)


async def test_a_strip_without_extended_multizone_waits_for_a_config_change(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Regression: the Animator cannot drive such a strip, so it is not
    powered on and retried with a traceback each time; it waits for a
    config change, as main's single failed open did."""
    use_fast_retries(monkeypatch)
    BULBS.clear()
    with (
        patch("ledfx.devices.lifx.find_by_ip", new=find_strip),
        patch.dict(
            "ledfx.devices.lifx.LIFX_CLASS_MAP",
            {"FakeStripWithoutExtendedMultizone": FakeStripWithoutExtendedMultizone},
        ),
    ):
        device = bulb_device()
        await device.async_initialize()
        assert device.running_type == "strip"
        device.activate()
        await settle(device)
        # Long enough for the fast retries to run, had it been retried.
        await asyncio.sleep(0.5)
        assert "power True" not in BULBS.calls
        assert reason_offline(device) == (
            "This LIFX strip has no extended multizone mode, which LedFx needs"
        )
        assert [record for record in caplog.records if record.exc_info] == []
        await device.async_shutdown()


def test_a_frame_the_animator_holds_back_is_dropped() -> None:
    """Its flow control sends nothing while the device is behind with its
    answers: that frame did not go through."""
    animator = MagicMock(spec=Animator)
    animator.pixel_count = 1
    animator.send_frame.return_value = AnimatorStats(
        packets_sent=0, total_time_ms=0.0, gated=True
    )
    output = LifxAnimatorOutput(MagicMock(spec=Light), animator, "strip")
    with pytest.raises(FrameDropped):
        output.send(np.array([[255.0, 0.0, 0.0]]))


class RecordedMatrix(FakeMatrix):
    """A matrix of one tile that records what it is asked in BULBS."""

    def __init__(self, serial: str, ip: str, port: int) -> None:
        super().__init__([tile(0.0)], serial=serial, ip=ip, port=port)

    @override
    async def set_power(self, level: bool | int, duration: float = 0.0) -> None:
        if BULBS.power_fails:
            raise LifxTimeoutError("no response")
        BULBS.calls.append(f"power {level}")
        if level:
            return
        BULBS.power_off_started.set()
        await BULBS.release_power_off.wait()
        if BULBS.power_off_fails:
            raise LifxTimeoutError("no response")

    @override
    async def close(self) -> None:
        BULBS.calls.append("close")


async def find_matrix(ip: str, port: int) -> RecordedMatrix:
    return RecordedMatrix(serial=SERIAL, ip=ip, port=port)


@contextmanager
def a_recorded_matrix(animator: AsyncMock) -> Iterator[None]:
    """find_by_ip finds a RecordedMatrix, whose Animator animator builds."""
    BULBS.clear()
    with (
        patch("ledfx.devices.lifx.find_by_ip", new=find_matrix),
        patch.dict(
            "ledfx.devices.lifx.LIFX_CLASS_MAP", {"RecordedMatrix": RecordedMatrix}
        ),
        patch("ledfx.devices.lifx.Animator.for_matrix", new=animator),
    ):
        yield


@pytest.mark.parametrize("power_off_fails", [False, True])
@pytest.mark.parametrize("error", [LifxTimeoutError("no tiles"), RuntimeError("a bug")])
async def test_a_matrix_whose_animator_fails_is_powered_off_again(
    error: Exception, power_off_fails: bool
) -> None:
    with a_recorded_matrix(AsyncMock(side_effect=error)):
        BULBS.power_off_fails = power_off_fails
        device = bulb_device()
        device.activate()
        await settle(device)
        assert not device.online
        assert BULBS.calls == ["power True", "power False", "close"]
        await device.async_shutdown()


async def test_a_matrix_that_was_not_powered_on_is_not_powered_off() -> None:
    with a_recorded_matrix(AsyncMock()):
        BULBS.power_fails = True
        device = bulb_device()
        device.activate()
        await settle(device)
        assert BULBS.calls == ["close"]
        await device.async_shutdown()


async def test_a_power_off_the_core_cancels_still_closes_the_connection() -> None:
    animator = MagicMock(spec=Animator, canvas_width=8, canvas_height=8, pixel_count=64)
    with a_recorded_matrix(AsyncMock(return_value=animator)):
        device = bulb_device()
        device.activate()
        await settle(device)
        assert device.online
        BULBS.release_power_off.clear()
        device.deactivate()
        await asyncio.wait_for(BULBS.power_off_started.wait(), 2)
        # As the core does at shutdown, once its wait for the devices is
        # over.
        left = asyncio.all_tasks() - {asyncio.current_task()}
        for task in left:
            task.cancel()
        await asyncio.wait(left, timeout=2)
        assert BULBS.calls == ["power True", "power False", "close"]
