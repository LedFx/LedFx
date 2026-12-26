"""A Zengge (MagicHome, FluxLED) bulb is connected off the event loop
when its output opens, not when the device is created, and is turned off
when it stops."""

import asyncio
import logging
import socket
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from functools import partial
from unittest.mock import patch

import flux_led
import numpy as np
import pytest

from ledfx.devices.context import KnownLights
from ledfx.devices.zengee import ZenggeDevice
from tests.test_utilities.device_context import ToldLights, device_context
from tests.test_utilities.device_output import (
    flush_and_wait,
    reason_offline,
    settle,
    use_fast_retries,
)
from tests.test_utilities.waiting import until


class FakeBulb:
    """Stands in for flux_led.WifiLedBulb: records the calls it gets."""

    def __init__(self, address: str, connected_on: list[threading.Thread]) -> None:
        self.address = address
        self._socket: socket.socket | None = None
        self.connected = True
        # Whether it told its state when it was connected.
        self.available = True
        # Each thread that connected a bulb.
        self.connected_on = connected_on
        self.calls: list[str] = []
        self.colors: list[tuple[int, int, int]] = []
        # Raised by setRgb, if set: the connection failed.
        self.send_error: OSError | None = None
        # Raised by turnOn, if set.
        self.turn_on_error: OSError | None = None

    def turnOn(self) -> None:
        if self.turn_on_error is not None:
            raise self.turn_on_error
        self.calls.append("on")
        self.connected = False  # flux_led drops it once the bulb answers

    def turnOff(self) -> None:
        self.calls.append("off")
        self.connected = False

    def connect(self) -> None:
        self.connected_on.append(threading.current_thread())
        self.connected = True

    def setRgb(
        self, red: int, green: int, blue: int, persist: bool, retry: int
    ) -> None:
        if self.send_error is not None:
            raise self.send_error
        if not self.connected:
            self.connect()
        self.colors.append((red, green, blue))

    def close(self) -> None:
        self.calls.append("close")


class FakeBulbs:
    """Each bulb a device connects to, and the thread it connected on."""

    def __init__(self) -> None:
        self.bulbs: list[FakeBulb] = []
        self.connected_on: list[threading.Thread] = []
        # Raised by each connect, if set: the bulb cannot be reached.
        self.connect_error: OSError | None = None
        # Given to each bulb made from now on: raised by its turnOn.
        self.turn_on_error: OSError | None = None

    def connect(self, address: str) -> FakeBulb:
        self.connected_on.append(threading.current_thread())
        if self.connect_error is not None:
            raise self.connect_error
        bulb = FakeBulb(address, self.connected_on)
        bulb.turn_on_error = self.turn_on_error
        self.bulbs.append(bulb)
        return bulb


@contextmanager
def zengge_bulbs(bulbs: FakeBulbs) -> Generator[None, None, None]:
    with patch("ledfx.devices.zengee.flux_led.WifiLedBulb", side_effect=bulbs.connect):
        yield


def zengge_device(lights: KnownLights | None = None) -> ZenggeDevice:
    config = ZenggeDevice.Config.model_validate(
        {"name": "bulb", "ip_address": "127.0.0.1"}
    )
    return ZenggeDevice(device_context(lights=lights), config)


async def test_zengge_connects_when_activated_off_the_loop() -> None:
    bulbs = FakeBulbs()
    with zengge_bulbs(bulbs):
        device = zengge_device()
        assert bulbs.bulbs == []
        device.activate()
        await settle(device)
        flush_and_wait(device, np.array([[10.0, 20.0, 30.0]]))
    assert [bulb.address for bulb in bulbs.bulbs] == ["127.0.0.1"]
    assert bulbs.connected_on != [threading.current_thread()]
    assert bulbs.bulbs[0].calls == ["on"]
    assert bulbs.bulbs[0].colors == [(10, 20, 30)]
    assert device.online
    await device.async_shutdown()


