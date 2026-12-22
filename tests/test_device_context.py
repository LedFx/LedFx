"""DeviceContext (ledfx/devices/context.py): what a device may use of the
core, built once by the core and shared by every device."""

import asyncio
import logging
import threading
from ipaddress import IPv4Address

import pytest

from ledfx.configuration.models import DeviceEntry, LedFxConfig
from ledfx.devices.context import CoreSettings
from ledfx.devices.dummy import DummyDevice
from tests.test_utilities.device_context import (
    device_context,
    device_context_parts,
)


class ConfigHolder:
    """A core as CoreSettings reads it: its config, replaced by an import."""

    def __init__(self, config: LedFxConfig) -> None:
        self.config = config


def test_settings_are_read_from_the_cores_current_config() -> None:
    core = ConfigHolder(LedFxConfig.model_validate({"flush_on_deactivate": False}))
    settings = CoreSettings(core)
    assert settings.flush_on_deactivate is False
    core.config = LedFxConfig.model_validate(
        {"flush_on_deactivate": True, "create_segments": True}
    )
    assert settings.flush_on_deactivate is True
    assert settings.create_segments is True


async def test_a_saved_device_config_reaches_its_stored_entry() -> None:
    parts = device_context_parts()
    stored = DeviceEntry(
        id="strip", type="dummy", config={"name": "strip", "pixel_count": 1}
    )
    parts.entries.by_id["strip"] = stored
    parts.context.save_device_config(
        "strip", DummyDevice.Config.model_validate({"name": "strip", "pixel_count": 4})
    )
    assert stored.config["pixel_count"] == 4
    assert parts.entries.saves_requested == 1


async def test_a_device_saves_nothing_into_an_imported_config() -> None:
    parts = device_context_parts()
    imported = DeviceEntry(id="strip", type="dummy", config={"name": "imported"})
    parts.entries.by_id["strip"] = imported
    parts.entries.replaced = True
    parts.context.save_device_config(
        "strip", DummyDevice.Config.model_validate({"name": "strip", "pixel_count": 4})
    )
    parts.context.save_hardware_id("strip", "aabbccddeeff")
    assert imported.config == {"name": "imported"}
    assert imported.hardware_id is None
    assert parts.entries.saves_requested == 0


async def test_a_device_with_no_stored_entry_saves_nothing() -> None:
    parts = device_context_parts()
    parts.context.save_device_config(
        "new", DummyDevice.Config.model_validate({"name": "new"})
    )
    assert parts.entries.saves_requested == 0


async def test_a_cancelled_blocking_call_is_waited_for() -> None:
    context = device_context()
    started, release = threading.Event(), threading.Event()
    finished: list[str] = []

    def blocking() -> None:
        started.set()
        assert release.wait(2)
        finished.append("done")

    waiter = asyncio.ensure_future(context.run_blocking(blocking))
    assert await asyncio.to_thread(started.wait, 2)
    waiter.cancel()
    await asyncio.sleep(0.05)
    assert not waiter.done()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    assert finished == ["done"]


async def test_a_cancel_that_lands_before_the_call_fails_still_cancels(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The waiter is cancelled while the call runs, then the call raises:
    the waiter ends cancelled, so whoever cancelled it sees it stop, and
    the call's error is logged at debug."""
    context = device_context()
    started, release = threading.Event(), threading.Event()

    def failing_after_release() -> None:
        started.set()
        assert release.wait(2)
        raise OSError("network is unreachable")

    waiter = asyncio.ensure_future(context.run_blocking(failing_after_release))
    assert await asyncio.to_thread(started.wait, 2)
    waiter.cancel()
    await asyncio.sleep(0.05)
    release.set()
    with (
        caplog.at_level(logging.DEBUG, logger="ledfx.devices.context"),
        pytest.raises(asyncio.CancelledError),
    ):
        await waiter
    assert "network is unreachable" in caplog.text


async def test_a_failing_call_raises_its_error_when_not_cancelled() -> None:
    context = device_context()

    def failing() -> None:
        raise OSError("network is unreachable")

    with pytest.raises(OSError, match="unreachable"):
        await context.run_blocking(failing)


async def test_an_address_looks_up_as_itself() -> None:
    context = device_context()
    assert await context.look_up("127.0.0.1") == IPv4Address("127.0.0.1")
