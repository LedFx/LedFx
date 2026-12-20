"""A LedFx process of a test's own."""

import subprocess
import sys
import time
from pathlib import Path

import pytest
import requests

from tests.test_utilities.consts import PortPicker

START_TIMEOUT = 60.0
# What LedFx logs once its port is its own.
LISTENING = "Started webinterface at"


class RunningLedFx:
    """LedFx started as a command, with its log in a file."""

    def __init__(self, folder: Path) -> None:
        folder.mkdir()
        self.port = PortPicker.pick_port()
        self._log_path = folder / "ledfx.log"
        with open(self._log_path, "wb") as log:
            self.process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "ledfx",
                    "--offline",
                    "-p",
                    str(self.port),
                    "--port_secure",
                    str(PortPicker.pick_port()),
                    "-c",
                    str(folder / "config"),
                    "-v",
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
            )

    def log(self) -> str:
        return self._log_path.read_text(errors="replace")

    def has_its_port(self) -> bool:
        """Wait until LedFx listens on its port. False if it stopped because
        another process had taken the port."""
        deadline = time.monotonic() + START_TIMEOUT
        while LISTENING not in self.log():
            if self.process.poll() is not None:
                assert "Failed to create HTTP server at port" in self.log(), self.log()
                return False
            assert time.monotonic() < deadline, "LedFx did not start"
            time.sleep(0.2)
        return True

    def wait_until_it_answers(self) -> None:
        deadline = time.monotonic() + START_TIMEOUT
        while True:
            assert self.process.poll() is None, self.log()
            try:
                if requests.get(f"http://127.0.0.1:{self.port}/api/info", timeout=2).ok:
                    return
            except requests.RequestException:
                pass
            assert time.monotonic() < deadline, "LedFx did not answer"
            time.sleep(0.2)

    def kill(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait()


def start_ledfx(folder: Path, max_tries: int = 3) -> RunningLedFx:
    """Start LedFx and wait until it answers. The caller kills it.

    Another process can take a free port before LedFx binds it, so a LedFx
    that lost its port is started again on another."""
    for attempt in range(max_tries):
        ledfx = RunningLedFx(folder / f"ledfx-{attempt}")
        try:
            if ledfx.has_its_port():
                ledfx.wait_until_it_answers()
                return ledfx
        except BaseException:
            ledfx.kill()
            raise
    pytest.fail(f"LedFx lost its port {max_tries} times")
