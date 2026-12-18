"""SocketSingleton shares one bound UDP socket per port between devices."""

import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from ledfx.devices.utils.socket_singleton import SocketSingleton


def free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("", 0))
        return probe.getsockname()[1]


def test_a_new_reference_is_counted_before_the_last_one_closes() -> None:
    """Opening the port while its last user closes it must not lose the
    count: the new user keeps an open socket, counted once."""
    port = free_udp_port()
    first = SocketSingleton(port)
    opening_paused, resume_opening = threading.Event(), threading.Event()
    create_socket = SocketSingleton._create_socket

    def pause_while_opening(singleton: SocketSingleton) -> None:
        opening_paused.set()
        assert resume_opening.wait(2)
        create_socket(singleton)

    with (
        patch.object(SocketSingleton, "_create_socket", pause_while_opening),
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        opening = pool.submit(SocketSingleton, port)
        assert opening_paused.wait(2)
        closing = pool.submit(first.close)
        resume_opening.set()
        second = opening.result(timeout=2)
        closing.result(timeout=2)

    assert SocketSingleton._ref_counts[port] == 1
    assert second.udp_server.fileno() != -1
    second.close()
    assert port not in SocketSingleton._instances
