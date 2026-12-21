"""A Twinkly output closes the UDP socket of its frames, however its
return to the device's own effects goes, and leaves other Twinklys theirs."""

import json
import socket
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import pytest
import requests
import xled
from ledfx_senders.encoders import RGBGather
from numpy.typing import NDArray
from typing_extensions import override

from ledfx.devices.context import DeviceContext
from ledfx.devices.twinkly_squares import (
    TwinklyOutput,
    TwinklySquaresDevice,
    controller,
    read_led_coordinates,
    start_real_time,
)
from ledfx.events import DeviceGeometryChangedEvent
from tests.test_utilities.device_context import device_context, device_context_parts
from tests.test_utilities.device_output import settle


class FakeUDPClient:
    """Stands in for a FrameSocket: records the sends and whether it was
    closed."""

    def __init__(self, clients: "FakeUDPClients") -> None:
        self.clients = clients
        self.sent: list[bytes] = []
        self.closed = False

    def send(self, message: bytes) -> int:
        if self.clients.send_error is not None:
            raise self.clients.send_error
        self.sent.append(bytes(message))
        return len(message)

    def close(self) -> None:
        self.closed = True


class FakeUDPClients:
    """Makes FakeUDPClients in place of FrameSockets, and keeps them."""

    def __init__(self) -> None:
        self.made: list[FakeUDPClient] = []
        # Raised by every send from now on, if set.
        self.send_error: OSError | None = None

    def make(self, destination: str) -> FakeUDPClient:
        client = FakeUDPClient(self)
        self.made.append(client)
        return client


@pytest.fixture
def frame_sockets(monkeypatch: pytest.MonkeyPatch) -> FakeUDPClients:
    """Fake UDP sockets for the frames, for a controller that logs in."""
    clients = FakeUDPClients()
    monkeypatch.setattr("ledfx.devices.twinkly_squares.FrameSocket", clients.make)
    return clients


@pytest.fixture
def udp_clients(
    monkeypatch: pytest.MonkeyPatch, frame_sockets: FakeUDPClients
) -> FakeUDPClients:
    # A logged-in session's token, without the login request.
    monkeypatch.setattr(
        "xled.auth.BaseUrlChallengeResponseAuthSession.access_token", "AAAAAAAAAAA="
    )
    return frame_sockets


def refuse_movie_mode(mode: str) -> None:
    raise requests.ConnectionError("the device did not answer")


def twinkly_output() -> TwinklyOutput:
    ctrl = controller("127.0.0.1")
    gather = RGBGather((0, 1, 2, 3))
    return TwinklyOutput(ctrl, gather)


def test_closing_lets_go_of_the_frame_socket_even_if_movie_mode_fails(
    monkeypatch: pytest.MonkeyPatch, udp_clients: FakeUDPClients
) -> None:
    output = twinkly_output()
    monkeypatch.setattr(output.ctrl, "set_mode", refuse_movie_mode)
    output.send(np.zeros((4, 3), dtype=np.uint8))
    with pytest.raises(requests.ConnectionError):
        output.close()
    (client,) = udp_clients.made
    assert client.sent and client.closed


def test_closing_before_any_frame_binds_no_socket(
    monkeypatch: pytest.MonkeyPatch, udp_clients: FakeUDPClients
) -> None:
    output = twinkly_output()
    monkeypatch.setattr(output.ctrl, "set_mode", refuse_movie_mode)
    with pytest.raises(requests.ConnectionError):
        output.close()
    assert udp_clients.made == []


def two_by_two_layout(destination: str) -> NDArray[np.float32]:
    """The LED coordinates of a 2 x 2 grid, as the device reports them."""
    return np.array([[-1, -1], [1, -1], [-1, 1], [1, 1]], dtype=np.float32)


def real_time_without_http(destination: str) -> xled.HighControlInterface:
    """A controller for destination, without the requests that switch the
    device on and into real-time mode."""
    return controller(destination)


def take_the_mode(ctrl: xled.HighControlInterface, mode: str) -> None:
    """The device takes the mode it is set to, without a request."""


async def test_a_twinkly_whose_frames_cannot_be_sent_shows_offline(
    monkeypatch: pytest.MonkeyPatch, udp_clients: FakeUDPClients
) -> None:
    monkeypatch.setattr(
        "ledfx.devices.twinkly_squares.read_led_coordinates", two_by_two_layout
    )
    monkeypatch.setattr(
        "ledfx.devices.twinkly_squares.start_real_time", real_time_without_http
    )
    monkeypatch.setattr("ledfx.devices.twinkly_squares.set_mode", take_the_mode)
    config = TwinklySquaresDevice.Config.model_validate(
        {"name": "squares", "ip_address": "127.0.0.1", "panel_count": 1}
    )
    device = TwinklySquaresDevice(device_context(), config)
    device.activate()
    await settle(device)
    assert device.online
    udp_clients.send_error = OSError("network is unreachable")
    device.flush(np.zeros((4, 3), dtype=np.uint8))
    assert not device.online
    await device.async_shutdown()


