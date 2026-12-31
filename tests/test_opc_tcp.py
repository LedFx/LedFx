"""Open Pixel Control over TCP, to a small server on loopback: what arrives, and
whether the device tells the truth about a server that restarts, is missing or
stops reading."""

import asyncio
import socket
import struct
import threading
import time
from collections.abc import AsyncGenerator, Callable, Generator
from contextlib import asynccontextmanager, contextmanager
from ipaddress import IPv4Address

import numpy as np
import pytest

from ledfx.devices.open_pixel_control import (
    MOST_PIXELS_UDP,
    OpcTcpOutput,
    OpenPixelControl,
    connect_to_server,
)
from ledfx.devices.output_supervisor import OutputLost
from ledfx.messages import BadValue, message_in
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import (
    flush_and_wait,
    settle,
    udp_receiver,
    use_fast_retries,
)
from tests.test_utilities.ports import port_of_its_own
from tests.test_utilities.sentences import key_of
from tests.test_utilities.waiting import until

# Seconds between the frames of a stream.
FRAME_S = 0.005
# Seconds that flush may take, on a busy machine: less than SEND_TIMEOUT_S, which a
# send waits for a server that hangs.
AT_ONCE_S = 0.5
# Seconds until a test that waits for something fails.
WAIT_S = 20.0
# Why a device is offline once a connection was refused.
NO_ANSWER = "address_not_answering"
# Why it is offline once a send has timed out.
HANGS = "opc_server_stopped_reading"


def read_exactly(connection: socket.socket, count: int) -> bytes:
    data = b""
    while len(data) < count:
        more = connection.recv(count - len(data))
        if not more:
            raise ConnectionError("closed")
        data += more
    return data


class OpcServer:
    """Takes connections one after the other, and keeps each message: its channel
    and its bytes of color. It reads nothing while reads is clear."""

    def __init__(self, port: int, *, reads: bool = True) -> None:
        self.messages: list[tuple[int, bytes]] = []
        self.reads = threading.Event()
        if reads:
            self.reads.set()
        self._closing = False
        self._connection: socket.socket | None = None
        self._listener = socket.create_server(("127.0.0.1", port))
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._closing:
            self.reads.wait()
            try:
                self._connection, _ = self._listener.accept()
                while True:
                    self.reads.wait()
                    header = read_exactly(self._connection, 4)
                    channel, command, length = struct.unpack(">BBH", header)
                    assert command == 0
                    colors = read_exactly(self._connection, length)
                    self.messages.append((channel, colors))
            except OSError:
                continue

    def close(self) -> None:
        self._closing = True
        self.reads.set()
        # Again until the thread ends: it may just be taking a connection.
        while self._thread.is_alive():
            for open_socket in (self._listener, self._connection):
                if open_socket is None:
                    continue
                try:
                    # Wakes the thread, which closing alone doesn't on Linux.
                    open_socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                open_socket.close()
            self._thread.join(0.05)


@contextmanager
def opc_server(port: int, *, reads: bool = True) -> Generator[OpcServer, None, None]:
    server = OpcServer(port, reads=reads)
    try:
        yield server
    finally:
        server.close()


@asynccontextmanager
async def opc_device(
    port: int, **settings: object
) -> AsyncGenerator[OpenPixelControl, None]:
    """A device of two pixels, unless settings says otherwise, whose output is
    wanted."""
    device = OpenPixelControl(
        device_context(),
        OpenPixelControl.Config.model_validate(
            {
                "name": "Wall",
                "ip_address": "127.0.0.1",
                "pixel_count": 2,
                "port": port,
                **settings,
            }
        ),
    )
    try:
        device.activate()
        await settle(device)
        yield device
    finally:
        await device.async_shutdown()


def told(device: OpenPixelControl) -> str | None:
    """Which sentence says why the device is offline, or None while it is online."""
    return None if device.trouble is None else key_of(device.trouble.told)


async def stream(device: OpenPixelControl, seconds: float) -> list[bool]:
    """Send frames for seconds, and return whether the device was online after
    each. No flush may wait for the server."""
    online: list[bool] = []
    frame = np.full((device.pixel_count, 3), 7.0)
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        started = time.monotonic()
        device.flush(frame)
        assert time.monotonic() - started < AT_ONCE_S
        await asyncio.sleep(FRAME_S)
        online.append(device.online)
    return online


async def stream_until(device: OpenPixelControl, condition: Callable[[], bool]) -> None:
    """Send frames until condition is true: only a send finds a server gone."""
    async with asyncio.timeout(WAIT_S):
        while not condition():
            await stream(device, 0.05)


async def test_a_new_device_sends_its_frames_over_tcp() -> None:
    port = port_of_its_own()
    with opc_server(port) as server:
        async with opc_device(port, channel=5) as device:
            assert device.config.sync_mode == "TCP" and device.online
            flush_and_wait(device, np.array([[1, 2.9, 300], [-4, 5, 255]]))
            flush_and_wait(device, np.array([[9, 8, 7], [6, 5, 4]]))
            await until(lambda: len(server.messages) == 2)
        assert server.messages == [
            (5, bytes([1, 2, 255, 0, 5, 255])),
            (5, bytes([9, 8, 7, 6, 5, 4])),
        ]


async def test_the_most_pixels_a_message_can_hold_arrive() -> None:
    port = port_of_its_own()
    with opc_server(port) as server:
        async with opc_device(port, pixel_count=21845) as device:
            flush_and_wait(device, np.full((21845, 3), 9.0))
            await until(lambda: len(server.messages) == 1)
            assert server.messages == [(0, bytes([9]) * 65535)]


