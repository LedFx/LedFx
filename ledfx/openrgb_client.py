"""An OpenRGBClient whose thread always ends, whatever the server does.

The library waits for the rest of an answer without end: when the server
closes the connection it reads nothing, again and again. A thread kept that way
keeps LedFx from exiting.
"""

import logging
import socket
import time

from openrgb import OpenRGBClient
from openrgb.network import NetworkClient
from openrgb.utils import (
    ControllerParsingError,
    OpenRGBDisconnected,
    PacketType,
)
from typing_extensions import Buffer, override

_LOGGER = logging.getLogger(__name__)

# Seconds a server has, from the connection on, to say which devices it has.
ANSWER_TIMEOUT_S = 15.0
# The most devices a server is believed to have: the library makes a list of
# the size it is told.
MAX_DEVICES = 1024
# The most that is read at once: the library asks for all that is announced.
_READ_SIZE = 65536


class _AnswerSocket(socket.socket):
    """The connection to a server, which it takes over from sock. Reading from
    it raises an error that the library knows, once the server has closed it or
    has used up its time."""

    def __init__(self, sock: socket.socket) -> None:
        super().__init__(sock.family, sock.type, sock.proto, sock.detach())
        # The library sends a request in two parts. TCP would hold back the
        # second until the first is acknowledged, some 40 ms for each device.
        self.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._answer_by = time.monotonic() + ANSWER_TIMEOUT_S

    def _limit_the_wait(self) -> None:
        left = self._answer_by - time.monotonic()
        if left <= 0:
            raise TimeoutError("the OpenRGB server took too long to answer")
        timeout = self.gettimeout()
        self.settimeout(left if timeout is None else min(timeout, left))

    @override
    def recv(self, bufsize: int, flags: int = 0, /) -> bytes:
        self._limit_the_wait()
        data = super().recv(min(bufsize, _READ_SIZE), flags)
        if not data:
            raise ConnectionResetError("the OpenRGB server closed the connection")
        return data

    @override
    def recv_into(self, buffer: Buffer, nbytes: int = 0, flags: int = 0) -> int:
        self._limit_the_wait()
        read = super().recv_into(buffer, nbytes, flags)
        if not read:
            raise ConnectionResetError("the OpenRGB server closed the connection")
        return read


class _Connection(NetworkClient):
    """The library's connection, over an _AnswerSocket."""

    _sock: _AnswerSocket | None = None

    @property
    @override
    def sock(self) -> _AnswerSocket | None:
        return self._sock

    @sock.setter
    @override
    def sock(self, sock: socket.socket | None) -> None:
        self._sock = None if sock is None else _AnswerSocket(sock)

    @override
    def read(self) -> None:
        try:
            super().read()
        except ControllerParsingError as error:
            # One device's description, such as a name that isn't UTF-8. It was
            # read to its end, so the answers after it are still good.
            _LOGGER.warning("Leaving out an OpenRGB device: %s", error)
        except Exception as error:
            # The library leaves it open for some errors.
            self.stop_connection()
            if isinstance(error, OSError):
                raise
            # When an answer breaks off, the library releases its lock twice,
            # a RuntimeError. What it can't parse raises all sorts of errors.
            raise OpenRGBDisconnected(
                "the server broke off its answer, or sent one that can't be read"
            ) from error


class EndingOpenRGBClient(OpenRGBClient):
    """Connects to the server at address and lists its devices, with None in
    the place of one whose description can't be read. Blocking, for
    little more than ANSWER_TIMEOUT_S at most. With protocol version 4 (the
    library's default) up to twice as long: when the server leaves the last
    request, for its plugins, unanswered, the library connects again."""

    def __init__(
        self,
        address: str,
        port: int,
        name: str = "openrgb-python",
        protocol_version: int | None = None,
    ) -> None:
        # In place of OpenRGBClient's, which makes a NetworkClient itself.
        self.device_num = 0
        self.devices = []
        self.profiles = []
        self.plugins = []
        self.address = address
        self.port = port
        self.name = name
        self.comms = _Connection(self._callback, address, port, name, protocol_version)
        self.update()

    @override
    def _callback(self, device: int, type: int, data: object) -> None:
        if type == PacketType.REQUEST_CONTROLLER_COUNT:
            assert isinstance(data, int)
            if data > MAX_DEVICES:
                raise ConnectionError(f"the OpenRGB server claims {data} devices")
        super()._callback(device, type, data)
