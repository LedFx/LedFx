"""Finding the devices of an OpenRGB server: which device LedFx already has for
one. The route's tests and v1's goldens cover the rest."""

from unittest.mock import MagicMock

import pytest
from openrgb.utils import DeviceType, OpenRGBDisconnected

from ledfx import openrgb_discovery
from ledfx.errors import Unavailable
from ledfx.openrgb_discovery import FoundOpenRGB, find_openrgb_devices
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.device_core import core_with_devices
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_openrgb import FakeOpenRGB, ServerDevice

STRIPS = [ServerDevice(n, f"Strip {n}", DeviceType.LEDSTRIP, 10) for n in range(3)]


async def test_it_names_the_device_ledfx_has_for_each(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """By the server's address, its port and the id there."""
    FakeOpenRGB("127.0.0.1", 6742, *STRIPS).install(monkeypatch, openrgb_discovery)
    async with core_with_devices(monkeypatch) as core:
        for id, config in {
            "same": {"openrgb_id": 1},
            "other-port": {"openrgb_id": 0, "port": 6800},
            "other-server": {"openrgb_id": 2, "ip_address": "127.0.0.2"},
        }.items():
            core.devices.create(
                id=id,
                type="openrgb",
                config={"name": id, "ip_address": "127.0.0.1", **config},
                context=context_of_core(core),
            )
        found: list[FoundOpenRGB] = []
        await find_openrgb_devices(core, "127.0.0.1", 6742, found)
    assert {device.name: device.device_id for device in found} == {
        "Strip 0": None,
        "Strip 1": "same",
        "Strip 2": None,
    }


async def test_a_device_without_a_name_gets_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unnamed = ServerDevice(4, " ", DeviceType.LEDSTRIP, 10)
    FakeOpenRGB("127.0.0.1", 6742, unnamed).install(monkeypatch, openrgb_discovery)
    found: list[FoundOpenRGB] = []
    async with core_with_devices(monkeypatch) as core:
        await find_openrgb_devices(core, "127.0.0.1", 6742, found)
    [device] = found
    assert (device.name, device.config["name"]) == ("OpenRGB device 4",) * 2


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (OpenRGBDisconnected(), "it did not answer as one"),
        (TimeoutError("timed out"), "timed out"),
    ],
)
async def test_a_server_that_is_no_openrgb_server_is_unavailable(
    monkeypatch: pytest.MonkeyPatch, error: Exception, reason: str
) -> None:
    monkeypatch.setattr(
        openrgb_discovery, "EndingOpenRGBClient", MagicMock(side_effect=error)
    )
    with pytest.raises(Unavailable, match=reason):
        await find_openrgb_devices(fake_ledfx(), "127.0.0.1", 6742, [])
