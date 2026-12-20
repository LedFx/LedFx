"""How a client finds the virtual of a device, and the device of a virtual,
without comparing their ids or names."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.api.devices import DevicesEndpoint
from ledfx.api.info import InfoEndpoint
from ledfx.api.virtual import VirtualEndpoint
from ledfx.api.virtuals import VirtualsEndpoint
from ledfx.configuration.fields import DeviceIdStr, VirtualIdStr
from ledfx.virtuals import Virtual
from tests.test_api_validation_responses import _call, _devices
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import (
    add_virtual,
    install_virtuals,
    no_render,
    stop_virtuals,
)


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """A device "kitchen" whose own virtual is "kitchen-1", since a virtual
    "kitchen" was there first, and a device "porch" without a virtual."""
    monkeypatch.setattr(Virtual, "thread_function", no_render)
    core = install_virtuals(fake_ledfx())
    _devices(core)._objects = {}
    for device_id in ("kitchen", "porch"):
        core.devices.create(
            id=DeviceIdStr(device_id),
            type="dummy",
            config={"name": device_id, "pixel_count": 50},
            context=context_of_core(core),
        )
    add_virtual(core, "kitchen", "kitchen", [["porch", 0, 9, False]])
    add_virtual(
        core, "kitchen-1", "Kitchen", [["kitchen", 0, 49, False]], is_device="kitchen"
    )
    add_virtual(
        core,
        "ring",
        "Ring",
        [["kitchen", 0, 9, False]],
        part_of={"device_id": "kitchen", "part": "front"},
    )
    yield core
    stop_virtuals(core)


async def test_a_device_names_its_own_virtual(ledfx: MagicMock) -> None:
    _, body = await _call(DevicesEndpoint(ledfx), "GET")
    assert body["devices"]["kitchen"]["own_virtual_id"] == "kitchen-1"
    assert body["devices"]["porch"]["own_virtual_id"] is None


async def test_a_new_device_names_its_own_virtual(ledfx: MagicMock) -> None:
    """Its id differs from the device's when another virtual has that id."""
    ledfx.virtuals.rename(VirtualIdStr("ring"), "Halo")
    config = {"name": "Ring", "pixel_count": 10}
    _, body = await _call(
        DevicesEndpoint(ledfx), "POST", {"type": "dummy", "config": config}
    )
    assert body["status"] == "success"
    assert body["device"]["id"] == "ring"
    assert body["device"]["own_virtual_id"] == "ring-1"


async def test_a_part_names_its_device(ledfx: MagicMock) -> None:
    part_of = {"device_id": "kitchen", "part": "front"}
    _, body = await _call(VirtualsEndpoint(ledfx), "GET")
    assert body["virtuals"]["ring"]["part_of"] == part_of
    assert body["virtuals"]["kitchen-1"]["part_of"] is None

    _, body = await _call(VirtualEndpoint(ledfx), "GET", virtual_id="ring")
    assert body["ring"]["part_of"] == part_of


async def test_info_has_no_migration_report(ledfx: MagicMock) -> None:
    """No update has changed ids yet."""
    ledfx.http.base_url = "http://127.0.0.1:8888"
    ledfx.silence_scene = None
    ledfx.now_playing.enabled = False
    _, body = await _call(InfoEndpoint(ledfx), "GET")
    assert body["migration_report"] is None
