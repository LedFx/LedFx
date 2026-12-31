"""What the DeviceManager does for the API with one device: change its
config, look its address up again, ping it."""

import asyncio
import logging
from collections.abc import AsyncIterator
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from icmplib import Host as PingResult
from pydantic import BaseModel, ValidationError

from ledfx.devices import Device, DeviceManager, NetworkedDevice
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.errors import Conflict, NotReady
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.sentences import refused_with
from tests.test_utilities.virtuals_core import install_virtuals, stop_virtuals

CONFIG: dict[str, object] = {
    "devices": [
        {
            "id": "desk",
            "type": "dummy",
            "config": {"name": "Desk", "pixel_count": 10},
        },
        {
            "id": "strip",
            "type": "ddp",
            "config": {"name": "Strip", "ip_address": "strip.test"},
        },
        {
            "id": "matrix",
            "type": "wled",
            "config": {"name": "Matrix", "ip_address": "matrix.test"},
        },
    ]
}


@pytest.fixture
async def core() -> AsyncIterator[MagicMock]:
    """A core with a real DeviceManager, loaded from CONFIG."""
    core = install_virtuals(fake_ledfx(CONFIG))
    core.loop = asyncio.get_running_loop()
    core.devices = DeviceManager(core, context_of_core(core))
    core.devices.create_from_config(core.config.devices)
    core.config_store.request_save.reset_mock()
    yield core
    stop_virtuals(core)
    await core.devices.async_shutdown_devices()


def device_of(core: MagicMock, device_id: str) -> Device:
    device = core.devices.get(device_id)
    assert device is not None
    return device


def stored_config(core: MagicMock, device_id: str) -> dict[str, object]:
    return core.config_store.device_entry(device_id).config


async def test_an_update_stores_the_whole_config_and_asks_for_a_save(
    core: MagicMock,
) -> None:
    desk = device_of(core, "desk")
    core.devices.update_device_config(desk, {"center_offset": 2})
    assert stored_config(core, "desk") == desk.config.as_dict()
    assert stored_config(core, "desk")["center_offset"] == 2
    assert stored_config(core, "desk")["pixel_count"] == 10
    core.config_store.request_save.assert_called_once()


async def test_a_refused_update_stores_nothing(core: MagicMock) -> None:
    before = dict(stored_config(core, "desk"))
    with pytest.raises(ValidationError):
        core.devices.update_device_config(device_of(core, "desk"), {"pixel_count": 0})
    assert stored_config(core, "desk") == before
    core.config_store.request_save.assert_not_called()


@pytest.mark.parametrize(("device_id", "lookups"), [("matrix", 1), ("strip", 0)])
async def test_only_a_wled_looks_its_address_up_again(
    core: MagicMock, device_id: str, lookups: int
) -> None:
    with patch.object(NetworkedDevice, "resolve_address", AsyncMock()) as resolve:
        await core.devices.refresh_address(device_of(core, device_id))
    assert resolve.await_count == lookups


async def test_a_ping_goes_to_the_address_the_host_resolves_to(
    core: MagicMock,
) -> None:
    answer = PingResult("192.0.2.7", 3, [1.0, 2.0, 3.0])
    with (
        patch(
            "ledfx.devices.context.look_up",
            AsyncMock(return_value=IPv4Address("192.0.2.7")),
        ),
        patch("ledfx.devices.async_ping", AsyncMock(return_value=answer)) as ping,
    ):
        assert await core.devices.ping_device(device_of(core, "strip")) is answer
    ping.assert_awaited_once_with(
        address="192.0.2.7", count=10, interval=1.0, privileged=False, timeout=0.5
    )


async def test_a_host_that_does_not_resolve_is_not_pinged(core: MagicMock) -> None:
    unresolved = OutputNotReady("strip.test did not resolve")
    with (
        patch("ledfx.devices.context.look_up", AsyncMock(side_effect=unresolved)),
        patch("ledfx.devices.async_ping") as ping,
        refused_with(NotReady, "address_not_found"),
    ):
        await core.devices.ping_device(device_of(core, "strip"))
    ping.assert_not_called()


async def test_a_device_without_an_address_cannot_be_pinged(core: MagicMock) -> None:
    with refused_with(Conflict, "device_without_address"):
        await core.devices.ping_device(device_of(core, "desk"))


class PanelReply(BaseModel):
    token: int


async def test_a_device_that_fails_to_set_up_at_startup_is_warned_about(
    core: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    """Whatever it raises, with the device's name, and without the values
    a device answered with: they can hold a token."""
    failures: list[Exception] = [ConnectionError("the bridge did not answer")]
    try:
        PanelReply.model_validate({"token": "secret-token"})
    except ValidationError as error:
        failures.append(error)
    strip, matrix = device_of(core, "strip"), device_of(core, "matrix")
    with (
        patch.object(strip, "async_initialize", AsyncMock(side_effect=failures[0])),
        patch.object(matrix, "async_initialize", AsyncMock(side_effect=failures[1])),
        caplog.at_level(logging.WARNING),
    ):
        await core.devices.async_initialize_devices()
    assert "Strip" in caplog.text and "the bridge did not answer" in caplog.text
    assert "Matrix" in caplog.text
    assert "secret-token" not in caplog.text
