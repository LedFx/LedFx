"""How a client finds the virtual of a device, and the device of a virtual,
without comparing their ids or names."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.api.devices import DevicesEndpoint
from ledfx.api.info import InfoEndpoint
from ledfx.api.virtual import VirtualEndpoint
from ledfx.api.virtuals import VirtualsEndpoint
from tests.test_utilities.device_core import (
    add_device,
    core_without_a_loop,
)
from tests.test_utilities.v1_requests import call_v1
from tests.test_utilities.virtuals_core import (
    add_virtual,
    virtual_called,
)


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """A device "kitchen" whose own virtual is "kitchen-1", since a virtual
    "kitchen" was there first, and a device "porch" without a virtual."""
    with core_without_a_loop(monkeypatch) as core:
        for device_id in ("kitchen", "porch"):
            add_device(core, device_id, {"pixel_count": 50})
        add_virtual(core, "kitchen", "kitchen", [["porch", 0, 9, False]])
        add_virtual(
            core,
            "kitchen-1",
            "Kitchen",
            [["kitchen", 0, 49, False]],
            is_device="kitchen",
        )
        add_virtual(
            core,
            "ring",
            "Ring",
            [["kitchen", 0, 9, False]],
            part_of={"device_id": "kitchen", "part": "front"},
        )
        yield core


async def test_a_device_names_its_own_virtual(ledfx: MagicMock) -> None:
    _, body = await call_v1(DevicesEndpoint(ledfx), "GET")
    assert body["devices"]["kitchen"]["own_virtual_id"] == "kitchen-1"
    assert body["devices"]["porch"]["own_virtual_id"] is None


async def test_a_new_device_names_its_own_virtual(ledfx: MagicMock) -> None:
    config = {"name": "New ring", "pixel_count": 10}
    _, body = await call_v1(
        DevicesEndpoint(ledfx), "POST", {"type": "dummy", "config": config}
    )
    assert body["status"] == "success"
    own_virtual = virtual_called(ledfx, "New ring")
    assert body["device"]["own_virtual_id"] == own_virtual.id
    assert own_virtual.is_device == body["device"]["id"]


async def test_a_part_names_its_device(ledfx: MagicMock) -> None:
    part_of = {"device_id": "kitchen", "part": "front"}
    _, body = await call_v1(VirtualsEndpoint(ledfx), "GET")
    assert body["virtuals"]["ring"]["part_of"] == part_of
    assert body["virtuals"]["kitchen-1"]["part_of"] is None

    _, body = await call_v1(VirtualEndpoint(ledfx), "GET", virtual_id="ring")
    assert body["ring"]["part_of"] == part_of


async def test_info_has_no_migration_report(ledfx: MagicMock) -> None:
    """No update has changed ids."""
    ledfx.http.base_url = "http://127.0.0.1:8888"
    ledfx.silence_scene = None
    _, body = await call_v1(InfoEndpoint(ledfx), "GET")
    assert body["migration_report"] is None
