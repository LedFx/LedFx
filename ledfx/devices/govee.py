import asyncio
import json
import logging
import socket
import time
from ipaddress import IPv4Address
from typing import Annotated, Final, Literal, Protocol

import numpy as np
from ledfx_senders.encoders import encode_govee
from numpy.typing import NDArray
from pydantic import Field, TypeAdapter
from typing_extensions import TypedDict, override

from ledfx.configuration.fields import X_REQUIRED, Fps, InForms, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import FRAMES_PER_SECOND, NetworkedDevice
from ledfx.devices.context import DeviceContext
from ledfx.devices.output_supervisor import OpenAttempt, OutputLost, OutputNotReady
from ledfx.devices.session_watch import SessionAnswer, SessionWatch
from ledfx.devices.utils.shared_udp_socket import (
    SharedUdpSocket,
    receive_in_time,
    send_when_there_is_room,
)
from ledfx.govee_discovery import GOVEE_FINDER, REPLY_PORT
from ledfx.messages import Message
from ledfx.utils import AVAILABLE_FPS

_LOGGER = logging.getLogger(__name__)

# this is very much a prototype implementation
# no current known documentation on the protocol
# use with caution.

# The device takes commands and frames on this port.
CONTROL_PORT = 4003
# Seconds the device has to answer the status enquiry.
STATUS_TIMEOUT_S = 1.0
# Seconds between the commands that start streaming: found by trial and
# error; a wrong order or no pause can make a device that was asleep
# flicker.
ACTIVATION_DELAY_S = 0.1
# A frame counts its segments in one byte.
MAX_SEGMENTS = 255
# The razer command's payloads: BB 00 01 B1 01 0A and BB 00 01 B1 00 0B.
STREAMING_ON: Final = "uwABsQEK"
STREAMING_OFF: Final = "uwABsQAL"
StreamingSwitch = Literal["uwABsQEK", "uwABsQAL"]


class NoData(TypedDict):
    """The data of a command that takes none: the status enquiry."""


class BrightnessData(TypedDict):
    """The brightness command's data: a percentage."""

    value: int


class RazerData(TypedDict):
    """The razer command's data: streaming on or off (STREAMING_ON,
    STREAMING_OFF), or a frame (encode_govee)."""

    pt: str


class GoveeCommand(TypedDict):
    """A command for the device's control port, and its data."""

    cmd: Literal["devStatus", "brightness", "razer"]
    data: NoData | BrightnessData | RazerData


class GoveeMessage(TypedDict):
    """A message to the device's control port."""

    msg: GoveeCommand


class StatusData(TypedDict):
    """The part of a status reply's data that is read."""

    onOff: int


class StatusBody(TypedDict):
    data: StatusData


class StatusReply(TypedDict):
    """A device's reply to the status enquiry."""

    msg: StatusBody


STATUS_REPLY = TypeAdapter(StatusReply)


class SearchBody(TypedDict):
    cmd: Literal["scan"]


class SearchReply(TypedDict):
    """A device's reply to a program that searches for Govee devices."""

    msg: SearchBody


SEARCH_REPLY = TypeAdapter(SearchReply)


def _answers_a_search(reply: bytes) -> bool:
    try:
        SEARCH_REPLY.validate_json(reply)
    except ValueError:
        return False
    return True


class GoveeSocket(Protocol):
    """A UDP socket a Govee output sends through, and lets go of on close."""

    @property
    def turn(self) -> asyncio.Lock:
        """Held while asking the device for its status: every Govee device
        answers on the shared reply port, so two checks at once could each
        read the other's reply. Loop only."""
        ...

    def sendto(self, data: bytes, address: tuple[str, int], timeout: float = 0) -> None:
        """Send data. While the socket's buffer is full, wait up to timeout
        seconds for room, then raise BlockingIOError."""
        ...

    def recvfrom(self, timeout: float) -> tuple[bytes, tuple[str, int]]:
        """The next packet and its sender. Raises TimeoutError if none comes
        within timeout seconds."""
        ...

    def release(self) -> None: ...


class PrivateUdpSocket:
    """A UDP socket of the device's own, for when the status check is
    skipped: nothing is received, so no port is bound."""

    def __init__(self) -> None:
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.setblocking(False)
        self.turn = asyncio.Lock()

    def sendto(self, data: bytes, address: tuple[str, int], timeout: float = 0) -> None:
        send_when_there_is_room(self.socket, data, address, timeout)

    def recvfrom(self, timeout: float) -> tuple[bytes, tuple[str, int]]:
        return receive_in_time(self.socket, timeout)

    def release(self) -> None:
        self.socket.close()


