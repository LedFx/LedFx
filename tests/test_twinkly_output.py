"""A Twinkly output closes the UDP socket of its frames, however its
return to the device's own effects goes, and leaves other Twinklys theirs."""

import socket
from collections.abc import Iterator

import numpy as np
import pytest
import requests
import xled
from led_protocols.encoders import RGBGather
from numpy.typing import NDArray
from requests.adapters import BaseAdapter
from xled.control import REALTIME_UDP_PORT_NUMBER

from ledfx.devices import MatrixShape
from ledfx.devices.context import DeviceContext
from ledfx.devices.twinkly_squares import (
    FRAME_PORT,
    REQUEST_TIMEOUT_S,
    FrameSocket,
    TwinklyOutput,
    TwinklySquaresDevice,
    controller,
    read_led_coordinates,
    start_real_time,
)
from ledfx.events import DeviceGeometryChangedEvent
from tests.test_utilities.device_context import (
    ToldLights,
    device_context,
    device_context_parts,
)
from tests.test_utilities.device_output import settle
from tests.test_utilities.fake_twinkly import FakeTwinkly, FakeUDPClients
from tests.test_utilities.sentences import key_of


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


@pytest.mark.parametrize(("has_left", "modes"), [(False, ["movie"]), (True, [])])
async def test_a_twinkly_that_has_left_its_address_does_not_stop_the_light_there(
    monkeypatch: pytest.MonkeyPatch,
    udp_clients: FakeUDPClients,
    has_left: bool,
    modes: list[str],
) -> None:
    """That is another device's by now: a new login would end that one's."""
    module = "ledfx.devices.twinkly_squares"
    asked: list[str] = []

    def set_mode(ctrl: xled.HighControlInterface, mode: str) -> None:
        asked.append(mode)

    monkeypatch.setattr(f"{module}.read_led_coordinates", two_by_two_layout)
    monkeypatch.setattr(f"{module}.start_real_time", real_time_without_http)
    monkeypatch.setattr(f"{module}.set_mode", set_mode)
    config = TwinklySquaresDevice.Config.model_validate(
        {"name": "squares", "ip_address": "127.0.0.1", "panel_count": 1}
    )
    lights = ToldLights()
    device = TwinklySquaresDevice(device_context(lights=lights), config)
    device.activate()
    await settle(device)
    device.flush(np.zeros((4, 3), dtype=np.uint8))
    lights.device_has_left = has_left
    await device.async_shutdown()
    assert asked == modes
    (client,) = udp_clients.made
    assert client.closed


@pytest.fixture
def twinkly() -> Iterator[FakeTwinkly]:
    fake = FakeTwinkly()
    yield fake
    fake.stop()


def hang_on(
    monkeypatch: pytest.MonkeyPatch, twinkly: FakeTwinkly, hanging_path: str
) -> None:
    """The controller hangs on this path, and only a request to it waits a
    short time: on a busy machine a good answer can take longer."""
    twinkly.hangs_on = {hanging_path}
    get_adapter = requests.Session.get_adapter

    def set_the_time_limit(session: requests.Session, url: str) -> BaseAdapter:
        """Called before each request."""
        hangs = url.endswith(twinkly.API + hanging_path)
        limit = (0.2, 0.2) if hangs else REQUEST_TIMEOUT_S
        monkeypatch.setattr("ledfx.devices.twinkly_squares.REQUEST_TIMEOUT_S", limit)
        return get_adapter(session, url)

    monkeypatch.setattr(requests.Session, "get_adapter", set_the_time_limit)


def test_a_twinkly_that_answers_is_read_and_started(twinkly: FakeTwinkly) -> None:
    assert read_led_coordinates(twinkly.address).shape == (4, 2)
    start_real_time(twinkly.address)
    assert twinkly.modes_asked[-1] == "rt"


@pytest.mark.parametrize("path", ["login", "verify", "gestalt", "led/layout/full"])
def test_reading_the_layout_gives_up_on_a_controller_that_hangs(
    monkeypatch: pytest.MonkeyPatch, twinkly: FakeTwinkly, path: str
) -> None:
    hang_on(monkeypatch, twinkly, path)
    with pytest.raises(requests.Timeout):
        read_led_coordinates(twinkly.address)


@pytest.mark.parametrize("path", ["login", "led/out/brightness", "led/mode"])
def test_starting_real_time_gives_up_on_a_controller_that_hangs(
    monkeypatch: pytest.MonkeyPatch, twinkly: FakeTwinkly, path: str
) -> None:
    hang_on(monkeypatch, twinkly, path)
    with pytest.raises(requests.Timeout):
        start_real_time(twinkly.address)


def test_closing_gives_up_on_a_controller_that_hangs(
    monkeypatch: pytest.MonkeyPatch,
    twinkly: FakeTwinkly,
    frame_sockets: FakeUDPClients,
) -> None:
    output = TwinklyOutput(start_real_time(twinkly.address), RGBGather((0, 1, 2, 3)))
    output.send(np.zeros((4, 3), dtype=np.uint8))
    hang_on(monkeypatch, twinkly, "led/mode")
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


def test_a_closed_frame_socket_sends_no_more() -> None:
    frame_socket = FrameSocket("127.0.0.1")
    frame_socket.close()
    with pytest.raises(OSError):
        frame_socket.send(b"frame")


def test_frames_go_to_the_port_xled_sends_them_to() -> None:
    assert FRAME_PORT == REALTIME_UDP_PORT_NUMBER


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
    assert device.matrix_shape is None
    device.activate()
    await settle(device)
    assert (device.pixel_count, device.matrix_height) == (4, 2)
    assert device.matrix_shape == MatrixShape(rows=2, columns=2)
    device.deactivate()
    await settle(device)

    layout.rows = 4  # the user added a panel
    device.activate()
    await settle(device)
    assert (device.pixel_count, device.matrix_height) == (8, 4)
    assert device.matrix_shape == MatrixShape(rows=4, columns=2)
    # Its frames are gathered for the new layout.
    device.flush(np.zeros((8, 3), dtype=np.uint8))
    assert device.online and udp_clients.made[-1].sent
    # At another address it may be another device.
    device.update_config({"ip_address": "127.0.0.2"})
    assert device.matrix_shape is None
    await device.async_shutdown()


async def test_a_layout_with_two_leds_in_one_place_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def two_leds_in_one_place(destination: str) -> NDArray[np.float32]:
        return np.array([[0, 0], [0, 0], [1, 1]], dtype=np.float32)

    monkeypatch.setattr(
        "ledfx.devices.twinkly_squares.read_led_coordinates", two_leds_in_one_place
    )
    device = squares(monkeypatch)
    device.activate()
    await settle(device)
    assert device.trouble is not None and not device.online
    assert key_of(device.trouble.told) == "twinkly_layout_not_usable"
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
