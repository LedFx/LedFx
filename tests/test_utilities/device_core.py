"""A fake core on the running loop with the real device and virtual managers."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from unittest.mock import MagicMock

import pytest

from ledfx.devices import DeviceManager
from ledfx.virtuals import Virtual
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import (
    deliver_events,
    install_virtuals,
    no_render,
    stop_virtuals,
)


@asynccontextmanager
async def core_with_devices(
    monkeypatch: pytest.MonkeyPatch, settings: dict[str, object] | None = None
) -> AsyncIterator[MagicMock]:
    """Devices can be added to it; its virtuals render nothing. Leaving the
    block shuts the devices down."""
    monkeypatch.setattr(Virtual, "draw_frame", no_render)
    core = fake_ledfx(settings)
    deliver_events(core)
    core.thread_executor = None  # the loop's own
    install_virtuals(core)
    core.devices = DeviceManager(core, context_of_core(core))
    try:
        yield core
    finally:
        stop_virtuals(core)
        await core.devices.async_shutdown_devices()
