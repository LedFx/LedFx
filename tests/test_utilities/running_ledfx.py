"""A LedFx process of a test's own."""

import re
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
# What LedFx logs when another process has its port. The number is EADDRINUSE
# on Linux, macOS and Windows; the words after it differ.
PORT_TAKEN = re.compile(
    r"Failed to create HTTP server at port \d+: \[Errno (98|48|10048)\]"
)


def lost_its_port(log: str) -> bool:
    """Whether LedFx stopped because another process has its port."""
    return PORT_TAKEN.search(log) is not None


class RunningLedFx:
    """LedFx started as a command, with its log in a file."""

    def __init__(self, folder: Path, port: int, log_level: str = "-v") -> None:
        folder.mkdir()
        self.port = port
        self._log_path = folder / "ledfx.log"
        with open(self._log_path, "wb") as log:
            self.process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "tests.test_utilities.guarded_ledfx",
                    "--offline",
                    "-p",
                    str(self.port),
                    "--port_secure",
                    str(PortPicker.pick_port()),
                    "-c",
                    str(folder / "config"),
                    log_level,
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
            )

    def log(self) -> str:
        return self._log_path.read_text(errors="replace")

    def wait_for_its_port(self) -> bool:
        """Wait until LedFx listens on its port. False if it stopped because
        another process had taken the port; any other stop fails the test."""
        deadline = time.monotonic() + START_TIMEOUT
        while LISTENING not in self.log():
            if self.process.poll() is not None:
                assert lost_its_port(self.log()), self.log()
                return False
            assert time.monotonic() < deadline, f"LedFx did not start\n{self.log()}"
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
            assert time.monotonic() < deadline, f"LedFx did not answer\n{self.log()}"
            time.sleep(0.2)

    def kill(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait()


def start_ledfx(
    folder: Path, max_tries: int = 3, log_level: str = "-v"
) -> RunningLedFx:
    """Start LedFx and wait until it answers. The caller kills it.

    Another process can take a free port before LedFx binds it, so a LedFx
    that lost its port is started again on another."""
    last_log = ""
    for attempt in range(max_tries):
        ledfx = RunningLedFx(
            folder / f"ledfx-{attempt}", PortPicker.pick_port(), log_level
        )
        try:
            if ledfx.wait_for_its_port():
                ledfx.wait_until_it_answers()
                return ledfx
        except BaseException:
            ledfx.kill()
            raise
        last_log = ledfx.log()
    pytest.fail(f"LedFx lost its port {max_tries} times. The last log:\n{last_log}")
