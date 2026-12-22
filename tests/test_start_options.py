"""What --pause-all and --host mean to a LedFx that starts."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock

import pytest

from ledfx.core import LedFxCore
from ledfx.silence_scene import StartupRecoveryOutcome
from tests.test_utilities.virtuals_core import running_core


@pytest.fixture
def lights(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


@pytest.mark.parametrize("a_client_paused_first", [False, True])
async def test_pause_all_leaves_the_lights_paused(
    lights: MagicMock, a_client_paused_first: bool
) -> None:
    """The API answers before the start is done, so a client can be first."""
    core = object.__new__(LedFxCore)
    core.virtuals = lights.virtuals
    core.silence_scene = MagicMock(
        recover_startup=AsyncMock(return_value=StartupRecoveryOutcome.RECOVERED)
    )
    if a_client_paused_first:
        core.virtuals.set_paused(True)

    await core._start_output(pause_all=True)

    assert core.virtuals.paused
