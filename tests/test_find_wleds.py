"""ZeroConfRunner.find_wleds: which WLEDs are on the network, adding none."""

import asyncio
from collections.abc import AsyncIterator
from ipaddress import IPv4Address
from unittest.mock import MagicMock

import pytest

from ledfx import mdns_manager
from ledfx.devices import DeviceManager
from ledfx.errors import Unavailable
from ledfx.mdns_manager import FoundWLED, ZeroConfRunner
from ledfx.utils import WLED
from tests.test_api_validation_responses import _devices
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_mdns import Advertised, FakeMdns
from tests.test_utilities.virtuals_core import install_virtuals

# Every address is loopback: no test here may reach a device.
KITCHEN = Advertised(
    "kitchen._wled._tcp.local.", "WLED-Kitchen.local.", IPv4Address("127.0.0.2")
)
PORCH = Advertised("porch._wled._tcp.local.", "wled-porch.local.")
SHY = Advertised("shy._wled._tcp.local.", None)
ODD = Advertised("odd._wled._tcp.local.", "my lamp.local.", IPv4Address("127.0.0.4"))


@pytest.fixture
def replies(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """What the WLED at each address answers over HTTP; the others are silent.
    The kitchen's has a name; a test may change its answer."""
    replies: dict[str, object] = {"127.0.0.2": {"name": "Kitchen"}}

    async def get_config(wled: WLED) -> object:
        if wled.ip_address not in replies:
            raise ValueError(f"WLED {wled.ip_address}: Failed to connect")
        return replies[wled.ip_address]

    monkeypatch.setattr(WLED, "get_config", get_config)
    return replies


@pytest.fixture
async def core(
    monkeypatch: pytest.MonkeyPatch, replies: dict[str, object]
) -> AsyncIterator[MagicMock]:
    monkeypatch.setattr(mdns_manager, "WLED_SEARCH_S", 0.05)
    fake = install_virtuals(fake_ledfx())
    _devices(fake)
    yield fake


async def search(core: MagicMock) -> list[FoundWLED]:
    found: list[FoundWLED] = []
    await ZeroConfRunner(core).find_wleds(found)
    return found


async def test_it_reports_each_wled_and_adds_none(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    mdns = FakeMdns(KITCHEN, PORCH, SHY, ODD)
    mdns.install(monkeypatch, mdns_manager)
    found = await search(core)
    assert sorted(found, key=lambda wled: wled.address) == [
        FoundWLED(
            type="wled",
            name="Kitchen",
            address="127.0.0.2",
            config={"ip_address": "wled-kitchen.local"},
            device_id=None,
        ),
        # It gave no address and no name: it goes by its host name.
        FoundWLED(
            type="wled",
            name="wled-porch.local",
            address="wled-porch.local",
            config={"ip_address": "wled-porch.local"},
            device_id=None,
        ),
    ]
    assert core.config.devices == []
    assert (mdns.open_browsers, mdns.open_zeroconfs) == (0, 0)


@pytest.mark.parametrize(
    "reply",
    [{"name": " "}, {"name": 5}, {}, ["not", "a", "wled"]],
    ids=["blank", "number", "none", "list"],
)
async def test_a_wled_without_a_usable_name_goes_by_its_host_name(
    core: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    replies: dict[str, object],
    reply: object,
) -> None:
    replies["127.0.0.2"] = reply
    FakeMdns(KITCHEN).install(monkeypatch, mdns_manager)
    assert [wled.name for wled in await search(core)] == ["wled-kitchen.local"]


@pytest.mark.parametrize("ip_address", ["wled-kitchen.local", "127.0.0.2"])
async def test_it_names_the_device_ledfx_has_at_that_address(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, ip_address: str
) -> None:
    devices = core.devices
    assert isinstance(devices, DeviceManager)
    devices.create(
        id="old-lamp",
        type="wled",
        config={"name": "Old lamp", "ip_address": ip_address},
        context=context_of_core(core),
    )
    FakeMdns(KITCHEN, PORCH).install(monkeypatch, mdns_manager)
    found = {wled.address: wled.device_id for wled in await search(core)}
    assert found == {"127.0.0.2": "old-lamp", "wled-porch.local": None}


async def test_it_reports_a_wled_before_the_search_ends(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mdns_manager, "WLED_SEARCH_S", 60.0)
    mdns = FakeMdns(KITCHEN)
    mdns.install(monkeypatch, mdns_manager)
    found: list[FoundWLED] = []
    searching = asyncio.create_task(ZeroConfRunner(core).find_wleds(found))
    async with asyncio.timeout(5):
        while not found:
            await asyncio.sleep(0.01)
    assert not searching.done()
    searching.cancel()
    with pytest.raises(asyncio.CancelledError):
        await searching
    assert (mdns.open_browsers, mdns.open_zeroconfs) == (0, 0)


async def test_it_waits_for_a_wled_that_is_slow_to_answer(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def slow_reply(wled: WLED) -> object:
        await asyncio.sleep(0.2)  # longer than the search listens
        return {"name": "Kitchen"}

    monkeypatch.setattr(WLED, "get_config", slow_reply)
    FakeMdns(KITCHEN).install(monkeypatch, mdns_manager)
    assert [wled.name for wled in await search(core)] == ["Kitchen"]


async def test_without_a_network_it_says_why(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_network() -> None:
        raise OSError(101, "Network is unreachable")

    monkeypatch.setattr(mdns_manager, "AsyncZeroconf", no_network)
    with pytest.raises(Unavailable, match="Network is unreachable"):
        await search(core)
