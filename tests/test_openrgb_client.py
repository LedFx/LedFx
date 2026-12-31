"""Listing the devices of an OpenRGB server, also of one that breaks off its
answer: it must not hold a thread of LedFx, or LedFx can't exit."""

import asyncio
import contextlib
import inspect
import logging
import select
import socket
import struct
import threading
import time
import tracemalloc
from collections.abc import Callable, Iterator

import numpy as np
import pytest
from openrgb import OpenRGBClient
from openrgb.orgb import Device
from openrgb.utils import (
    ControllerData,
    DeviceType,
    LEDData,
    MetaData,
    ModeColors,
    ModeData,
    ModeFlags,
    OpenRGBDisconnected,
    PacketType,
    RGBColor,
)

from ledfx import openrgb_client, openrgb_discovery
from ledfx.api.find_openrgb import _describe_devices
from ledfx.devices.openrgb import WRITE_TIMEOUT_S, connect_to_server
from ledfx.devices.output_supervisor import OutputLost, OutputNotReady
from ledfx.openrgb_discovery import devices_of_server, find_openrgb_devices
from ledfx.openrgb_identity import Wanted
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.sentences import key_of

# What the server does once it is asked for its first device.
BreakOff = Callable[[socket.socket], None]


def packet(
    kind: PacketType, body: bytes, announced: int | None = None, device: int = 0
) -> bytes:
    size = len(body) if announced is None else announced
    return struct.pack("4sIII", b"ORGB", device, kind, size) + body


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


def claim_a_great_many_devices(connection: socket.socket) -> None:
    connection.sendall(
        packet(PacketType.REQUEST_CONTROLLER_COUNT, struct.pack("I", 2**32 - 1))
    )


def answer_nonsense(connection: socket.socket) -> None:
    connection.sendall(packet(PacketType.REQUEST_CONTROLLER_DATA, bytes(5)))


def say_nothing(connection: socket.socket) -> None:
    pass


def announce_changes_without_end(connection: socket.socket) -> None:
    """In packets that have a header only."""
    try:
        while True:
            connection.sendall(packet(PacketType.DEVICE_LIST_UPDATED, b""))
            time.sleep(0.05)
    except OSError:
        pass  # LedFx left


def close_before_the_answer(connection: socket.socket) -> None:
    connection.shutdown(socket.SHUT_RDWR)


BREAK_OFFS = [
    close_before_the_answer,
    close_in_the_answer,
    say_nothing,
    fall_silent_in_the_answer,
    answer_a_byte_at_a_time,
    announce_changes_without_end,
    claim_a_great_many_devices,
    answer_nonsense,
]


def keyboard(protocol: int, name: str = "Keyboard") -> bytes:
    """What a server says of a device with 3 LEDs and a direct mode."""
    direct = ModeData(
        id=0,
        name="Direct",
        value=0,
        flags=ModeFlags.HAS_PER_LED_COLOR,
        speed_min=None,
        speed_max=None,
        brightness_min=None,
        brightness_max=None,
        colors_min=None,
        colors_max=None,
        speed=None,
        brightness=None,
        direction=None,
        color_mode=ModeColors.PER_LED,
        colors=None,
    )
    return ControllerData(
        name=name,
        metadata=MetaData("vendor", "", "1", "", ""),
        device_type=DeviceType.KEYBOARD,
        leds=[LEDData("key", 0)] * 3,
        zones=[],
        modes=[direct],
        colors=[RGBColor(0, 0, 0)] * 3,
        active_mode=0,
    ).pack(protocol)


