import asyncio
import socket
import threading
from typing import ClassVar, final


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

    def sendto(self, data: bytes, address: tuple[str, int]) -> None:
        self.shared.socket.sendto(data, address)

    def recvfrom(self, buffer_size: int = 1024) -> tuple[bytes, tuple[str, int]]:
        return self.shared.socket.recvfrom(buffer_size)

    def settimeout(self, timeout: float | None) -> None:
        self.shared.socket.settimeout(timeout)