class GoveeOutput:
    """A Govee device's UDP session: commands and frames go to its control
    port. Closing it takes the device out of streaming (razer) mode and
    lets go of the socket."""

    def __init__(
        self, udp: GoveeSocket, destination: str, stretch_to_fit: bool
    ) -> None:
        self.udp = udp
        self.destination = destination
        self.stretch_to_fit = stretch_to_fit
        # How many frames it was given (SessionWatch).
        self.frames_sent = 0

    def send(self, frame: NDArray[np.generic]) -> None:
        """Send one frame. Raises OutputLost if it cannot be sent: the
        supervisor reopens the output."""
        self.frames_sent += 1
        try:
            self._send_packet(encode_govee(frame, self.stretch_to_fit))
        except BlockingIOError:
            # No room: the packets before it wait for a device that is gone.
            # Dropped, as it would be if it were sent.
            pass
        except OSError as error:
            raise OutputLost(
                f"cannot send to it: {error}",
                told=Message(
                    "govee_not_reached", "LedFx could not send to the Govee light."
                ),
            ) from error

    def send_status_enquiry(self) -> None:
        self._send_message(
            {"msg": {"cmd": "devStatus", "data": {}}}, timeout=STATUS_TIMEOUT_S
        )

    def send_brightness(self, percent: int) -> None:
        self._send_message({"msg": {"cmd": "brightness", "data": {"value": percent}}})

    def send_streaming(self, payload: StreamingSwitch) -> None:
        """Switch streaming on (STREAMING_ON) or off (STREAMING_OFF)."""
        self._send_message({"msg": {"cmd": "razer", "data": {"pt": payload}}})

    def _send_message(self, message: GoveeMessage, timeout: float = 0) -> None:
        self._send_packet(json.dumps(message).encode("utf-8"), timeout)

    def _send_packet(self, packet: bytes, timeout: float = 0) -> None:
        """Send a packet to the device's control port, waiting up to timeout
        seconds for room. Raises OSError if it cannot be sent."""
        self.udp.sendto(packet, (self.destination, CONTROL_PORT), timeout=timeout)

    def status_reply(self) -> str | None:
        """Ask the device for its status: its reply, or None if it did not
        answer in time. A reply from another address (another device, or
        a late answer to an earlier enquiry) is skipped, and so is its late
        answer to a search, which comes to the same port. Raises OSError if
        the enquiry cannot be sent. Blocking: run it in the executor, with
        udp.turn held."""
        # example: {"msg":{"cmd":"devStatus","data":{"onOff":1,"brightness":100,
        # "color":{"r":255,"g":255,"b":255},"colorTemInKelvin":0}}}
        self.send_status_enquiry()
        deadline = time.monotonic() + STATUS_TIMEOUT_S
        while True:
            try:
                reply, (sender, port) = self.udp.recvfrom(deadline - time.monotonic())
            except TimeoutError:
                _LOGGER.debug("No response received within the timeout period.")
                return None
            if sender != self.destination:
                _LOGGER.info(
                    "Discarding packet from unknown %s on port %s", sender, port
                )
            elif not _answers_a_search(reply):
                return reply.decode("utf-8")

    def ask_whether_it_is_on(self) -> SessionAnswer:
        """Whether the device answers, and is on. It does not tell whether
        it still streams. Blocking, as status_reply."""
        try:
            reply = self.status_reply()
            if reply is None:
                return SessionAnswer.NO_ANSWER
            is_on = STATUS_REPLY.validate_json(reply)["msg"]["data"]["onOff"]
        except OSError:
            return SessionAnswer.NO_ANSWER
        except ValueError:
            return SessionAnswer.UNCLEAR
        return SessionAnswer.MAY_STREAM if is_on else SessionAnswer.GIVEN_AWAY

    def close(self) -> None:
        """Switch the device out of streaming, if it can be reached, and
        let go of the socket either way."""
        try:
            self.send_streaming(STREAMING_OFF)
        except OSError as error:
            _LOGGER.info(
                "Govee %s: could not switch streaming off: %s", self.destination, error
            )
        finally:
            self.let_go()

    def let_go(self) -> None:
        """Let go of the socket, and leave the device as it is."""
        self.udp.release()


