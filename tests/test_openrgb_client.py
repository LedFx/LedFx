"""An OpenRGB server that breaks off its answer must not hold a thread of LedFx:
one held for good keeps LedFx from exiting."""

import inspect
import socket
import struct
import threading
import time
from collections.abc import Callable, Iterator

import pytest
from openrgb import OpenRGBClient
from openrgb.utils import PacketType

from ledfx import openrgb_client
from ledfx.api.find_openrgb import _list_devices
from ledfx.devices.openrgb import connect_to_server
from ledfx.devices.output_supervisor import OutputNotReady

# What the server does once it is asked for its first device.
BreakOff = Callable[[socket.socket], None]


def packet(kind: PacketType, body: bytes, announced: int | None = None) -> bytes:
    size = len(body) if announced is None else announced
    return struct.pack("4sIII", b"ORGB", 0, kind, size) + body


def close_in_the_answer(connection: socket.socket) -> None:
    connection.sendall(packet(PacketType.REQUEST_CONTROLLER_DATA, b"abc", 5000))
    connection.shutdown(socket.SHUT_RDWR)


def fall_silent_in_the_answer(connection: socket.socket) -> None:
    connection.sendall(packet(PacketType.REQUEST_CONTROLLER_DATA, b"abc", 5000))


def answer_a_byte_at_a_time(connection: socket.socket) -> None:
    connection.sendall(packet(PacketType.REQUEST_CONTROLLER_DATA, b"", 5000))
    try:
        while True:
            connection.sendall(b"x")
            time.sleep(0.05)
    except OSError:
        pass  # LedFx left


BREAK_OFFS = [close_in_the_answer, fall_silent_in_the_answer, answer_a_byte_at_a_time]


def claim_a_great_many_devices(connection: socket.socket) -> None:
    connection.sendall(
        packet(PacketType.REQUEST_CONTROLLER_COUNT, struct.pack("I", 2**32 - 1))
    )


BREAK_OFFS.append(claim_a_great_many_devices)


@pytest.fixture
def server_that(request: pytest.FixtureRequest) -> Iterator[int]:
    """The port of an OpenRGB server with one device, which breaks off as the
    parameter does."""
    break_off: BreakOff = request.param
    test_over = threading.Event()
    listener = socket.create_server(("127.0.0.1", 0))

    def serve() -> None:
        connection, _ = listener.accept()
        with connection, connection.makefile("rb") as requests:
            while header := requests.read(16):
                kind, size = struct.unpack("8xII", header)
                requests.read(size)
                if kind == PacketType.REQUEST_PROTOCOL_VERSION:
                    connection.sendall(packet(kind, struct.pack("I", 3)))
                elif kind == PacketType.REQUEST_CONTROLLER_COUNT:
                    connection.sendall(packet(kind, struct.pack("I", 1)))
                elif kind == PacketType.REQUEST_CONTROLLER_DATA:
                    break_off(connection)
                    test_over.wait(30)
                    return

    threading.Thread(target=serve, daemon=True).start()
    yield listener.getsockname()[1]
    test_over.set()
    listener.close()


def error_of(call: Callable[[], object]) -> BaseException | None:
    """What call raises. Run in a daemon thread, so that one that never ends
    fails its test and does not stop pytest."""
    errors: list[BaseException] = []

    def run() -> None:
        try:
            call()
        except BaseException as error:  # noqa: BLE001 - handed to the test
            errors.append(error)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(5)
    assert not thread.is_alive(), "it is still waiting for the server"
    return errors[0] if errors else None


# EndingOpenRGBClient replaces this, but for the class of self.comms.
LIBRARY_INIT = """\
        self.device_num = 0
        self.devices: list[Device] = []
        self.profiles: list[utils.Profile] = []
        self.plugins: list[ORGBPlugin] = []
        self.comms = NetworkClient(
            self._callback, address, port, name, protocol_version)
        self.address = address
        self.port = port
        self.name = name
        self.update()
"""


def test_the_librarys_init_is_the_one_that_was_copied() -> None:
    """If this fails, an update of openrgb-python changed OpenRGBClient's
    __init__: change EndingOpenRGBClient's in the same way, then this text."""
    source = inspect.getsource(OpenRGBClient.__init__)
    _, _, body = source.rpartition("'''\n")  # after the docstring
    assert body == LIBRARY_INIT


@pytest.fixture(autouse=True)
def short_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(openrgb_client, "ANSWER_TIMEOUT_S", 0.5)


@pytest.mark.parametrize("server_that", BREAK_OFFS, indirect=True)
def test_find_openrgb_gives_up(server_that: int) -> None:
    error = error_of(lambda: _list_devices("127.0.0.1", server_that))
    assert isinstance(error, OSError)


@pytest.mark.parametrize("server_that", BREAK_OFFS, indirect=True)
def test_an_openrgb_device_gives_up_and_is_retried(server_that: int) -> None:
    error = error_of(lambda: connect_to_server("127.0.0.1", server_that, "pad", 0))
    assert isinstance(error, OutputNotReady)
