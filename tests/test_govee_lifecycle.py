"""A Govee device streams in razer mode once it answers the status check,
and its output leaves razer mode and lets go of its socket on close."""

import asyncio
import json
import threading
from collections.abc import Generator
from contextlib import contextmanager
from unittest.mock import patch

import numpy as np
import pytest
from typing_extensions import override

from ledfx.devices.context import KnownLights
from ledfx.devices.govee import Govee, GoveeOutput
from ledfx.devices.session_watch import SessionAnswer
from ledfx.devices.utils.shared_udp_socket import SharedUdpSocket
from tests.test_utilities.device_context import ToldLights, device_context
from tests.test_utilities.device_output import settle
from tests.test_utilities.sentences import key_of

STREAMING_ON = "uwABsQEK"
STREAMING_OFF = "uwABsQAL"
# The status check's timeout in these tests: longer than a shared
# socket's wait for a second enquiry (SharedReplySocket).
STATUS_TIMEOUT_S = 0.5


class FakeGoveeSocket:
    """Stands in for the shared reply socket or a socket of the device's
    own: records each message sent, and answers the status enquiry from
    reply_from (no answer when None)."""

    def __init__(self, reply_from: str | None = "127.0.0.1") -> None:
        self.reply_from = reply_from
        self.sent: list[tuple[str, str, tuple[str, int]]] = []
        self.releases = 0
        self.turn = asyncio.Lock()
        # What it answers to a status enquiry.
        self.status = b'{"msg": {"cmd": "devStatus", "data": {"onOff": 1}}}'
        # What comes from it before that.
        self.earlier: list[bytes] = []
        # How many of the next enquiries it does not answer.
        self.replies_to_miss = 0
        # Raised by every send from now on, if set.
        self.send_error: OSError | None = None

    def sendto(self, data: bytes, address: tuple[str, int], timeout: float = 0) -> None:
        if self.send_error is not None:
            raise self.send_error
        message = json.loads(data)["msg"]
        command = message["cmd"]
        detail = message["data"].get("pt", "") if command == "razer" else ""
        self.sent.append((command, detail, address))

    def recvfrom(self, timeout: float) -> tuple[bytes, tuple[str, int]]:
        if self.reply_from is None or timeout <= 0:
            raise TimeoutError
        if self.replies_to_miss:
            self.replies_to_miss -= 1
            raise TimeoutError
        reply = self.earlier.pop(0) if self.earlier else self.status
        return reply, (self.reply_from, 4003)

    def release(self) -> None:
        self.releases += 1

    def commands(self) -> list[str]:
        return [command if not detail else detail for command, detail, _ in self.sent]


class FakeSockets:
    """The sockets Govee devices open: the shared one, and their own."""

    def __init__(self, shared: FakeGoveeSocket) -> None:
        self.shared = shared
        self.acquired_ports: list[int] = []
        self.own: list[FakeGoveeSocket] = []
        # Raised by every send on the sockets of their own, if set.
        self.own_send_error: OSError | None = None

    def acquire(self, port: int) -> FakeGoveeSocket:
        self.acquired_ports.append(port)
        return self.shared

    def own_socket(self) -> FakeGoveeSocket:
        own = FakeGoveeSocket(reply_from=None)
        own.send_error = self.own_send_error
        self.own.append(own)
        return own


@contextmanager
def govee_sockets(sockets: FakeSockets) -> Generator[None, None, None]:
    with (
        patch.object(SharedUdpSocket, "acquire", side_effect=sockets.acquire),
        patch("ledfx.devices.govee.PrivateUdpSocket", side_effect=sockets.own_socket),
        patch("ledfx.devices.govee.ACTIVATION_DELAY_S", 0),
        patch("ledfx.devices.govee.STATUS_TIMEOUT_S", STATUS_TIMEOUT_S),
    ):
        yield


def govee(lights: KnownLights | None = None, **settings: object) -> Govee:
    config = Govee.Config.model_validate(
        {"name": "lamp", "ip_address": "127.0.0.1", "pixel_count": 1, **settings}
    )
    return Govee(device_context(lights=lights), config)


