"""Ports for the LedFx that tests start, and for tests that close a port and open
the same one again."""

import secrets
import socket

# Below the ports that Linux (from 32768 on), macOS and Windows (both from
# 49152 on) hand to a program that asks for any free one.
FIRST_PORT = 10_001
LAST_PORT = 32_000


def port_of_its_own() -> int:
    """A port that is free for TCP and UDP, and stays so until the test opens it,
    and while it has it closed. One from the system (bind to 0, aiohttp's unused_port) can go to
    another test process as soon as it is closed."""
    for _ in range(100):
        # Not from random: test processes that seed it alike would all take the
        # same port.
        port = FIRST_PORT + secrets.randbelow(LAST_PORT - FIRST_PORT + 1)
        if _is_free(port):
            return port
    raise AssertionError(f"no free port from {FIRST_PORT} to {LAST_PORT}")


def _is_free(port: int) -> bool:
    for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
        with socket.socket(socket.AF_INET, kind) as probe:
            try:
                probe.bind(("", port))
            except OSError:
                return False
    return True