class FakeTwinkly:
    """A Twinkly's HTTP API on a free loopback port: the login, the layout
    of a 2 x 2 grid, and the mode. A request to a path in hangs_on is not
    answered for HANG_S."""

    HANG_S = 2.0
    API = "/xled/v1/"

    def __init__(self) -> None:
        self.hangs_on: set[str] = set()
        # The application code of each mode change's reply, by mode: 1000,
        # success, unless given.
        self.mode_codes: dict[str, int] = {}
        self.modes_asked: list[str] = []
        self._closing = threading.Event()
        twinkly = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self._answer({})

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", 0))
                self._answer(json.loads(self.rfile.read(length) or b"{}"))

            def _answer(self, asked: dict[str, str]) -> None:
                path = self.path.removeprefix(twinkly.API)
                if path in twinkly.hangs_on:
                    twinkly._closing.wait(twinkly.HANG_S)
                body = json.dumps(twinkly.reply(path, asked)).encode()
                try:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass  # the client gave up waiting

            @override
            def log_message(self, format: str, *args: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever)
        self._thread.start()
        self.address = f"127.0.0.1:{self._server.server_port}"

    def reply(self, path: str, asked: dict[str, str]) -> dict[str, object]:
        if path == "login":
            return {
                "code": 1000,
                "authentication_token": "AAAAAAAAAAA=",
                "challenge-response": "0" * 40,
                "authentication_token_expires_in": 14400,
            }
        if path == "gestalt":
            return {"code": 1000, "number_of_led": 4}
        if path == "led/layout/full":
            corners = [(-1, -1), (1, -1), (-1, 1), (1, 1)]
            return {
                "code": 1000,
                "source": "3d",
                "synthesized": False,
                "coordinates": [{"x": x, "y": y, "z": 0} for x, y in corners],
            }
        if path == "led/mode":
            mode = asked["mode"]
            self.modes_asked.append(mode)
            return {"code": self.mode_codes.get(mode, 1000)}
        return {"code": 1000}

    def stop(self) -> None:
        self._closing.set()
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()


@pytest.fixture
def twinkly(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeTwinkly]:
    """A fake Twinkly, and requests that wait a short time for it."""
    monkeypatch.setattr(
        "ledfx.devices.twinkly_squares.REQUEST_TIMEOUT_S", (0.2, 0.2), raising=False
    )
    fake = FakeTwinkly()
    yield fake
    fake.stop()


def test_a_twinkly_that_answers_is_read_and_started(twinkly: FakeTwinkly) -> None:
    assert read_led_coordinates(twinkly.address).shape == (4, 2)
    start_real_time(twinkly.address)
    assert twinkly.modes_asked[-1] == "rt"


@pytest.mark.parametrize("path", ["login", "verify", "gestalt", "led/layout/full"])
def test_reading_the_layout_gives_up_on_a_controller_that_hangs(
    twinkly: FakeTwinkly, path: str
) -> None:
    twinkly.hangs_on = {path}
    with pytest.raises(requests.Timeout):
        read_led_coordinates(twinkly.address)


@pytest.mark.parametrize("path", ["login", "led/out/brightness", "led/mode"])
def test_starting_real_time_gives_up_on_a_controller_that_hangs(
    twinkly: FakeTwinkly, path: str
) -> None:
    twinkly.hangs_on = {path}
    with pytest.raises(requests.Timeout):
        start_real_time(twinkly.address)


def test_closing_gives_up_on_a_controller_that_hangs(
    twinkly: FakeTwinkly, frame_sockets: FakeUDPClients
) -> None:
    output = TwinklyOutput(start_real_time(twinkly.address), RGBGather((0, 1, 2, 3)))
    output.send(np.zeros((4, 3), dtype=np.uint8))
    twinkly.hangs_on = {"led/mode"}
    with pytest.raises(requests.Timeout):
        output.close()
    [client] = frame_sockets.made
    assert client.closed


