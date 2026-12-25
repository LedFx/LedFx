"""The stand-in for an MQTT broker that other tests connect to."""

import socket

import pytest

from tests.test_utilities.loopback_broker import LoopbackBroker
from tests.test_utilities.ports import FIRST_PORT, LAST_PORT


async def test_nobody_answers_at_the_port_of_a_stopped_broker() -> None:
    """Tests run in several processes. A port from the system can go to a server of
    another one at any moment, which then accepts the broker's client."""
    broker = LoopbackBroker()
    await broker.start()
    broker.stop()

    assert FIRST_PORT <= broker.port <= LAST_PORT
    with socket.socket() as client, pytest.raises(ConnectionRefusedError):
        client.connect(("127.0.0.1", broker.port))
