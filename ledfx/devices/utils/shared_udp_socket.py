import asyncio
import selectors
import socket
import threading
import time
from typing import ClassVar, final

# Bytes of a received packet that are kept.
PACKET_SIZE = 1024


def send_when_there_is_room(
    udp: socket.socket, data: bytes, address: tuple[str, int], timeout: float
) -> None:
    """Send data through udp, a socket that never waits by itself. While its
    buffer is full (packets for a host that is gone wait there), wait up to
    timeout seconds for room, then raise BlockingIOError."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            udp.sendto(data, address)
            return
        except BlockingIOError:
            if not is_ready(udp, selectors.EVENT_WRITE, deadline):
                raise


def receive_in_time(
    udp: socket.socket, timeout: float
) -> tuple[bytes, tuple[str, int]]:
    """The next packet udp, a socket that never waits by itself, receives,
    and its sender. Raises TimeoutError if none comes within timeout
    seconds."""
    deadline = time.monotonic() + timeout
    while is_ready(udp, selectors.EVENT_READ, deadline):
        try:
            return udp.recvfrom(PACKET_SIZE)
        except BlockingIOError:
            pass  # the system dropped a damaged packet
    raise TimeoutError("no packet came in time")


def is_ready(udp: socket.socket, event: int, deadline: float) -> bool:
    """Wait until udp can be read (EVENT_READ) or written (EVENT_WRITE), or
    until time.monotonic() reaches deadline. Returns whether it can."""
    time_left = deadline - time.monotonic()
    if time_left <= 0:
        return False
    with selectors.DefaultSelector() as selector:
        selector.register(udp, event)
        return bool(selector.select(time_left))


# Final: acquire() hands every user of a port the one instance, so a
# subclass could not have instances of its own.
@final
class SharedUdpSocket:
    """One bound UDP socket per receive port, shared by every device that
    listens on that port, and closed when the last of them lets go.

    Govee devices all hear their replies on the same port, so they share
    the socket. Each user holds it through a UdpPortLease of its own,
    which acquire() returns: releasing a lease twice counts once, so no
    user can close the socket under another. Safe from any thread.
    """

    # The socket bound to each port, while it has users.
    _bound: ClassVar[dict[int, "SharedUdpSocket"]] = {}
    _bound_lock: ClassVar[threading.Lock] = threading.Lock()

    def __init__(self, port: int) -> None:
        """Bind a new socket to port. Use acquire(), which shares it."""
        self.port = port
        # How many leases hold it.
        self.users = 0
        # Held by the user that asks and waits for its answer, which would
        # else be read by another. Loop only.
        self.turn = asyncio.Lock()
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # A frame must not wait, nor fail, because a user waits for a reply.
        self.socket.setblocking(False)
        try:
            # Replies are filtered by sender on receipt, so any interface
            # will do. nosem: py/bind-socket-all-network-interfaces
            self.socket.bind(("", port))
        except OSError:
            self.socket.close()
            raise

    @classmethod
    def acquire(cls, port: int) -> "UdpPortLease":
        """A lease on the socket bound to port, bound now if it has no
        users. Raises OSError if the port will not bind."""
        with cls._bound_lock:
            shared = cls._bound.get(port)
            if shared is None:
                shared = cls(port)
                cls._bound[port] = shared
            shared.users += 1
            return UdpPortLease(shared)

    @classmethod
    async def wait_for_turn(cls, port: int) -> None:
        """Wait while a user of this port asks and waits for its answer. A search
        lets go of the port then, so another part of LedFx can bind it. Loop only."""
        shared = cls._bound.get(port)
        if shared is not None:
            async with shared.turn:
                pass

    def drop_user(self) -> None:
        """Count one lease fewer, and close the socket when none is left.
        Only UdpPortLease.release calls it, once per lease."""
        with SharedUdpSocket._bound_lock:
            self.users -= 1
            if self.users == 0:
                self.socket.close()
                del SharedUdpSocket._bound[self.port]


@final
class UdpPortLease:
    """One user's hold on a SharedUdpSocket: sends and receives through it
    until released. Safe from any thread."""

    def __init__(self, shared: SharedUdpSocket) -> None:
        self.shared = shared
        self._lock = threading.Lock()
        self._released = False

    def release(self) -> None:
        """Let go of the socket: it closes once every lease has let go. A
        second release of the same lease does nothing."""
        with self._lock:
            if self._released:
                return
            self._released = True
        self.shared.drop_user()

    @property
    def turn(self) -> asyncio.Lock:
        """Held while asking and waiting for the answer. Loop only."""
        return self.shared.turn

    def sendto(self, data: bytes, address: tuple[str, int], timeout: float = 0) -> None:
        """As send_when_there_is_room."""
        send_when_there_is_room(self.shared.socket, data, address, timeout)

    def recvfrom(self, timeout: float) -> tuple[bytes, tuple[str, int]]:
        """As receive_in_time."""
        return receive_in_time(self.shared.socket, timeout)
