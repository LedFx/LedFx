"""The stand-in for an MQTT broker that other tests connect to."""

import socket
import sys

import pytest

from tests.test_utilities.loopback_broker import LoopbackBroker


async def test_a_stopped_broker_keeps_its_port_and_answers_nobody() -> None:
    """Tests run in several processes. The port of a stopped broker went to the next
    one, which accepted a client that should have found nobody."""
    broker = LoopbackBroker()
    await broker.start()
    broker.stop()

    with socket.socket() as other:
        if sys.platform != "win32":  # as asyncio's servers do
            other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        with pytest.raises(OSError):
            other.bind(("127.0.0.1", broker.port))
    with socket.socket() as client, pytest.raises(ConnectionRefusedError):
        client.connect(("127.0.0.1", broker.port))
