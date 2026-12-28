"""A frame rate from an older LedFx, such as 62 or 100: the device runs with the next lower
one that LedFx draws, and the config keeps the number, for going back to 2.2.1."""

from collections.abc import AsyncIterator, Mapping
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.models import DeviceEntry
from ledfx.devices import Device
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.device_core import core_on_a_fake_network


def _dummy(id: str, **config: object) -> dict[str, object]:
    return {
        "id": id,
        "type": "dummy",
        "config": {"name": id, "pixel_count": 10, **config},
    }


CONFIG: dict[str, object] = {
    "devices": [
        _dummy("usual", refresh_rate=62),
        _dummy("quick", refresh_rate=100),
        _dummy("slow", refresh_rate=5),
        _dummy("broken", refresh_rate=100, center_offset="left"),
    ],
}


@pytest.fixture
async def core(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    async with core_on_a_fake_network(monkeypatch, CONFIG) as core:
        yield core


def _device(core: MagicMock, id: str) -> Device:
    device = core.devices.get(id)
    assert isinstance(device, Device)
    return device


def _saved(core: MagicMock, id: str) -> Mapping[str, object]:
    entry = core.config_store.device_entry(id)
    assert isinstance(entry, DeviceEntry)
    return entry.config


async def test_a_device_runs_with_a_rate_that_ledfx_draws(core: MagicMock) -> None:
    rates = {
        id: _device(core, id).config.refresh_rate for id in ("usual", "quick", "slow")
    }
    assert rates == {"usual": 60, "quick": 60, "slow": 10}
    assert _saved(core, "usual")["refresh_rate"] == 62
    assert _saved(core, "quick")["refresh_rate"] == 100


@pytest.mark.parametrize(("id", "saved"), [("usual", 62), ("quick", 100), ("slow", 5)])
async def test_another_setting_leaves_the_saved_rate(
    core: MagicMock, id: str, saved: int
) -> None:
    core.devices.update_device_config(_device(core, id), {"center_offset": 2})
    config = _saved(core, id)
    assert (config["center_offset"], config["refresh_rate"]) == (2, saved)


async def test_what_ledfx_reads_from_the_light_leaves_the_saved_rate(
    core: MagicMock,
) -> None:
    found = _device(core, "quick").config.with_values(pixel_count=30)
    context_of_core(core).save_device_config("quick", found)
    config = _saved(core, "quick")
    assert (config["pixel_count"], config["refresh_rate"]) == (30, 100)


async def test_the_repair_of_another_setting_leaves_the_saved_rate(
    core: MagicMock,
) -> None:
    config = _saved(core, "broken")
    assert (config["center_offset"], config["refresh_rate"]) == (0, 100)


async def test_another_rate_is_saved(core: MagicMock) -> None:
    core.devices.update_device_config(_device(core, "quick"), {"refresh_rate": 40})
    assert _saved(core, "quick")["refresh_rate"] == 40
    core.devices.update_device_config(_device(core, "quick"), {"refresh_rate": 94})
    assert _device(core, "quick").config.refresh_rate == 60
    assert _saved(core, "quick")["refresh_rate"] == 60


async def test_choosing_60_keeps_a_saved_100_as_that_draws_60_already(
    core: MagicMock,
) -> None:
    core.devices.update_device_config(_device(core, "quick"), {"refresh_rate": 60})
    assert _device(core, "quick").config.refresh_rate == 60
    assert _saved(core, "quick")["refresh_rate"] == 100
