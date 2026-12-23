"""An OpenRGB device connects to the OpenRGB server off the event loop,
streams to its device in direct mode, and disconnects when it stops."""

import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from unittest.mock import patch

import numpy as np
from ledfx_senders.encoders import encode_openrgb

from ledfx.devices.openrgb import OpenRGB
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import flush_and_wait, settle
from tests.test_utilities.fake_openrgb import About

# How long a send to a stalled server blocks when it has no timeout. Far longer
# than its timeout, so that a slow machine is not taken for a missing timeout.
STALL_S = 30.0


class FakeMode:
    def __init__(self, name: str) -> None:
        self.name = name


class FakeSocket:
    """The server connection: records what is sent, or fails."""

    def __init__(self) -> None:
        self.received = bytearray()
        self.failure: OSError | None = None
        # The send timeout, as socket.settimeout sets it: None blocks.
        self.timeout: float | None = None
        # A server that stopped reading: a send waits out its timeout.
        self.stalled = False
        self.send_started = threading.Event()

        # The server has sent something that nobody asked for.
        self.has_news = False

    def has_something_to_say(self) -> bool:
        return self.has_news

    def settimeout(self, timeout: float | None) -> None:
        self.timeout = timeout

    def sendall(self, data: bytes) -> None:
        self.send_started.set()
        if self.stalled:
            # Without a timeout a real send blocks until the server reads;
            # here, for at most STALL_S, so a failing test ends.
            time.sleep(STALL_S if self.timeout is None else self.timeout)
            raise TimeoutError("timed out")
        if self.failure is not None:
            raise self.failure
        self.received.extend(data)


class FakeComms:
    def __init__(self, sock: FakeSocket) -> None:
        self.sock = sock


@dataclass
class FakeLED:
    id: int  # its number on the device, not in its zone


@dataclass
class FakeZone:
    id: int
    name: str
    leds: list[FakeLED]


class FakeRGBDevice:
    """zones: the name and the LED count of each."""

    def __init__(
        self,
        device_id: int,
        modes: list[str],
        sock: FakeSocket,
        zones: list[tuple[str, int]],
    ) -> None:
        self.id = device_id
        self.name = "Fake keyboard"
        self.metadata = About()
        self.modes = [FakeMode(mode) for mode in modes]
        self.comms = FakeComms(sock)
        self.leds: list[FakeLED] = []
        self.zones: list[FakeZone] = []
        for name, led_count in zones:
            first = len(self.leds)
            leds = [FakeLED(first + number) for number in range(led_count)]
            self.leds += leds
            self.zones.append(FakeZone(len(self.zones), name, leds))


class FakeClient:
    """An OpenRGBClient connected to the fake server."""

    def __init__(self, devices: list[FakeRGBDevice]) -> None:
        self.devices = devices
        self.comms = devices[0].comms
        self.disconnected = False

    def disconnect(self) -> None:
        self.disconnected = True


class FakeOpenRGBServer:
    """Stands in for OpenRGBClient: an OpenRGB server with one device,
    which records each client it is asked for and on which thread."""

    def __init__(self, modes: list[str]) -> None:
        self.sock = FakeSocket()
        self.modes = modes
        self.zones = [("Keys", 2)]
        self.clients: list[FakeClient] = []
        self.connections: list[tuple[str, int]] = []
        self.connected_on: list[threading.Thread] = []
        self.refusing = False

    def connect(
        self, address: str, port: int, name: str, protocol_version: int
    ) -> FakeClient:
        self.connected_on.append(threading.current_thread())
        if self.refusing:
            raise ConnectionRefusedError("OpenRGB is not running")
        self.connections.append((address, port))
        client = FakeClient([FakeRGBDevice(0, self.modes, self.sock, self.zones)])
        self.clients.append(client)
        return client


@contextmanager
def openrgb_server(server: FakeOpenRGBServer) -> Generator[None, None, None]:
    with patch("ledfx.devices.openrgb.EndingOpenRGBClient", side_effect=server.connect):
        yield


def openrgb_device() -> OpenRGB:
    config = OpenRGB.Config.model_validate(
        {"name": "keyboard", "ip_address": "127.0.0.1", "pixel_count": 2}
    )
    return OpenRGB(device_context(), config)


async def test_openrgb_connects_off_the_loop_and_streams_in_direct_mode() -> None:
    server = FakeOpenRGBServer(["Static", "Direct"])
    device = openrgb_device()
    frame = np.array([[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]])
    with openrgb_server(server):
        device.activate()
        await settle(device)
        flush_and_wait(device, frame)
    assert server.connections == [("127.0.0.1", 6742)]
    assert server.connected_on != [threading.current_thread()]
    assert device.online
    assert server.sock.received == encode_openrgb(frame, 0)
    await device.async_shutdown()


async def test_openrgb_disconnects_when_it_stops() -> None:
    server = FakeOpenRGBServer(["Direct"])
    device = openrgb_device()
    with openrgb_server(server):
        device.activate()
        await settle(device)
        device.deactivate()
        await settle(device)
        flush_and_wait(device, np.ones((2, 3)))
    assert [client.disconnected for client in server.clients] == [True]
    assert server.sock.received == b""


async def test_openrgb_without_direct_mode_stays_offline_and_disconnects() -> None:
    server = FakeOpenRGBServer(["Static"])
    device = openrgb_device()
    with openrgb_server(server):
        device.activate()
        await settle(device)
        flush_and_wait(device, np.ones((2, 3)))
    assert not device.online
    assert device.is_active()
    assert [client.disconnected for client in server.clients] == [True]
    assert server.sock.received == b""
    await device.async_shutdown()


async def test_openrgb_a_refused_connection_leaves_it_offline() -> None:
    server = FakeOpenRGBServer(["Direct"])
    server.refusing = True
    device = openrgb_device()
    with openrgb_server(server):
        device.activate()
        await settle(device)
    assert not device.online
    assert device.is_active()
    await device.async_shutdown()


async def test_openrgb_a_broken_connection_takes_it_offline() -> None:
    server = FakeOpenRGBServer(["Direct"])
    device = openrgb_device()
    with openrgb_server(server):
        device.activate()
        await settle(device)
        server.sock.failure = BrokenPipeError("server closed")
        flush_and_wait(device, np.ones((2, 3)))
        await settle(device)
    assert not device.online
    assert device.is_active()
    assert server.clients[0].disconnected
    await device.async_shutdown()


async def test_openrgb_a_new_device_id_reconnects() -> None:
    server = FakeOpenRGBServer(["Direct"])
    device = openrgb_device()
    with openrgb_server(server):
        device.activate()
        await settle(device)
        device.update_config({"openrgb_id": 0, "port": 6743})
        await settle(device)
    assert server.connections == [("127.0.0.1", 6742), ("127.0.0.1", 6743)]
    assert server.clients[0].disconnected
    assert device.online
    await device.async_shutdown()


async def test_openrgb_a_server_that_stops_reading_does_not_hold_up_a_config_edit() -> (
    None
):
    server = FakeOpenRGBServer(["Direct"])
    device = openrgb_device()
    with openrgb_server(server):
        device.activate()
        await settle(device)
        server.sock.stalled = True
        # The render thread's send, which holds the device lock.
        render = threading.Thread(
            target=device.flush, args=(np.zeros((2, 3), dtype=np.uint8),)
        )
        render.start()
        assert server.sock.send_started.wait(10)
        started = time.monotonic()
        device.update_config({"refresh_rate": 30})
        waited = time.monotonic() - started
        render.join()
        assert waited < STALL_S / 3, (
            f"the config edit waited {waited:.1f} s for the send"
        )
        await device.async_shutdown()
