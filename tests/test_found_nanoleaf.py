"""Finding Nanoleaf controllers. Nobody has tried it with a real one yet.

What they announce is as Home Assistant's integration reads and tests it: the
service type, the name printed on the controller, an id
(https://github.com/home-assistant/core/tree/dev/homeassistant/components/nanoleaf).
Nanoleaf's own guide names the service type and the port
(https://support.nanoleaf.me/hc/en-us/articles/41105798500628).
"""

from collections.abc import AsyncIterator
from dataclasses import replace
from ipaddress import IPv4Address, IPv6Address, ip_address
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.models import DeviceEntry
from ledfx.devices import Device
from ledfx.found import FoundDevice, FoundList
from tests.test_utilities.device_core import core_with_devices, find_stand_ins_here
from tests.test_utilities.fake_mdns import Advertised, FakeMdns
from tests.test_utilities.fake_nanoleaf import (
    CaptureNanoleafSenders,
    FakeNanoleaf,
    running_nanoleaf,
)

NAME = "Canvas ADF9"
CANVAS = Advertised(
    f"{NAME}._nanoleafapi._tcp.local.",
    "Canvas-ADF9.local.",
    IPv4Address("127.0.0.1"),
    port=16021,
    properties={"id": "5E:2E:EA:XX:XX:XX"},
)
INFO = {
    "name": NAME,
    "model": "NL29",
    "panelLayout": {"layout": {"positionData": [{"x": 0, "y": 0, "panelId": 7}]}},
}


@pytest.fixture
def mdns(monkeypatch: pytest.MonkeyPatch) -> FakeMdns:
    mdns = FakeMdns(CANVAS)
    mdns.install(monkeypatch)
    return mdns


@pytest.fixture
async def core(
    monkeypatch: pytest.MonkeyPatch, mdns: FakeMdns
) -> AsyncIterator[MagicMock]:
    find_stand_ins_here(monkeypatch)
    monkeypatch.setattr("ledfx.found.MDNS_SEARCH_S", 0.01)
    monkeypatch.setattr(
        "ledfx.devices.nanoleaf.NanoleafSender", CaptureNanoleafSenders().sender
    )
    async with core_with_devices(monkeypatch) as core:
        core.found = FoundList(core)
        yield core


@pytest.fixture
async def panel() -> AsyncIterator[FakeNanoleaf]:
    async with running_nanoleaf(dict(INFO)) as panel:
        yield panel


async def searched(core: MagicMock) -> list[FoundDevice]:
    found: FoundList = core.found
    await found._search_for("nanoleaf", found._finders()["nanoleaf"])
    return found.items()


def store_device(core: MagicMock, **config: object) -> DeviceEntry:
    """One that an earlier LedFx stored, loaded as at the start."""
    entry = DeviceEntry(
        id="panels", type="nanoleaf", config={"name": "Panels", **config}
    )
    core.config.devices.append(entry)
    core.devices.create_from_config([entry])
    return entry


async def test_a_controller_that_announces_itself_is_listed(core: MagicMock) -> None:
    assert await searched(core) == [
        FoundDevice(
            key=f"nanoleaf_{NAME}",
            kind="device",
            type="nanoleaf",
            name=NAME,
            address="127.0.0.1",
            next_step="pair",
            add={"name": NAME, "ip_address": "127.0.0.1", "port": 16021},
            device_id=None,
            device_count=None,
            ignored=False,
        )
    ]


@pytest.mark.parametrize(
    ("first", "shown"),
    [
        (IPv6Address("fd00::1"), "127.0.0.2"),
        (IPv4Address("169.254.7.7"), "127.0.0.2"),
        (IPv4Address("8.8.8.8"), "127.0.0.2"),
    ],
)
async def test_it_is_listed_at_an_address_that_ledfx_can_use(
    core: MagicMock,
    mdns: FakeMdns,
    first: IPv4Address | IPv6Address,
    shown: str,
) -> None:
    second = IPv4Address("127.0.0.2")
    mdns.appear(replace(CANVAS, address=first, second_address=second))
    assert [item.address for item in await searched(core)] == [shown]


@pytest.mark.parametrize("address", ["fd00::1", "169.254.7.7", "8.8.8.8"])
async def test_one_without_an_address_that_ledfx_can_use_is_left_out(
    core: MagicMock, mdns: FakeMdns, caplog: pytest.LogCaptureFixture, address: str
) -> None:
    mdns.appear(replace(CANVAS, address=ip_address(address)))
    assert await searched(core) == []
    assert [r for r in caplog.records if r.levelname == "ERROR"] == []


async def test_once_added_it_is_known_also_at_another_address(
    core: MagicMock, mdns: FakeMdns, panel: FakeNanoleaf
) -> None:
    mdns.appear(replace(CANVAS, port=panel.port))
    [item] = await searched(core)
    assert item.add is not None
    await core.devices.add(item.type, dict(item.add))
    [entry] = core.config.devices
    assert entry.hardware_id == NAME
    assert await searched(core) == []
    mdns.appear(replace(CANVAS, address=IPv4Address("127.0.0.9")))
    assert await searched(core) == []


async def test_one_stored_by_an_earlier_ledfx_is_known_after_the_start(
    core: MagicMock, mdns: FakeMdns, panel: FakeNanoleaf
) -> None:
    entry = store_device(
        core, ip_address="127.0.0.1", port=panel.port, auth_token="token"
    )
    assert await searched(core) == []  # by its address
    await core.devices.async_initialize_devices()
    assert entry.hardware_id == NAME
    core.config_store.request_save.assert_called()
    mdns.appear(replace(CANVAS, address=IPv4Address("127.0.0.9")))
    assert await searched(core) == []


async def test_one_that_ledfx_has_by_its_host_name_is_known(
    core: MagicMock, mdns: FakeMdns
) -> None:
    """Also when that didn't resolve at the start."""
    store_device(core, ip_address="canvas-adf9.local", auth_token="token")
    assert await searched(core) == []
    mdns.appear(replace(CANVAS, server="another.local."))
    assert len(await searched(core)) == 1


async def test_one_whose_host_name_can_not_be_used_is_listed(
    core: MagicMock, mdns: FakeMdns
) -> None:
    mdns.appear(replace(CANVAS, server="a name with spaces .local."))
    assert len(await searched(core)) == 1


async def test_one_that_announces_its_old_address_too_has_not_moved(
    core: MagicMock, mdns: FakeMdns, monkeypatch: pytest.MonkeyPatch
) -> None:
    """By cable and by Wi-Fi, say. Only without the old one is the new one offered."""
    store_device(core, ip_address="127.0.0.9", auth_token="token")
    [device] = core.devices.values()
    device.hardware_id = NAME
    monkeypatch.setattr(type(device), "online", False)
    both = replace(CANVAS, second_address=IPv4Address("127.0.0.9"))
    mdns.appear(both)
    assert await searched(core) == []
    mdns.appear(CANVAS)
    [moved] = await searched(core)
    assert (moved.next_step, moved.device_id) == ("change_address", "panels")
    assert (moved.address, moved.add) == ("127.0.0.1", None)


@pytest.mark.parametrize("told", [{}, {"name": None}, {"name": 7}, {"name": ""}])
async def test_a_controller_that_does_not_tell_its_name_works(
    core: MagicMock, panel: FakeNanoleaf, told: dict[str, object]
) -> None:
    del panel.info["name"]
    panel.info.update(told)
    device: Device = await core.devices.add(
        "nanoleaf", {"name": "Panels", "ip_address": "127.0.0.1", "port": panel.port}
    )
    assert (device.hardware_id, device.pixel_count) == (None, 1)