def test_two_twinklys_stream_at_once(
    monkeypatch: pytest.MonkeyPatch, twinkly: FakeTwinkly
) -> None:
    """Each sends its frames from a port of its own."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(5)
        monkeypatch.setattr(
            "ledfx.devices.twinkly_squares.FRAME_PORT",
            receiver.getsockname()[1],
        )
        outputs = [
            TwinklyOutput(start_real_time(twinkly.address), RGBGather((0, 1, 2, 3)))
            for _ in range(2)
        ]
        for output in outputs:
            # Without the port of the fake's HTTP API.
            output.ctrl.host = "127.0.0.1"
            output.send(np.full((4, 3), 9, dtype=np.uint8))
        packets, senders = zip(*[receiver.recvfrom(1024) for _ in outputs], strict=True)
        for output in outputs:
            output.close()
    assert len(set(senders)) == 2
    # Protocol version 3, and the frame.
    assert all(packet[0] == 3 and packet.endswith(b"\x09" * 12) for packet in packets)


def test_a_refused_real_time_mode_is_a_failure(twinkly: FakeTwinkly) -> None:
    """The controller answers HTTP 200, with its own error code."""
    twinkly.mode_codes = {"rt": 1104}
    with pytest.raises(OSError, match="1104"):
        start_real_time(twinkly.address)


def test_a_refused_return_to_its_own_effects_is_reported(
    twinkly: FakeTwinkly, frame_sockets: FakeUDPClients
) -> None:
    output = TwinklyOutput(start_real_time(twinkly.address), RGBGather((0, 1, 2, 3)))
    output.send(np.zeros((4, 3), dtype=np.uint8))
    twinkly.mode_codes = {"movie": 1104}
    with pytest.raises(OSError, match="1104"):
        output.close()
    [client] = frame_sockets.made
    assert client.closed


def test_a_twinkly_with_no_effect_of_its_own_still_starts(
    twinkly: FakeTwinkly,
) -> None:
    """Switching it on sets the mode "movie", which one with no movie may
    refuse: real-time mode is what matters."""
    twinkly.mode_codes = {"movie": 1104}
    start_real_time(twinkly.address)
    assert twinkly.modes_asked[-1] == "rt"


def squares(
    monkeypatch: pytest.MonkeyPatch, context: DeviceContext | None = None
) -> TwinklySquaresDevice:
    """A device that starts and stops real-time mode without a request."""
    monkeypatch.setattr(
        "ledfx.devices.twinkly_squares.start_real_time", real_time_without_http
    )
    monkeypatch.setattr("ledfx.devices.twinkly_squares.set_mode", take_the_mode)
    config = TwinklySquaresDevice.Config.model_validate(
        {"name": "squares", "ip_address": "127.0.0.1", "panel_count": 1}
    )
    return TwinklySquaresDevice(context or device_context(), config)


class ReportedLayout:
    """Stands in for read_led_coordinates: a grid of rows of two LEDs."""

    def __init__(self) -> None:
        self.rows = 2
        self.reads = 0

    def read(self, destination: str) -> NDArray[np.float32]:
        self.reads += 1
        heights = np.linspace(-1, 1, self.rows)
        return np.array([[x, y] for y in heights for x in (-1, 1)], dtype=np.float32)


async def test_a_layout_changed_while_output_was_off_is_read_when_it_resumes(
    monkeypatch: pytest.MonkeyPatch, udp_clients: FakeUDPClients
) -> None:
    layout = ReportedLayout()
    monkeypatch.setattr(
        "ledfx.devices.twinkly_squares.read_led_coordinates", layout.read
    )
    device = squares(monkeypatch)
    device.activate()
    await settle(device)
    assert (device.pixel_count, device.matrix_height) == (4, 2)
    device.deactivate()
    await settle(device)

    layout.rows = 4  # the user added a panel
    device.activate()
    await settle(device)
    assert (device.pixel_count, device.matrix_height) == (8, 4)
    # Its frames are gathered for the new layout.
    device.flush(np.zeros((8, 3), dtype=np.uint8))
    assert device.online and udp_clients.made[-1].sent
    await device.async_shutdown()


async def test_an_unchanged_layout_read_again_keeps_the_users_rows(
    monkeypatch: pytest.MonkeyPatch, udp_clients: FakeUDPClients
) -> None:
    """The grid's rows go to the device's own virtual, whose rows the user
    may change after: reading the same grid again must not undo that."""
    layout = ReportedLayout()
    monkeypatch.setattr(
        "ledfx.devices.twinkly_squares.read_led_coordinates", layout.read
    )
    parts = device_context_parts()
    device = squares(monkeypatch, parts.context)
    for _ in range(2):
        device.activate()
        await settle(device)
        device.deactivate()
        await settle(device)
    assert layout.reads == 2
    rows_reported = [
        event.rows
        for event in parts.events.fired
        if isinstance(event, DeviceGeometryChangedEvent) and event.rows is not None
    ]
    assert rows_reported == [2]
    await device.async_shutdown()