async def test_govee_streams_once_it_answers_and_stops_streaming_on_close() -> None:
    sockets = FakeSockets(FakeGoveeSocket())
    device = govee()
    with govee_sockets(sockets):
        device.activate()
        await settle(device)
        assert device.online
        device.flush(np.array([[17, 34, 51]], dtype=np.uint8))
        device.deactivate()
        await settle(device)
    shared = sockets.shared
    assert sockets.acquired_ports == [4002]
    assert shared.commands() == [
        "devStatus",
        "brightness",
        STREAMING_ON,
        "uwAFsAABESIzDw==",
        STREAMING_OFF,
    ]
    assert {address for _, _, address in shared.sent} == {("127.0.0.1", 4003)}
    assert shared.releases == 1
    await device.async_shutdown()
    assert shared.releases == 1, "a second close must not release it again"


async def test_a_govee_that_has_left_its_address_does_not_stop_the_light_there() -> (
    None
):
    """That is another device's by now, which may stream to it."""
    sockets, lights = FakeSockets(FakeGoveeSocket()), ToldLights()
    device = govee(lights)
    with govee_sockets(sockets):
        device.activate()
        await settle(device)
        lights.device_has_left = True
        device.deactivate()
        await settle(device)
    assert sockets.shared.commands()[-1] == STREAMING_ON
    assert sockets.shared.releases == 1
    await device.async_shutdown()


@pytest.mark.parametrize("reply_from", [None, "127.0.0.9"])
async def test_govee_that_does_not_answer_stays_offline_and_lets_go(
    reply_from: str | None,
) -> None:
    sockets = FakeSockets(FakeGoveeSocket(reply_from=reply_from))
    device = govee()
    with govee_sockets(sockets):
        device.activate()
        await settle(device)
    assert not device.online and device.is_active()
    assert sockets.shared.commands() == ["devStatus"]
    assert sockets.shared.releases == 1
    await device.async_shutdown()


async def test_govee_ignoring_status_streams_through_a_socket_of_its_own() -> None:
    sockets = FakeSockets(FakeGoveeSocket())
    device = govee(ignore_status=True)
    with govee_sockets(sockets):
        device.activate()
        await settle(device)
        assert device.online
        await device.async_shutdown()
    assert sockets.acquired_ports == []
    (own,) = sockets.own
    assert own.commands() == ["brightness", STREAMING_ON, STREAMING_OFF]
    assert own.releases == 1


async def test_a_govee_stopped_while_it_starts_does_not_start_streaming() -> None:
    sockets = FakeSockets(FakeGoveeSocket())
    device = govee()
    with (
        govee_sockets(sockets),
        patch("ledfx.devices.govee.ACTIVATION_DELAY_S", 0.2),
    ):
        device.activate()
        async with asyncio.timeout(2):
            while "brightness" not in sockets.shared.commands():
                await asyncio.sleep(0.01)
        device.deactivate()
        await settle(device)
    assert sockets.shared.commands() == ["devStatus", "brightness"]
    assert sockets.shared.releases == 1
    await device.async_shutdown()


async def test_govee_reopens_when_the_status_setting_changes() -> None:
    sockets = FakeSockets(FakeGoveeSocket())
    device = govee()
    with govee_sockets(sockets):
        device.activate()
        await settle(device)
        device.update_config({"ignore_status": True})
        await settle(device)
        assert sockets.shared.releases == 1 and len(sockets.own) == 1
        await device.async_shutdown()


async def test_a_govee_whose_frames_cannot_be_sent_is_reopened() -> None:
    sockets = FakeSockets(FakeGoveeSocket())
    device = govee()
    with govee_sockets(sockets):
        device.activate()
        await settle(device)
        assert device.online
        sockets.shared.send_error = OSError("network is unreachable")
        device.flush(np.array([[17, 34, 51]], dtype=np.uint8))
        await settle(device)
        # Lost: closed (its socket let go of, though streaming could not
        # be switched off), and offline while it reopens.
        assert device.trouble is not None and not device.online
        assert key_of(device.trouble.told) == "govee_not_reached"
        assert sockets.shared.releases == 1
        await device.async_shutdown()


async def test_a_govee_whose_frame_finds_no_room_to_be_sent_stays_open() -> None:
    """While the network fails, frames pile up in the shared socket. To open
    the output again would light a Govee that somebody turned off."""
    sockets = FakeSockets(FakeGoveeSocket())
    device = govee()
    with govee_sockets(sockets):
        device.activate()
        await settle(device)
        sockets.shared.send_error = BlockingIOError("no room")
        device.flush(np.array([[17, 34, 51]], dtype=np.uint8))
        await settle(device)
        assert device.online
        assert sockets.shared.releases == 0
        await device.async_shutdown()