class Server:
    """An OpenRGB server with a device for each of descriptions, by default one
    keyboard. It speaks protocol, or, when that is 0, does not answer the
    question which one it speaks. answers_about: the number of the device that
    each answer is about, whichever was asked for."""

    def __init__(
        self,
        protocol: int = 3,
        break_off: BreakOff | None = None,
        when_asked: PacketType = PacketType.REQUEST_CONTROLLER_DATA,
        descriptions: list[bytes] | None = None,
        answers_about: int | None = None,
    ) -> None:
        self.client_left = threading.Event()
        self.client_names: list[bytes] = []
        self._protocol = protocol
        self._break_off = break_off
        self._when_asked = when_asked
        self._descriptions = descriptions or [keyboard(protocol)]
        self._answers_about = answers_about
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.port: int = self._listener.getsockname()[1]
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self) -> None:
        self._listener.close()

    def _run(self) -> None:
        # So a client ends that leaves without reading all it got.
        with contextlib.suppress(ConnectionResetError):
            self._serve()

    def _serve(self) -> None:
        connection, _ = self._listener.accept()
        self.connection = connection
        with connection, connection.makefile("rb") as requests:
            while header := requests.read(16):
                device, kind, size = struct.unpack("4xIII", header)
                body = requests.read(size)
                if kind == self._when_asked and self._break_off:
                    self._break_off(connection)
                    # Until the client leaves, or at once if this end is
                    # shut down. Windows raises where Linux reads the end.
                    with contextlib.suppress(OSError):
                        requests.read()
                    break
                answer = self._answer(kind, device, body)
                if answer is not None:
                    if self._answers_about is not None:
                        device = self._answers_about
                    connection.sendall(packet(kind, answer, device=device))
        self.client_left.set()

    def _answer(self, kind: PacketType, device: int, body: bytes) -> bytes | None:
        if kind == PacketType.SET_CLIENT_NAME:
            self.client_names.append(body)
        elif kind == PacketType.REQUEST_PROTOCOL_VERSION and self._protocol:
            return struct.pack("I", self._protocol)
        elif kind == PacketType.REQUEST_CONTROLLER_COUNT:
            return struct.pack("I", len(self._descriptions))
        elif kind == PacketType.REQUEST_CONTROLLER_DATA:
            return self._descriptions[device]
        elif kind == PacketType.REQUEST_PROFILE_LIST:
            return struct.pack("IH", 6, 0)
        return None


@pytest.fixture
def server(request: pytest.FixtureRequest) -> Iterator[Server]:
    """A server that speaks the protocol version of the parameter."""
    server = Server(protocol=request.param)
    yield server
    server.stop()


@pytest.fixture
def server_that(request: pytest.FixtureRequest) -> Iterator[int]:
    """The port of a server that breaks off as the parameter does."""
    server = Server(break_off=request.param)
    yield server.port
    server.stop()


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
    thread.join(10)
    assert not thread.is_alive(), "it is still waiting for the server"
    return errors[0] if errors else None


