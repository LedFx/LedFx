"""An OpenRGBClient whose thread always ends, whatever the server does.

The library waits for the rest of an answer without end: when the server
closes the connection it reads nothing, again and again. A thread kept that way
keeps LedFx from exiting.
"""

import logging
import math
import socket
import threading
import time
from collections.abc import Callable
from typing import TypeVar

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
# Seconds until a client that is told to stop does so.
STOP_WITHIN_S = 0.2
# The most devices a server is believed to have: the library makes a list of
# the size it is told.
MAX_DEVICES = 1024
# The most that is read at once: the library asks for all that is announced.
_READ_SIZE = 65536

T = TypeVar("T")


class _AnswerSocket(socket.socket):
    """The connection to a server, which it takes over from sock. Reading from
    it raises an OSError, once the server has closed it or has used up its time,
    or once stop is set."""

    def __init__(self, sock: socket.socket, stop: threading.Event) -> None:
        super().__init__(sock.family, sock.type, sock.proto, sock.detach())
        # The library sends a request in two parts. TCP would hold back the
        # second until the first is acknowledged, some 40 ms for each device.
        self.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._answer_by = time.monotonic() + ANSWER_TIMEOUT_S
        self._stop = stop

    def _wait_for(self, read: Callable[[], T]) -> T:
        """What read gives. It waits in short turns, to see a stop in time."""
        timeout = self.gettimeout()
        patience = math.inf if timeout is None else timeout
        give_up_at = min(self._answer_by, time.monotonic() + patience)
        try:
            while not self._stop.is_set():
                left = give_up_at - time.monotonic()
                if left <= 0:
                    raise TimeoutError("the OpenRGB server took too long to answer")
                self.settimeout(min(left, STOP_WITHIN_S))
                try:
                    return read()
                except TimeoutError:
                    continue
        finally:
            self.settimeout(timeout)
        raise ConnectionAbortedError("nobody waits for the OpenRGB server any more")

    @override
    def recv(self, bufsize: int, flags: int = 0, /) -> bytes:
        read = super().recv
        data = self._wait_for(lambda: read(min(bufsize, _READ_SIZE), flags))
        if not data:
            raise ConnectionResetError("the OpenRGB server closed the connection")
        return data

    @override
    def recv_into(self, buffer: Buffer, nbytes: int = 0, flags: int = 0) -> int:
        read = super().recv_into
        size = self._wait_for(lambda: read(buffer, nbytes, flags))
        if not size:
            raise ConnectionResetError("the OpenRGB server closed the connection")
        return size

    def has_something_to_say(self) -> bool:
        """Whether the server has sent something that nobody asked for. Doesn't wait,
        and leaves it to be read. Of a closed connection, the next send tells."""
        timeout = self.gettimeout()
        self.settimeout(0)
        try:
            return bool(super().recv(1, socket.MSG_PEEK))
        except OSError:
            return False
        finally:
            self.settimeout(timeout)


class _Connection(NetworkClient):
    """The library's connection, over an _AnswerSocket."""

    _sock: _AnswerSocket | None = None

    def __init__(
        self,
        update_callback: Callable[[int, int, object], None],
        address: str,
        port: int,
        name: str,
        protocol_version: int | None,
        stop: threading.Event,
    ) -> None:
        self._stop = stop  # first, as the library's connects
        super().__init__(update_callback, address, port, name, protocol_version)

    @property
    @override
    def sock(self) -> _AnswerSocket | None:
        return self._sock

    @sock.setter
    @override
    def sock(self, sock: socket.socket | None) -> None:
        self._sock = None if sock is None else _AnswerSocket(sock, self._stop)

    @override
    def send_header(
        self,
        device_id: int,
        packet_type: PacketType,
        packet_size: int,
        release_lock: bool = True,
    ) -> None:
        # The library releases its lock when it has read the answer to the last
        # request. What came wasn't one, and it would wait 10 s for the lock.
        if self.lock.locked():
            self.stop_connection()
            raise OpenRGBDisconnected("what answers there is no OpenRGB server")
        super().send_header(device_id, packet_type, packet_size, release_lock)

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


class TooManyDevices(ConnectionError):
    """The server answered with more devices than LedFx reads."""


class EndingOpenRGBClient(OpenRGBClient):
    """Connects to the server at address and lists its devices, with None in
    the place of one whose description can't be read. Blocking, for
    little more than ANSWER_TIMEOUT_S at most. With protocol version 4 (the
    library's default) up to twice as long: when the server leaves the last
    request, for its plugins, unanswered, the library connects again.
    Setting stop, from any thread, ends it with an OSError: at once, or within a
    second while it still connects."""

    def __init__(
        self,
        address: str,
        port: int,
        name: str = "openrgb-python",
        protocol_version: int | None = None,
        stop: threading.Event | None = None,
    ) -> None:
        # In place of OpenRGBClient's, which makes a NetworkClient itself.
        self.device_num = 0
        self.devices = []
        self.profiles = []
        self.plugins = []
        self.plugin_list_unanswered = False
        self.address = address
        self.port = port
        self.name = name
        self.comms = _Connection(
            self._callback,
            address,
            port,
            name,
            protocol_version,
            threading.Event() if stop is None else stop,
        )
        self.update()

    @override
    def _callback(self, device: int, type: int, data: object) -> None:
        if type == PacketType.REQUEST_CONTROLLER_COUNT:
            assert isinstance(data, int)
            if data > MAX_DEVICES:
                raise TooManyDevices(f"the OpenRGB server claims {data} devices")
        super()._callback(device, type, data)