class FullSocket(FakeGoveeSocket):
    """Has room for a packet only when the sender waits for it."""

    @override
    def sendto(self, data: bytes, address: tuple[str, int], timeout: float = 0) -> None:
        if timeout <= 0:
            raise BlockingIOError("no room")
        super().sendto(data, address, timeout)


async def test_a_status_question_waits_for_room_to_be_sent() -> None:
    """Else a Govee would seem away while packets for another pile up."""
    output = GoveeOutput(FullSocket(), "127.0.0.1", stretch_to_fit=False)
    assert output.ask_whether_it_is_on() is SessionAnswer.MAY_STREAM


async def test_a_status_that_cannot_be_read_does_not_say_that_it_is_on() -> None:
    udp = FakeGoveeSocket()
    udp.status = b"{}"
    output = GoveeOutput(udp, "127.0.0.1", stretch_to_fit=False)
    assert output.ask_whether_it_is_on() is SessionAnswer.UNCLEAR


async def test_an_answer_to_a_search_is_not_the_status() -> None:
    """It comes to the same port."""
    udp = FakeGoveeSocket()
    udp.status = b'{"msg": {"cmd": "devStatus", "data": {"onOff": 0}}}'
    udp.earlier = [b'{"msg": {"cmd": "scan", "data": {"sku": "Hxxxx"}}}'] * 2
    output = GoveeOutput(udp, "127.0.0.1", stretch_to_fit=False)
    assert output.ask_whether_it_is_on() is SessionAnswer.GIVEN_AWAY


async def test_a_govee_whose_streaming_command_cannot_be_sent_is_not_online() -> None:
    sockets = FakeSockets(FakeGoveeSocket())
    sockets.own_send_error = OSError("network is unreachable")
    device = govee(ignore_status=True)
    with govee_sockets(sockets):
        device.activate()
        await settle(device)
        assert not device.online
        # It never streamed: its socket is let go of, with nothing sent.
        assert all(own.releases == 1 for own in sockets.own)
        await device.async_shutdown()


class SharedReplySocket(FakeGoveeSocket):
    """The reply socket two Govee devices share. Each status enquiry
    queues its device's reply. A read waits briefly for another enquiry,
    then takes the other device's reply if there is one, as two checks
    racing on one socket can: each reads whatever arrives first."""

    def __init__(self) -> None:
        super().__init__()
        self.replies: list[str] = []
        self.enquiry_sent = threading.Condition()
        # The address each thread last sent its enquiry to.
        self.enquired: dict[int, str] = {}

    @override
    def sendto(self, data: bytes, address: tuple[str, int], timeout: float = 0) -> None:
        super().sendto(data, address, timeout)
        if json.loads(data)["msg"]["cmd"] == "devStatus":
            with self.enquiry_sent:
                self.enquired[threading.get_ident()] = address[0]
                self.replies.append(address[0])
                self.enquiry_sent.notify_all()

    @override
    def recvfrom(self, timeout: float) -> tuple[bytes, tuple[str, int]]:
        with self.enquiry_sent:
            self.enquiry_sent.wait_for(self.two_replies_waiting, timeout=0.1)
            if not self.replies:
                raise TimeoutError
            own = self.enquired.get(threading.get_ident())
            others = [sender for sender in self.replies if sender != own]
            sender = others[0] if others else self.replies[0]
            self.replies.remove(sender)
        return b'{"msg": {"cmd": "devStatus", "data": {}}}', (sender, 4003)

    def two_replies_waiting(self) -> bool:
        return len(self.replies) >= 2


async def test_two_govees_checking_their_status_at_once_both_stream() -> None:
    sockets = FakeSockets(SharedReplySocket())
    lamp = govee()
    strip = Govee(
        device_context(),
        Govee.Config.model_validate(
            {"name": "strip", "ip_address": "127.0.0.2", "pixel_count": 1}
        ),
    )
    with govee_sockets(sockets):
        lamp.activate()
        strip.activate()
        await asyncio.gather(settle(lamp), settle(strip))
        assert lamp.online and strip.online
        await lamp.async_shutdown()
        await strip.async_shutdown()