class Govee(NetworkedDevice[GoveeOutput]):
    """
    Support for Govee devices with local API control

    A device that was away, and is on, is switched to streaming again
    (SessionWatch): without power, it forgets it. It must not be sent that
    command while it streams: some models go dark for a moment. With
    ignore_status it is not asked for its status, so nothing tells that it
    was away.
    """

    NAME = "Govee"
    SUMMARY = "Govee lights that have LAN control turned on in the Govee app."
    FINDER = GOVEE_FINDER
    NOT_TOLD = ("pixel_count",)
    # A UDP send never waits.
    SENDS_CAN_WAIT = False

    class Config(NetworkedDevice.Config):
        pixel_count: Annotated[
            int,
            InForms(
                title="Number of segments",
                help="As many as the Govee app shows for this light.",
            ),
        ] = Field(
            1,
            description="Number of segments (seen in app)",
            ge=1,
            le=MAX_SEGMENTS,
            json_schema_extra={X_REQUIRED: True},
        )
        refresh_rate: Annotated[Fps, FRAMES_PER_SECOND] = Field(
            next(
                (f for f in AVAILABLE_FPS if f >= 30),
                list(AVAILABLE_FPS)[-1],
            ),
            description="Target rate that pixels are sent to the device",
        )
        ignore_status: Annotated[
            bool,
            OutputSetting(),
            InForms(
                title="Send without an answer",
                help="LedFx sends colors also while the light doesn't answer. It "
                "can't tell then whether the light is there.",
                advanced=True,
            ),
        ] = Field(
            False,
            description="Bypass check for device status check response on port 4003",
        )
        stretch_to_fit: Annotated[
            bool,
            OutputSetting(),
            InForms(
                title="Stretch over the light",
                help="Try it if the colors cover only a part of the light.",
                advanced=True,
            ),
        ] = Field(
            False,
            description="Some archane setting to make the pixel pattern stretch to fit the device",
        )

    config = TypedConfig(Config)

    @property
    @override
    def keeps_last_frame(self) -> bool:
        # It goes back to its own scene once LedFx lets go of its control.
        return False

    @property
    @override
    def stays_black(self) -> bool:
        # It goes back to its own scene, as above.
        return False

    def __init__(self, context: DeviceContext, config: Config) -> None:
        super().__init__(context, config)
        self._device_type = "Govee"
        # Watches the device of the output, while there is one; loop only.
        self._watch: SessionWatch | None = None

    @override
    async def _connect_to(
        self, destination: IPv4Address, attempt: OpenAttempt
    ) -> GoveeOutput:
        """Open the socket, check the device answers (unless told not to),
        then switch it to streaming. Break-before-make: the supervisor
        closes the old output, taking the device out of streaming, first."""
        with self.device_lock:
            ignore_status = self.config.ignore_status
            stretch_to_fit = self.config.stretch_to_fit
        try:
            if ignore_status:
                udp: GoveeSocket = PrivateUdpSocket()
            else:
                udp = SharedUdpSocket.acquire(REPLY_PORT)
        except OSError as error:
            raise OutputNotReady(
                f"cannot open its UDP socket, try the ignore status setting: {error}",
                told=Message(
                    "govee_port_not_opened",
                    "The port that Govee lights answer on could not be opened. "
                    'To use the light all the same, turn on "Send without an answer".',
                ),
            ) from error
        output = GoveeOutput(udp, str(destination), stretch_to_fit)
        try:
            if not ignore_status:
                _LOGGER.info("Fetching govee %s device info...", self.name)
                # TODO(track A): a blocking receive, in the executor until
                # Govee's I/O moves to asyncio.
                with self._asking(destination, no_answer=(OSError, OutputNotReady)):
                    async with udp.turn:
                        reply = await self._run_blocking(output.status_reply)
                    if reply is None:
                        raise OutputNotReady("did not answer the status enquiry")
                _LOGGER.info("%s status: %s", self.name, reply)
            await asyncio.sleep(ACTIVATION_DELAY_S)
            with self.device_lock:
                # Under device_lock, as a stop or config change marks the
                # attempt stale under it: nothing is sent for one.
                if not attempt.is_current():
                    raise OutputNotReady("superseded while starting streaming")
                output.send_brightness(100)
            await asyncio.sleep(ACTIVATION_DELAY_S)
            with self.device_lock:
                if not attempt.is_current():
                    raise OutputNotReady("superseded while starting streaming")
                output.send_streaming(STREAMING_ON)
        except OSError as error:
            # It never streamed: nothing to switch off.
            udp.release()
            raise OutputNotReady(f"cannot send to it: {error}") from error
        except BaseException:
            # It never streamed: nothing to switch off.
            udp.release()
            raise
        _LOGGER.info("Govee %s streaming", self.name)
        if not ignore_status:
            self._watch = SessionWatch(
                self._context.loop,
                self.name,
                ask=lambda: self._ask_whether_it_is_on(output),
                frames_sent=lambda: output.frames_sent,
                report_forgotten=lambda: self._supervisor.report_lost(
                    output,
                    "the Govee was away, and may have left streaming mode",
                    told=Message(
                        "govee_was_away",
                        "The Govee light stopped answering for a while.",
                    ),
                ),
                # One more than for a device that tells whether it streams:
                # to start it again needlessly makes it blink.
                unanswered_when_away=3,
            )
        return output

    async def _ask_whether_it_is_on(self, output: GoveeOutput) -> SessionAnswer:
        """Ask in turn. The turn is waited for on the loop, not in one of the
        few threads: a silent device takes STATUS_TIMEOUT_S."""
        async with output.udp.turn:
            return await self._run_blocking(output.ask_whether_it_is_on)

    @override
    async def _disconnect(self, output: GoveeOutput) -> None:
        if self._watch is not None:
            await self._watch.stop()
            self._watch = None
        if self._has_left(output.destination):
            output.let_go()
        else:
            output.close()
