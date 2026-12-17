"""The IntegrationManager reads each integration's public active flag."""

from unittest.mock import MagicMock

import pytest

from ledfx.integrations import Integration, IntegrationManager
from tests.test_utilities.fake_ledfx import fake_ledfx


def integration(active: bool) -> MagicMock:
    """Only what the Integration class declares: its instance state (_active)
    is missing, so the manager must read the public property."""
    stand_in = MagicMock(spec=Integration)
    stand_in.active = active
    return stand_in


@pytest.fixture
def running() -> MagicMock:
    return integration(active=True)


@pytest.fixture
def stopped() -> MagicMock:
    return integration(active=False)


@pytest.fixture
def integrations(
    running: MagicMock, stopped: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> IntegrationManager:
    manager = IntegrationManager(fake_ledfx())
    monkeypatch.setattr(manager, "values", lambda: [running, stopped])
    return manager


async def test_activate_integrations_starts_only_the_active_ones(
    integrations: IntegrationManager, running: MagicMock, stopped: MagicMock
) -> None:
    await integrations.activate_integrations()

    running.activate.assert_awaited_once()
    stopped.activate.assert_not_awaited()


async def test_close_all_connections_stops_only_the_active_ones(
    integrations: IntegrationManager, running: MagicMock, stopped: MagicMock
) -> None:
    await integrations.close_all_connections()

    running.deactivate.assert_awaited_once()
    stopped.deactivate.assert_not_awaited()
