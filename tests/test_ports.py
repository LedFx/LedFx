"""The ports that tests get from port_of_its_own."""

import socket
from unittest.mock import MagicMock

import pytest

from tests.test_utilities import ports


@pytest.mark.parametrize("kind", [socket.SOCK_STREAM, socket.SOCK_DGRAM])
@pytest.mark.parametrize("address", ["127.0.0.1", ""])
def test_a_port_that_something_has_is_not_free(
    kind: socket.SocketKind, address: str
) -> None:
    """Windows can let two programs have one port, at different addresses."""
    port = ports.port_of_its_own()
    with socket.socket(socket.AF_INET, kind) as other:
        other.bind((address, port))
        assert not ports._is_free(port)
    assert ports._is_free(port)


def test_no_port_is_given_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    """A test can ask for two before it opens the first."""
    monkeypatch.setattr(ports, "_given", set[int]())
    monkeypatch.setattr(ports, "_ports_of_this_worker", lambda: range(20_001, 20_004))
    monkeypatch.setattr(ports, "_is_free", MagicMock(return_value=True))
    assert {ports.port_of_its_own() for _ in range(3)} == {20_001, 20_002, 20_003}


def test_no_two_workers_pick_the_same_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTEST_XDIST_WORKER_COUNT", "4")
    picked: list[int] = []
    for worker in ("gw0", "gw1", "gw2", "gw3"):
        monkeypatch.setenv("PYTEST_XDIST_WORKER", worker)
        picked.extend(ports._ports_of_this_worker())
    assert sorted(picked) == list(range(ports.FIRST_PORT, ports.LAST_PORT + 1))
