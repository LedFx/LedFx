"""NanoleafDevice.async_initialize reads the panel's token, info and LED
count through its HTTP session, awaited on the event loop.

Each call has a timeout, so an unreachable panel can't hang startup (#1952).
"""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from ledfx.devices import NetworkedDevice
from ledfx.devices.nanoleaf import NanoleafDevice
from ledfx.messages import BadValue
from tests.test_utilities.device_context import device_context
from tests.test_utilities.fake_nanoleaf import FakeNanoleaf, running_nanoleaf
from tests.test_utilities.sentences import refused_with

PANELS = {"layout": {"positionData": [{"x": 0, "y": 0, "panelId": 7}]}}


def _device(panel: FakeNanoleaf, auth_token: str) -> NanoleafDevice:
    config = NanoleafDevice.Config.model_validate(
        {
            "name": "panels",
            "ip_address": "127.0.0.1",
            "port": panel.port,
            "auth_token": auth_token,
        }
    )
    return NanoleafDevice(device_context(), config)


@pytest.mark.parametrize(
    "info",
    [{"model": "NL22", "panelLayout": PANELS}, {"model": "NL67"}],
    ids=["panel-layout", "length-fallback"],
)
async def test_setup_reads_the_token_info_and_led_count(
    info: dict[str, object],
) -> None:
    async with running_nanoleaf(info) as panel:
        device = _device(panel, auth_token="")
        with (
            patch.object(NetworkedDevice, "async_initialize", AsyncMock()),
            # Applying the fetched config opens the output; not under test.
            patch.object(NanoleafDevice, "update_config") as update_config,
            patch.object(NanoleafDevice, "activate"),
        ):
            await device.async_initialize()
            await device.async_shutdown()

    paths = [(request.method, request.path) for request in panel.requests]
    expected = [("POST", "/api/v1/new"), ("GET", "/api/v1/token")]
    if "panelLayout" not in info:
        expected.append(("GET", "/api/v1/token/length"))
    assert paths == expected
    fetched = update_config.call_args_list[-1].args[0]
    assert fetched["pixel_count"] == (1 if "panelLayout" in info else 3)


async def test_an_info_timeout_is_a_value_error() -> None:
    async with running_nanoleaf({"model": "NL22"}) as panel:
        panel.release_info.clear()
        device = _device(panel, auth_token="token")
        with (
            patch.object(NetworkedDevice, "async_initialize", AsyncMock()),
            patch("ledfx.devices.nanoleaf.REQUEST_TIMEOUT_S", 0.1),
            pytest.raises(ValueError) as raised,
        ):
            await device.async_initialize()
        await device.async_shutdown()
    assert isinstance(raised.value.__cause__, TimeoutError)


@pytest.mark.parametrize(
    "info",
    [{"model": "NL22", "panelLayout": PANELS}, {"model": "NL67"}],
    ids=["panel-layout", "length-fallback"],
)
async def test_a_result_from_a_changed_address_is_refused(
    info: dict[str, object],
) -> None:
    async with running_nanoleaf(info) as panel:
        panel.release_info.clear()
        device = _device(panel, auth_token="token")
        with (
            patch.object(NetworkedDevice, "async_initialize", AsyncMock()),
            patch.object(NanoleafDevice, "update_config") as update_config,
        ):
            setup = asyncio.create_task(device.async_initialize())
            await asyncio.wait_for(panel.info_started.wait(), 2)
            # The device is edited while the request is in flight.
            device._config = device._config.with_values(ip_address="192.0.2.99")
            panel.release_info.set()
            with refused_with(BadValue, "nanoleaf_address_changed"):
                await setup
        update_config.assert_not_called()
        await device.async_shutdown()