async def test_the_black_frame_arrives_before_the_connection_closes() -> None:
    port = port_of_its_own()
    with opc_server(port) as server:
        async with opc_device(port) as device:
            device.flush(np.full((2, 3), 9.0))
            device.flush(np.zeros((2, 3)))
            device.deactivate()
            await settle(device)
            await until(lambda: (0, bytes(6)) in server.messages)
            assert server.messages[-1] == (0, bytes(6))


@pytest.mark.parametrize("value", [float("nan"), float("inf")])
async def test_a_color_that_is_no_number_is_not_sent(value: float) -> None:
    port = port_of_its_own()
    with opc_server(port) as server:
        async with opc_device(port) as device:
            flush_and_wait(device, np.full((2, 3), value))
            flush_and_wait(device, np.ones((2, 3)))
            await until(lambda: len(server.messages) > 0)
            assert server.messages == [(0, bytes([1]) * 6)]


async def test_a_device_without_a_server_is_offline_until_there_is_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_fast_retries(monkeypatch)
    port = port_of_its_own()
    async with opc_device(port) as device:
        assert told(device) == NO_ANSWER
        with opc_server(port) as server:
            await until(lambda: device.online)
            flush_and_wait(device, np.ones((2, 3)))
            await until(lambda: len(server.messages) == 1)


async def test_a_server_that_restarts_gets_frames_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_fast_retries(monkeypatch)
    port = port_of_its_own()
    async with opc_device(port) as device:
        with opc_server(port):
            await until(lambda: device.online)
            assert all(await stream(device, 0.1))
        await stream_until(device, lambda: told(device) == NO_ANSWER)
        with opc_server(port) as server:
            await stream_until(device, lambda: device.online)
            await stream_until(device, lambda: len(server.messages) > 0)


async def test_a_server_that_stops_reading_is_offline_until_it_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The system still takes connections and data for a server that hangs, so
    # each new connection works for a while.
    use_fast_retries(monkeypatch)
    monkeypatch.setattr("ledfx.devices.open_pixel_control.READS_AGAIN_AFTER_S", 2.0)
    port = port_of_its_own()
    with opc_server(port) as server:
        async with opc_device(port, pixel_count=20000) as device:
            assert all(await stream(device, 0.2))
            server.reads.clear()
            await stream_until(device, lambda: not device.online)
            assert told(device) == HANGS
            assert not any(await stream(device, 4))
            server.reads.set()
            await stream_until(device, lambda: device.online)
            assert all(await stream(device, 0.5))


async def test_a_server_that_hung_and_was_started_again_is_online_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_fast_retries(monkeypatch)
    monkeypatch.setattr("ledfx.devices.open_pixel_control.READS_AGAIN_AFTER_S", 1000.0)
    port = port_of_its_own()
    async with opc_device(port, pixel_count=20000) as device:
        with opc_server(port, reads=False):
            await until(lambda: device.online)
            await stream_until(device, lambda: told(device) == HANGS)
        # Nobody listens: no connection can be to the server that hung.
        await stream_until(device, lambda: told(device) == NO_ANSWER)
        with opc_server(port):
            await stream_until(device, lambda: device.online)


def test_nothing_goes_out_on_a_connection_after_a_send_timed_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The sender thread can hold one more frame. Part of a message may have gone out,
    # and a frame that the system still took would look like a server that reads.
    monkeypatch.setattr("ledfx.devices.open_pixel_control.SEND_TIMEOUT_S", 0.2)
    monkeypatch.setattr("ledfx.devices.open_pixel_control.READS_AGAIN_AFTER_S", 0.0)
    port = port_of_its_own()
    frame = np.ones((20000, 3))
    with opc_server(port, reads=False) as server:
        address = IPv4Address("127.0.0.1")
        connection = connect_to_server(address, port, len(frame))
        output = OpcTcpOutput(connection, address, 0, stopped_reading=False)
        with pytest.raises(OutputLost):
            for _ in range(1000):
                output.send(frame)
        server.reads.set()
        with pytest.raises(OutputLost):
            output.send(frame)
        assert output.stopped_reading


async def test_a_change_of_sync_mode_opens_the_other_output() -> None:
    port = port_of_its_own()
    with opc_server(port) as server, udp_receiver(port) as receiver:
        async with opc_device(port, sync_mode="UDP") as device:
            flush_and_wait(device, np.ones((2, 3)))
            assert receiver.recv(2048) == bytes([0, 0, 0, 6, 1, 1, 1, 1, 1, 1])
            device.update_config({"sync_mode": "TCP"})
            await settle(device)
            flush_and_wait(device, np.full((2, 3), 2.0))
            await until(lambda: len(server.messages) == 1)
            assert server.messages == [(0, bytes([2]) * 6)]


async def test_only_udp_has_to_fit_one_packet() -> None:
    port = port_of_its_own()
    with opc_server(port):
        async with opc_device(port, pixel_count=21845) as device:
            for change, most in (
                ({"sync_mode": "UDP"}, MOST_PIXELS_UDP),
                ({"pixel_count": 21846}, 21845),
            ):
                with pytest.raises(BadValue) as refused:
                    device.update_config(change)
                message = message_in(refused.value.told)
                assert message is not None and message.values == {"most": most}
            assert device.config.sync_mode == "TCP" and device.online
