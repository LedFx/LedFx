"""A Twinkly output lets go of the UDP socket its frames bound, however
its return to the device's own effects goes."""

import numpy as np
import pytest
import requests
import xled
from ledfx_senders.encoders import RGBGather
from numpy.typing import NDArray

from ledfx.devices.twinkly_squares import TwinklyOutput, TwinklySquaresDevice
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import settle


class FakeUDPClient:
    """Stands in for xled's UDPClient, which binds port 7777 on its first
    send: records the sends and whether it was closed."""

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
    """Makes FakeUDPClients in place of xled's, and keeps them."""

    def __init__(self) -> None:
        self.made: list[FakeUDPClient] = []
        # Raised by every send from now on, if set.
        self.send_error: OSError | None = None

    def make(self, port: int, destination_host: str | None = None) -> FakeUDPClient:
        client = FakeUDPClient(self)
        self.made.append(client)
        return client


@pytest.fixture
def udp_clients(monkeypatch: pytest.MonkeyPatch) -> FakeUDPClients:
    clients = FakeUDPClients()
    monkeypatch.setattr("xled.control.UDPClient", clients.make)
    # A logged-in session's token, without the login request.
    monkeypatch.setattr(
        "xled.auth.BaseUrlChallengeResponseAuthSession.access_token", "AAAAAAAAAAA="
    )
    return clients


def refuse_movie_mode(mode: str) -> None:
    raise requests.ConnectionError("the device did not answer")


def twinkly_output() -> TwinklyOutput:
    ctrl = xled.HighControlInterface("127.0.0.1")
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
    return xled.HighControlInterface(destination)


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
    monkeypatch.setattr(xled.HighControlInterface, "set_mode", take_the_mode)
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