async def test_zengge_sends_a_frame_without_connecting() -> None:
    """A connect to a bulb that has gone takes flux_led 15 s, and a send
    holds the device's lock, which the event loop takes too."""
    bulbs = FakeBulbs()
    with zengge_bulbs(bulbs):
        device = zengge_device()
        device.activate()
        await settle(device)
        flush_and_wait(device, np.array([[10.0, 20.0, 30.0]]))
        assert bulbs.bulbs[0].colors == [(10, 20, 30)]
        assert threading.current_thread() not in bulbs.connected_on
        await device.async_shutdown()


def with_checksum(message: bytes) -> bytes:
    return message + bytes([sum(message) & 0xFF])


class LoopbackBulb:
    """A bulb for the real flux_led: it answers what it is asked, until it
    loses its power. It then takes no more bytes, and says nothing."""

    def __init__(self) -> None:
        self.has_power = asyncio.Event()
        self.has_power.set()
        self.messages: list[bytes] = []

    async def serve(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            await self._answer(reader, writer)
        except ConnectionError:
            pass
        finally:
            writer.close()

    async def _answer(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        while message := await reader.read(64):
            if not self.has_power.is_set():
                await self.has_power.wait()
                return
            self.messages.append(message)
            if message[0] == 0x81:  # what state are you in?
                state = bytes([0x81, 0x35, 0x23, 0x61, 1, 0x10, 1, 2, 3, 0, 6, 0, 0x0F])
                writer.write(with_checksum(state))
            elif message[0] == 0x71:  # turn on, or off
                writer.write(with_checksum(bytes([0x0F, 0x71, message[1]])))


async def test_a_bulb_is_not_asked_to_store_the_color_of_a_frame() -> None:
    bulb = LoopbackBulb()
    server = await asyncio.start_server(bulb.serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    connect = partial(flux_led.WifiLedBulb, port=port)
    with patch("ledfx.devices.zengee.flux_led.WifiLedBulb", connect):
        device = zengge_device()
        device.activate()
        await settle(device)
        flush_and_wait(device, np.array([[10.0, 20.0, 30.0]]))
        # 0x41 shows a color, 0x31 also stores it. Then red, green, blue, two
        # whites, 0xF0 for the colors alone, and the end.
        show_color = with_checksum(bytes([0x41, 10, 20, 30, 0, 0, 0xF0, 0x0F]))
        await until(lambda: show_color in bulb.messages)
        await device.async_shutdown()
    server.close()
    assert not [message for message in bulb.messages if message[0] == 0x31]


async def test_a_bulb_that_loses_its_power_holds_a_frame_up_only_briefly() -> None:
    """Its socket's buffer fills, and a frame then waits. The device's lock
    is held meanwhile, which the event loop takes too."""
    bulb = LoopbackBulb()
    # limit: how much it reads ahead of being asked to.
    server = await asyncio.start_server(bulb.serve, "127.0.0.1", 0, limit=64)
    port = server.sockets[0].getsockname()[1]
    connect = partial(flux_led.WifiLedBulb, port=port)
    with patch("ledfx.devices.zengee.flux_led.WifiLedBulb", connect):
        device = zengge_device()
        device.activate()
        await settle(device)
        output = device._supervisor.output
        assert output is not None and output.bulb._socket is not None
        # Small, so that the test needs few frames to fill it.
        output.bulb._socket.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
        bulb.has_power.clear()

        def longest_frame() -> float:
            longest = 0.0
            while device._supervisor.output is output:
                began = time.monotonic()
                flush_and_wait(device, np.array([[10.0, 20.0, 30.0]]))
                longest = max(longest, time.monotonic() - began)
            return longest

        waited = await asyncio.to_thread(longest_frame)
        bulb.has_power.set()
        await device.async_shutdown()
    server.close()
    assert waited < 2


async def test_zengge_turns_the_bulb_off_when_it_stops() -> None:
    bulbs = FakeBulbs()
    with zengge_bulbs(bulbs):
        device = zengge_device()
        device.activate()
        await settle(device)
        device.deactivate()
        await settle(device)
        flush_and_wait(device, np.array([[10.0, 20.0, 30.0]]))
    assert bulbs.bulbs[0].calls == ["on", "off", "close"]
    assert bulbs.bulbs[0].colors == []


async def test_zengge_a_new_address_turns_the_old_bulb_off_then_connects() -> None:
    bulbs = FakeBulbs()
    with zengge_bulbs(bulbs):
        device = zengge_device()
        device.activate()
        await settle(device)
        device.update_config({"ip_address": "127.0.0.2"})
        await settle(device)
    assert [bulb.address for bulb in bulbs.bulbs] == ["127.0.0.1", "127.0.0.2"]
    assert bulbs.bulbs[0].calls == ["on", "off", "close"]
    assert bulbs.bulbs[1].calls == ["on"]
    await device.async_shutdown()


async def test_zengge_leaves_the_bulb_at_an_address_on_that_it_has_left() -> None:
    """The bulb there is another device's by now, which may have lit it."""
    bulbs, lights = FakeBulbs(), ToldLights()
    with zengge_bulbs(bulbs):
        device = zengge_device(lights)
        device.activate()
        await settle(device)
        lights.device_has_left = True
        device.update_config({"ip_address": "127.0.0.2"})
        await settle(device)
    assert bulbs.bulbs[0].calls == ["on", "close"]
    assert bulbs.bulbs[1].calls == ["on"]
    await device.async_shutdown()


async def test_zengge_does_not_send_to_the_bulb_of_another_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_fast_retries(monkeypatch)
    bulbs, lights = FakeBulbs(), ToldLights()
    with zengge_bulbs(bulbs):
        device = zengge_device(lights)
        device.activate()
        await settle(device)
        device.leave_anothers_light()
        assert device.online  # it is its own
        lights.is_the_light_of_another = lights.device_has_left = True
        device.leave_anothers_light()
        assert device.online  # LedFx doesn't know which one its own is
        device.hardware_id = "dc4f22e6462e"
        device.leave_anothers_light()
        await until(lambda: bulbs.bulbs[0].calls == ["on", "close"])
        assert reason_offline(device) == (
            "The light of another device answers at this address."
        )
        await asyncio.sleep(0.2)
        assert len(bulbs.bulbs) == 1
        lights.is_the_light_of_another = False
        await until(lambda: len(bulbs.bulbs) == 2)
        await settle(device)
    await device.async_shutdown()


async def test_a_zengge_bulb_that_stops_answering_is_reconnected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_fast_retries(monkeypatch)
    bulbs = FakeBulbs()
    with zengge_bulbs(bulbs):
        device = zengge_device()
        device.activate()
        await settle(device)
        bulbs.bulbs[0].send_error = OSError("connection reset")
        flush_and_wait(device, np.array([[10.0, 20.0, 30.0]]))
        async with asyncio.timeout(2):
            while len(bulbs.bulbs) < 2:
                await asyncio.sleep(0.01)
        await settle(device)
        assert bulbs.bulbs[0].calls[-1] == "close"
        await device.async_shutdown()


async def test_an_unreachable_zengge_bulb_is_not_ready_not_a_bug(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bulbs = FakeBulbs()
    bulbs.connect_error = TimeoutError("timed out")
    with (
        zengge_bulbs(bulbs),
        caplog.at_level(logging.WARNING, logger="ledfx.devices"),
    ):
        device = zengge_device()
        device.activate()
        await settle(device)
    assert not device.online
    [warning] = caplog.records
    assert warning.levelno == logging.WARNING
    # Not ready, not a bug: no traceback.
    assert warning.exc_info is None
    await device.async_shutdown()


async def test_a_zengge_bulb_that_does_not_turn_on_is_closed() -> None:
    bulbs = FakeBulbs()
    bulbs.turn_on_error = OSError("connection reset")
    with zengge_bulbs(bulbs):
        device = zengge_device()
        device.activate()
        await settle(device)
    assert not device.online
    assert bulbs.bulbs[0].calls == ["close"]
    await device.async_shutdown()
