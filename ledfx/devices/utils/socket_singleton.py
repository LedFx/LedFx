import socket
from threading import Lock
from typing import ClassVar, final


# Final: every user of a port gets the one instance, so a subclass could
# not have instances of its own.
@final
class SocketSingleton:
    """One bound UDP socket per receive port, shared by every device that
    opens that port, and closed when the last of them closes it.

    Govee devices all hear their replies on the same port, so they share
    the socket. Opening and closing are safe from any thread.
    """

    _instances: ClassVar[dict[int, "SocketSingleton"]] = {}
    # How many users hold each port's socket open.
    _ref_counts: ClassVar[dict[int, int]] = {}
    _lock = Lock()

    recv_port: int
    udp_server: socket.socket

    def __new__(cls, recv_port: int) -> "SocketSingleton":
        """The shared socket for recv_port, bound on first use, with this
        caller counted as one more user.

        The lookup, the bind and the count happen under one lock, so a
        close by the last other user cannot run between them.
        """
        with cls._lock:
            instance = cls._instances.get(recv_port)
            if instance is None:
                instance = super().__new__(cls)
                instance.recv_port = recv_port
                cls._instances[recv_port] = instance
                cls._ref_counts[recv_port] = 0
            instance._create_socket()
            cls._ref_counts[recv_port] += 1
            return instance

    def _create_socket(self) -> None:
        """Bind the port's socket, unless it is already bound."""
        if hasattr(self, "udp_server"):
            return
        self.udp_server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # disable CodeQL warning. We will filter against active instances on receipt of packets
        # Active instance endpoints can be added at any time post bind.
        # nosem: py/bind-socket-all-network-interfaces
        self.udp_server.bind(("", self.recv_port))

    def close(self) -> None:
        """Count one user fewer, and close the socket when none is left."""
        with SocketSingleton._lock:
            if SocketSingleton._instances.get(self.recv_port) is not self:
                return  # already closed by its last user
            SocketSingleton._ref_counts[self.recv_port] -= 1
            if SocketSingleton._ref_counts[self.recv_port] <= 0:
                self.udp_server.close()
                del SocketSingleton._instances[self.recv_port]
                del SocketSingleton._ref_counts[self.recv_port]

    def sendto(self, data: bytes, address: tuple[str, int]) -> None:
        self.udp_server.sendto(data, address)

    def recvfrom(self, buffer_size: int = 1024) -> tuple[bytes, tuple[str, int]]:
        return self.udp_server.recvfrom(buffer_size)

    def settimeout(self, timeout: float | None) -> None:
        self.udp_server.settimeout(timeout)
