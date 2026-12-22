"""The helper that starts a LedFx of a test's own."""

import socket
import sys
from pathlib import Path

import pytest

from tests.test_utilities.consts import PortPicker
from tests.test_utilities.running_ledfx import (
    RunningLedFx,
    lost_its_port,
    start_ledfx,
)

starts_ledfx = pytest.mark.skipif(
    sys.platform == "win32", reason="the tests that start LedFx run on POSIX only"
)

PRIVILEGED_PORT = 80
STOPS = "Shutting down - Failed to create HTTP server at port 8888: "
BIND = "error while attempting to bind on address ('0.0.0.0', 8888)"


class TakenPort:
    """Stands in for PortPicker.pick_port: always picks the same port."""

    def __init__(self, port: int) -> None:
        self.port = port

    def pick(self, max_tries: int = 10) -> int:
        return self.port


def binding_is_denied(port: int) -> bool:
    """Whether this user may not bind the port. A port in use answers that
    it is in use only to a user who may bind it."""
    with socket.socket() as probe:
        try:
            probe.bind(("0.0.0.0", port))
        except PermissionError:
            return True
        except OSError:
            return False
    return False


@pytest.mark.parametrize(
    "reason",
    [
        pytest.param(f"[Errno 98] {BIND}: address already in use.", id="Linux"),
        pytest.param(f"[Errno 48] {BIND}: address already in use.", id="macOS"),
        pytest.param(
            f"[Errno 10048] {BIND}: [winerror 10048] only one usage of each socket "
            "address (protocol/network address/port) is normally permitted.",
            id="Windows",
        ),
    ],
)
def test_a_lost_port_is_seen_on_every_system(reason: str) -> None:
    assert lost_its_port(f"[INFO] Starting\n[ERROR] {STOPS}{reason}\n")


@pytest.mark.parametrize(
    "line",
    [
        pytest.param(f"{STOPS}[Errno 13] {BIND}: permission denied.", id="denied"),
        pytest.param("DMX input: [Errno 98] address already in use", id="not its port"),
    ],
)
def test_another_error_is_not_a_lost_port(line: str) -> None:
    assert not lost_its_port(f"[INFO] Starting\n[ERROR] {line}\n")


@starts_ledfx
@pytest.mark.timeout(120)
def test_a_ledfx_that_cannot_bind_its_port_fails_with_its_log(tmp_path: Path) -> None:
    # Not a lost port: starting it again on another would hide the error.
    if not binding_is_denied(PRIVILEGED_PORT):
        pytest.skip(f"this user may bind port {PRIVILEGED_PORT} here")
    ledfx = RunningLedFx(tmp_path / "ledfx", PRIVILEGED_PORT)
    try:
        with pytest.raises(AssertionError, match="Errno 13"):
            ledfx.wait_for_its_port()
    finally:
        ledfx.kill()


@starts_ledfx
@pytest.mark.timeout(120)
def test_a_port_lost_on_every_try_fails_with_the_last_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with socket.socket() as other_process:
        other_process.bind(("0.0.0.0", 0))
        other_process.listen()
        taken = TakenPort(other_process.getsockname()[1])
        monkeypatch.setattr(PortPicker, "pick_port", taken.pick)

        with pytest.raises(pytest.fail.Exception, match="address already in use"):
            start_ledfx(tmp_path, max_tries=1)
