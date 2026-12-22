"""SharedUdpSocket shares one bound UDP socket per port between devices."""

import socket
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from ledfx.devices.utils.shared_udp_socket import SharedUdpSocket, UdpPortLease


def free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("", 0))
        return probe.getsockname()[1]


def is_open(lease: UdpPortLease) -> bool:
    return lease.shared.socket.fileno() != -1


def test_users_of_a_port_share_one_socket_until_the_last_releases_it() -> None:
    port = free_udp_port()
    first = SharedUdpSocket.acquire(port)
    second = SharedUdpSocket.acquire(port)
    assert second.shared is first.shared and first.shared.users == 2
    first.release()
    assert is_open(second) and second.shared.users == 1
    second.release()
    assert not is_open(second)
    # The port binds again for its next user.
    third = SharedUdpSocket.acquire(port)
    assert third.shared is not first.shared and is_open(third)
    third.release()


def test_a_release_after_the_last_one_does_nothing() -> None:
    port = free_udp_port()
    shared = SharedUdpSocket.acquire(port)
    shared.release()
    shared.release()
    successor = SharedUdpSocket.acquire(port)
    shared.release()
    assert is_open(successor) and successor.shared.users == 1
    successor.release()


def test_a_second_release_by_one_user_leaves_the_others_socket_open() -> None:
    port = free_udp_port()
    first = SharedUdpSocket.acquire(port)
    second = SharedUdpSocket.acquire(port)
    first.release()
    first.release()
    assert is_open(second)
    second.release()


def test_a_port_that_will_not_bind_raises_and_is_not_shared() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as taken:
        taken.bind(("", 0))
        port = taken.getsockname()[1]
        with pytest.raises(OSError):
            SharedUdpSocket.acquire(port)
    shared = SharedUdpSocket.acquire(port)
    assert shared.shared.users == 1
    shared.release()


class ReleaseRace:
    """The last user of a port releases it while another thread acquires
    it, both starting at once."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.last_user = SharedUdpSocket.acquire(port)
        self.start = threading.Barrier(2)

    def release(self) -> None:
        self.start.wait()
        self.last_user.release()

    def acquire(self) -> UdpPortLease:
        self.start.wait()
        return SharedUdpSocket.acquire(self.port)


def test_an_acquire_racing_the_last_release_gets_an_open_counted_socket() -> None:
    """Acquiring the port while its last user releases it must not lose
    the count: the new user holds an open socket, counted once."""
    port = free_udp_port()
    with ThreadPoolExecutor(max_workers=2) as pool:
        for _ in range(200):
            race = ReleaseRace(port)
            releasing = pool.submit(race.release)
            acquiring = pool.submit(race.acquire)
            second = acquiring.result(timeout=2)
            releasing.result(timeout=2)
            assert second.shared.users == 1 and is_open(second)
            second.release()
            assert not is_open(second)


def test_waiting_for_a_reply_never_makes_a_send_wait() -> None:
    """Frames go through the same socket meanwhile."""
    lease = SharedUdpSocket.acquire(free_udp_port())
    try:
        with pytest.raises(TimeoutError):
            lease.recvfrom(timeout=0.01)
        assert lease.shared.socket.gettimeout() == 0
    finally:
        lease.release()


def test_a_reply_that_comes_in_time_is_received() -> None:
    port = free_udp_port()
    lease = SharedUdpSocket.acquire(port)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as device:
            device.bind(("127.0.0.1", 0))
            timer = threading.Timer(0.05, device.sendto, (b"on", ("127.0.0.1", port)))
            timer.start()
            assert lease.recvfrom(timeout=5) == (b"on", device.getsockname())
            timer.join()
    finally:
        lease.release()
