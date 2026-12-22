"""LedFx's stop closes the integrations' connections, and waits a moment for it.

An in-place restart starts another core in the same process, so a connection
left open would live on beside the new one."""

import asyncio
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from typing_extensions import override

from ledfx.configuration.models import AudioConfig
from ledfx.integrations import Integration
from tests.test_audio_config_change_stream import opens
from tests.test_audio_restart import RESTART, StartedCore, config_dir, configure, run

__all__ = ["config_dir", "opens"]  # fixtures

pytestmark = pytest.mark.usefixtures("opens")


class Connection:
    """What an integration has open. Its close takes this many seconds."""

    def __init__(self, close_takes: float) -> None:
        self._close_takes = close_takes
        self.retired = False  # the integration connects no more
        self.retired_before_the_close = False
        self.closed = False
        self.cut_off = False

    def retire(self) -> None:
        self.retired = True

    async def close(self) -> None:
        self.retired_before_the_close = self.retired
        try:
            await asyncio.sleep(self._close_takes)
        except asyncio.CancelledError:
            self.cut_off = True
            raise
        self.closed = True


class CoreWithAnIntegration(StartedCore):
    """A core with one integration that is switched on."""

    connection: Connection

    @override
    async def when_started(self) -> None:
        integration = MagicMock(spec=Integration)
        integration.active = True
        integration.name = "desk"
        integration.retire = self.connection.retire
        integration.deactivate_and_wait = self.connection.close
        self.integrations._objects["desk"] = integration


def stop_with(connection: Connection, config_dir: Path) -> float:
    """Start a core with this connection and stop it. Returns how long the core
    ran, in seconds."""
    configure(config_dir, always_on=False, audio=AudioConfig())
    core = CoreWithAnIntegration(str(config_dir), offline_mode=True)
    core.connection = connection
    began = time.monotonic()
    assert run(core) == RESTART
    assert asyncio.all_tasks(core.loop) == set()  # none is left on a closed loop
    return time.monotonic() - began


def test_a_stop_waits_until_the_connections_are_closed(config_dir: Path) -> None:
    """Nothing else keeps this stop: before, it was over first."""
    connection = Connection(close_takes=0.1)
    stop_with(connection, config_dir)
    assert connection.closed
    assert connection.retired_before_the_close


def test_a_connection_that_does_not_close_does_not_hold_up_the_stop(
    config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.core.INTEGRATIONS_CLOSE_SECONDS", 0.05)
    # The manager's own limit would end this stop too, only later.
    monkeypatch.setattr("ledfx.integrations.CLOSE_TIMEOUT", 60)
    connection = Connection(close_takes=60)
    assert stop_with(connection, config_dir) < 10
    assert connection.cut_off
