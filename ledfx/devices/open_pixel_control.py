import logging
import socket
import struct
import time
from ipaddress import IPv4Address
from typing import Annotated, Literal

import numpy as np
from ledfx_senders import OPCSender
from numpy.typing import NDArray
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import X_REQUIRED, InForms, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import LED_COUNT, NetworkedDevice
from ledfx.devices.native_packet import ConnectionlessOutput
from ledfx.devices.output_supervisor import (
    FrameDropped,
    OpenAttempt,
    OutputLost,
    OutputNotReady,
    OutputUnsupported,
)
from ledfx.messages import BadValue, Message, Sentence

_LOGGER = logging.getLogger(__name__)

# What fits in one UDP packet.
MOST_PIXELS_UDP = 21834
# What a message's length, a number of 16 bits, can say.
MOST_PIXELS_TCP = 21845

CONNECT_TIMEOUT_S = 3.0
# Seconds that a frame may wait for the server to read. A send holds device_lock, so
# a config change waits for it. The loop makes that change, so all of the API waits.
SEND_TIMEOUT_S = 1.0
# How many frames may wait in the system's send buffer. With the buffer that the
# system chooses, hundreds could: the lights would lag far behind the music on a slow
# connection, and a server that hangs would be noticed late.
FRAMES_IN_BUFFER = 6
SMALLEST_BUFFER = 4096
# Seconds that a server which had stopped reading has to take frames for, before the
# device shows online again. The system goes on taking connections, and about
# 100 KB on each, for a server that hangs: 5 s of 100 LEDs.
READS_AGAIN_AFTER_S = 10.0

SERVER_STOPPED_READING = Sentence(
    "opc_server_stopped_reading",
    "The Open Pixel Control server at {address} no longer accepts what LedFx sends.",
)


def opc_message(frame: NDArray[np.generic], channel: int) -> bytes:
    """The message that sets a channel's pixels, with the colors that OPCSender
    makes of them."""
    if not np.isfinite(frame).all():
        raise ValueError("nonfinite channel level")
    colors = np.clip(frame, 0, 255).astype(np.uint8).tobytes()
    set_pixels = 0
    return struct.pack(">BBH", channel, set_pixels, len(colors)) + colors


class OpcTcpOutput:
    """A connection to an Open Pixel Control server. A server never answers, so only
    a send can tell that it is gone, or has stopped reading."""

    def __init__(
        self,
        connection: socket.socket,
        address: IPv4Address,
        channel: int,
        *,
        stopped_reading: bool,
    ) -> None:
        self._connection = connection
        self._address = address
        self._channel = channel
        # Whether the server stopped reading, on this connection or the one before,
        # and hasn't shown since that it reads again (READS_AGAIN_AFTER_S).
        self.stopped_reading = stopped_reading
        self._first_sent_at: float | None = None

    def send(self, frame: NDArray[np.generic]) -> None:
        message = opc_message(frame, self._channel)
        try:
            self._connection.sendall(message)
        except TimeoutError as error:
            # Part of the message may have gone out: only a new connection can
            # start with a whole one, so no waiting frame may use this one.
            self.close()
            self.stopped_reading = True
            raise OutputLost(
                "the server has stopped reading",
                told=SERVER_STOPPED_READING(address=str(self._address)),
            ) from error
        except OSError as error:
            raise OutputLost(f"the connection broke off: {error}") from error
        if self.stopped_reading and not self._has_read_for_long_enough():
            raise FrameDropped
        self.stopped_reading = False

    def _has_read_for_long_enough(self) -> bool:
        now = time.monotonic()
        if self._first_sent_at is None:
            self._first_sent_at = now
        return now - self._first_sent_at >= READS_AGAIN_AFTER_S

    def close(self) -> None:
        # The system still sends what is in its buffer: the black frame, often.
        self._connection.close()


def connect_to_server(
    address: IPv4Address, port: int, pixel_count: int
) -> socket.socket:
    """Connect to the server. Blocking: run it in the executor."""
    try:
        connection = socket.create_connection((str(address), port), CONNECT_TIMEOUT_S)
    except OSError as error:
        raise OutputNotReady(
            f"no Open Pixel Control server answers at {address}:{port}: {error}"
        ) from error
    try:
        message_size = 4 + pixel_count * 3
        connection.setsockopt(
            socket.SOL_SOCKET,
            socket.SO_SNDBUF,
            max(SMALLEST_BUFFER, FRAMES_IN_BUFFER * message_size),
        )
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        connection.settimeout(SEND_TIMEOUT_S)
    except OSError as error:
        connection.close()
        raise OutputNotReady(f"the connection broke off: {error}") from error
    return connection


