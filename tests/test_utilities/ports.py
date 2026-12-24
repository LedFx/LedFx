"""Ports for the LedFx that tests start, and for tests that close a port and open
the same one again."""

import os
import secrets
import socket
import sys

# Below the ports that a program gets that asks for any free one: from 32768 on with
# Linux, and from 49152 on with macOS and Windows, but from 16384 on with some Windows.
FIRST_PORT = 10_001
LAST_PORT = 16_383 if sys.platform == "win32" else 32_000

_given: set[int] = set()


def port_of_its_own() -> int:
    """A port that is free for TCP and UDP, and stays so until the test opens it,
    and while it has it closed. Each call gives another one. One from the system
    (bind to 0, aiohttp's unused_port) can go to another test process as soon as it
    is closed."""
    ports = _ports_of_this_worker()
    for _ in range(100):
        # Not from random: test processes that seed it alike would all take the
        # same port.
        port = secrets.choice(ports)
        if port not in _given and _is_free(port):
            _given.add(port)
            return port
    raise AssertionError(f"no free port from {FIRST_PORT} to {LAST_PORT}")


def _ports_of_this_worker() -> range:
    """No other worker of this pytest-xdist run picks one of them."""
    worker = int(os.environ.get("PYTEST_XDIST_WORKER", "gw0").removeprefix("gw"))
    workers = int(os.environ.get("PYTEST_XDIST_WORKER_COUNT", "1"))
    return range(FIRST_PORT + worker, LAST_PORT + 1, workers)


def _is_free(port: int) -> bool:
    for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
        with socket.socket(socket.AF_INET, kind) as probe:
            if sys.platform == "win32":
                # Windows lets this bind beside a server on 127.0.0.1 otherwise.
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                probe.bind(("", port))
            except OSError:
                return False
    return True