# EndingOpenRGBClient replaces this, but for the class of self.comms.
LIBRARY_INIT = """\
        self.device_num = 0
        self.devices: list[Device] = []
        self.profiles: list[utils.Profile] = []
        self.plugins: list[ORGBPlugin] = []
        self.plugin_list_unanswered = False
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


@pytest.mark.parametrize("server", [0], indirect=True)
def test_the_librarys_own_shorter_timeouts_still_apply(server: Server) -> None:
    """It waits a second to hear which protocol the server speaks."""
    error = error_of(lambda: _describe_devices("127.0.0.1", server.port))
    assert isinstance(error, OSError)


@pytest.mark.parametrize("server", [3], indirect=True)
def test_a_server_that_answers_lists_its_devices(server: Server) -> None:
    listed: list[dict[str, str | int]] = []
    error = error_of(lambda: listed.extend(_describe_devices("127.0.0.1", server.port)))
    assert error is None
    assert listed == [
        {"name": "Keyboard", "type": DeviceType.KEYBOARD, "id": 0, "leds": 3}
    ]


@pytest.mark.parametrize("server", [3], indirect=True)
def test_an_openrgb_device_connects_under_its_name_and_without_delay(
    server: Server,
) -> None:
    output = connect_to_server("127.0.0.1", server.port, "pad", Wanted(0, None, "", 0))
    sock = output.client.comms.sock
    assert sock is not None
    no_delay = sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY)
    output.close()
    assert no_delay
    assert server.client_names == [b"pad\0"]


@pytest.mark.parametrize("server", [3], indirect=True)
def test_a_changed_list_ends_the_output(server: Server) -> None:
    """Before a frame goes to a number that another device can have now."""
    output = connect_to_server("127.0.0.1", server.port, "pad", Wanted(0, None, "", 0))
    frame = np.zeros((3, 3))
    try:
        for _ in range(3):
            output.send(frame)
        server.connection.sendall(packet(PacketType.DEVICE_LIST_UPDATED, b""))
        sock = output.client.comms.sock
        assert isinstance(sock, socket.socket)
        assert select.select([sock], [], [], 5)[0]
        with pytest.raises(OutputLost) as lost:
            output.send(frame)
        assert key_of(lost.value.told) == "openrgb_list_changed"
        assert sock.gettimeout() == WRITE_TIMEOUT_S
    finally:
        output.close()


@pytest.fixture
def short_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(openrgb_client, "ANSWER_TIMEOUT_S", 0.5)


@pytest.mark.parametrize(
    "break_off",
    [
        say_nothing,
        fall_silent_in_the_answer,
        answer_a_byte_at_a_time,
        announce_changes_without_end,
    ],
)
async def test_a_cancelled_search_leaves_a_silent_server(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    break_off: BreakOff,
) -> None:
    """At once, not after the 15 seconds the server has to answer."""
    was_asked = threading.Event()
    thread_ended = threading.Event()

    def watched(address: str, port: int, stop: threading.Event) -> list[Device]:
        try:
            return devices_of_server(address, port, stop)
        finally:
            thread_ended.set()

    monkeypatch.setattr(openrgb_discovery, "devices_of_server", watched)

    def asked(connection: socket.socket) -> None:
        was_asked.set()
        break_off(connection)

    server = Server(break_off=asked)
    search = asyncio.create_task(
        find_openrgb_devices(fake_ledfx(), "127.0.0.1", server.port, [])
    )
    try:
        while not was_asked.is_set():
            await asyncio.sleep(0.01)
        cancelled_at = time.monotonic()
        search.cancel()
        with pytest.raises(asyncio.CancelledError):
            await search
        assert thread_ended.is_set()
        assert time.monotonic() - cancelled_at < 5
        assert await asyncio.to_thread(server.client_left.wait, 5)
        assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    finally:
        server.stop()


@pytest.mark.usefixtures("short_wait")
@pytest.mark.parametrize("server_that", BREAK_OFFS, indirect=True)
def test_find_openrgb_gives_up(server_that: int) -> None:
    error = error_of(lambda: _describe_devices("127.0.0.1", server_that))
    assert isinstance(error, OSError)


@pytest.mark.usefixtures("short_wait")
@pytest.mark.parametrize("server_that", BREAK_OFFS, indirect=True)
def test_an_openrgb_device_gives_up_and_is_retried(server_that: int) -> None:
    error = error_of(
        lambda: connect_to_server(
            "127.0.0.1", server_that, "pad", Wanted(0, None, "", 0)
        )
    )
    assert isinstance(error, OutputNotReady)


@pytest.mark.parametrize(
    ("break_off", "when_asked"),
    [
        (close_before_the_answer, PacketType.REQUEST_CONTROLLER_COUNT),
        (close_before_the_answer, PacketType.REQUEST_CONTROLLER_DATA),
        (close_in_the_answer, PacketType.REQUEST_CONTROLLER_DATA),
    ],
)
def test_a_closed_connection_is_noticed_at_once(
    break_off: BreakOff, when_asked: PacketType
) -> None:
    """Long before the time is up."""
    server = Server(break_off=break_off, when_asked=when_asked)
    error = error_of(lambda: _describe_devices("127.0.0.1", server.port))
    server.stop()
    assert isinstance(error, OSError)


def drip(connection: socket.socket) -> None:
    try:
        while True:
            connection.sendall(b"x")
            time.sleep(0.05)
    except OSError:
        pass  # LedFx left


def greet_as_ssh(connection: socket.socket) -> None:
    connection.sendall(b"SSH-2.0-OpenSSH_9.9\r\n")


def refuse_as_a_web_server(connection: socket.socket) -> None:
    connection.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")


@pytest.mark.parametrize("answer", [greet_as_ssh, refuse_as_a_web_server, drip])
def test_a_server_that_is_no_openrgb_server_is_left_at_once(answer: BreakOff) -> None:
    """A search with the wrong port, say. The library waits 10 seconds more."""
    listener = socket.create_server(("127.0.0.1", 0))

    def serve() -> None:
        connection, _ = listener.accept()
        with connection:
            answer(connection)
            connection.settimeout(30)
            try:
                while connection.recv(1024):
                    pass  # until the client leaves
            except OSError:
                pass

    threading.Thread(target=serve, daemon=True).start()
    port: int = listener.getsockname()[1]
    started = time.monotonic()
    error = error_of(lambda: devices_of_server("127.0.0.1", port))
    took = time.monotonic() - started
    listener.close()
    assert isinstance(error, OpenRGBDisconnected)
    assert took < 5


def announce_a_gigabyte(connection: socket.socket) -> None:
    connection.sendall(packet(PacketType.REQUEST_CONTROLLER_DATA, b"abc", 2**30))
    connection.shutdown(socket.SHUT_RDWR)


@pytest.mark.parametrize("server_that", [announce_a_gigabyte], indirect=True)
def test_memory_is_taken_for_what_arrives_not_for_what_is_announced(
    server_that: int,
) -> None:
    tracemalloc.start()
    try:
        error = error_of(lambda: _describe_devices("127.0.0.1", server_that))
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert isinstance(error, OSError)
    assert peak < 2**24


@pytest.mark.parametrize(
    ("break_off", "answers_about"),
    [(answer_nonsense, None), (claim_a_great_many_devices, None), (None, 5)],
    ids=["nonsense", "too many devices", "about another device"],
)
def test_the_connection_to_a_server_that_answers_wrongly_is_closed(
    break_off: BreakOff | None, answers_about: int | None
) -> None:
    server = Server(break_off=break_off, answers_about=answers_about)
    error = error_of(
        lambda: connect_to_server(
            "127.0.0.1", server.port, "pad", Wanted(0, None, "", 0)
        )
    )
    # The error keeps the client from being garbage-collected here.
    left = server.client_left.wait(10)
    server.stop()
    assert isinstance(error, OutputNotReady)
    assert left


@pytest.fixture
def server_with_a_name_that_is_not_utf8() -> Iterator[Server]:
    """Its first device is fine, and so is its third."""
    odd = keyboard(3, "XX").replace(b"XX", b"K\xfc")
    server = Server(descriptions=[keyboard(3, "First"), odd, keyboard(3, "Third")])
    yield server
    server.stop()


def test_a_device_that_cannot_be_read_does_not_cost_the_others(
    server_with_a_name_that_is_not_utf8: Server,
) -> None:
    port = server_with_a_name_that_is_not_utf8.port
    found = [
        (device.id, device.name) for device in devices_of_server("127.0.0.1", port)
    ]
    assert found == [(0, "First"), (2, "Third")]


def test_a_device_that_cannot_be_read_is_retried(
    server_with_a_name_that_is_not_utf8: Server,
) -> None:
    server = server_with_a_name_that_is_not_utf8
    with pytest.raises(OutputNotReady) as refused:
        connect_to_server("127.0.0.1", server.port, "pad", Wanted(1, None, "", 0))
    assert key_of(refused.value.told) == "openrgb_device_not_readable"
    assert server.client_left.wait(10)