OpcOutput = ConnectionlessOutput[OPCSender] | OpcTcpOutput


class OpenPixelControl(NetworkedDevice[OpcOutput]):
    """OpenPixelControl device support, over TCP or UDP. The protocol describes a
    TCP connection, and most servers take nothing else."""

    NAME = "Open Pixel Control"
    SUMMARY = "LED controllers and programs that support Open Pixel Control."
    NOT_TOLD = ("pixel_count",)
    # Over TCP. Over UDP they never do.
    SENDS_CAN_WAIT = True

    class Config(NetworkedDevice.Config):
        pixel_count: Annotated[int, OutputSetting(), LED_COUNT] = Field(
            1,
            description="Number of individual pixels",
            ge=1,
            json_schema_extra={X_REQUIRED: True},
        )
        # A device stored before there was a choice stays on UDP
        # (ledfx/configuration/migrations/opc_sync_mode.py).
        sync_mode: Annotated[
            Literal["TCP", "UDP"],
            OutputSetting(),
            InForms(
                title="How LedFx sends",
                help="How the colors travel over your network. The server has to support "
                "it.",
                choice_help={
                    "TCP": "Right for nearly every server.",
                    "UDP": "Only if your server needs it. Few support it.",
                },
                advanced=True,
            ),
        ] = Field("TCP", description="Whether to send over TCP or UDP")
        port: Annotated[
            int,
            OutputSetting(),
            InForms(
                help="The network port that the server listens on. Leave it at 7890 "
                "unless you've changed it on the server.",
                advanced=True,
            ),
        ] = Field(
            7890,
            description="Port of the Open Pixel Control server",
            ge=1,
            le=65535,
        )
        channel: Annotated[
            int,
            OutputSetting(),
            InForms(
                help="Which of the server's outputs shows the colors. 0 is all of "
                "them.",
                advanced=True,
            ),
        ] = Field(
            0,
            description="Channel to send pixel data",
            ge=0,
            le=255,
            json_schema_extra={X_REQUIRED: True},
        )

    config = TypedConfig(Config)

    # Whether the server had stopped reading when the last connection closed.
    # Loop only.
    _stopped_reading = False

    @property
    @override
    def stays_black(self) -> bool:
        # As for the other packets (NativePacketDevice): it may be a WLED.
        return False

    def _validate_configuration(self) -> None:
        """Raise BadValue for more pixels than the protocol can send. Called with
        device_lock held."""
        udp = self.config.sync_mode == "UDP"
        most = MOST_PIXELS_UDP if udp else MOST_PIXELS_TCP
        if self.config.pixel_count > most:
            raise BadValue(
                Message(
                    "opc_too_many_pixels",
                    "Open Pixel Control supports at most {most} LEDs.",
                    most=most,
                ),
                v1_text="OPC frame exceeds UDP payload ceiling"
                if udp
                else "OPC frame exceeds its length field",
            )

    @override
    def config_updated(self, config: NetworkedDevice.Config) -> None:
        super().config_updated(config)
        if self._output_changed():
            self._validate_configuration()

    @override
    async def _connect_to(
        self, destination: IPv4Address, attempt: OpenAttempt
    ) -> OpcOutput:
        with self.device_lock:
            try:
                self._validate_configuration()
            except BadValue as error:  # stored before there was a check
                raise OutputUnsupported(str(error), told=error.told) from error
            config = self.config
            if config.sync_mode == "UDP":
                return ConnectionlessOutput(
                    self._make_sender(destination), self._supervisor, self.log_name
                )
        try:
            connection = await self._run_blocking(
                connect_to_server,
                destination,
                config.port,
                config.pixel_count,
                discard=socket.socket.close,
            )
        except OutputNotReady:
            # The server that hung is gone: the next one is another.
            self._stopped_reading = False
            raise
        return OpcTcpOutput(
            connection,
            destination,
            config.channel,
            stopped_reading=self._stopped_reading,
        )

    @override
    async def _disconnect(self, output: OpcOutput) -> None:
        await super()._disconnect(output)
        if isinstance(output, OpcTcpOutput):
            self._stopped_reading = output.stopped_reading

    def _make_sender(self, destination: IPv4Address) -> OPCSender:
        """The sender for UDP. Called with device_lock held."""
        return OPCSender(
            self.config.pixel_count,
            destination=destination,
            port=self.config.port,
            channel=self.config.channel,
        )
