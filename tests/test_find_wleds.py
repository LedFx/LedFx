"""WLEDDiscovery.find_wleds: which WLEDs are on the network, adding none."""

import asyncio
import logging
import threading
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from ipaddress import IPv4Address, IPv6Address
from unittest.mock import AsyncMock, MagicMock

import pytest

from ledfx import wled_discovery
from ledfx.api.v2.core.jobs import Jobs
from ledfx.devices import DeviceManager
from ledfx.devices.ddp import DDPDevice
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.errors import Unavailable
from ledfx.events import LedFxShutdownEvent
from ledfx.utils import WLED
from ledfx.wled_discovery import FoundWLED, WLEDDiscovery
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.device_core import real_devices
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_mdns import Advertised, FakeMdns, resolve_only
from tests.test_utilities.virtuals_core import deliver_events, install_virtuals
from tests.test_wled_requests import a_body_a_little_at_a_time, wled_that

# Every address is loopback: no test here may reach a device.
KITCHEN = Advertised(
    "kitchen._wled._tcp.local.", "WLED-Kitchen.local.", IPv4Address("127.0.0.2")
)
PORCH = Advertised("porch._wled._tcp.local.", "wled-porch.local.")
SHY = Advertised("shy._wled._tcp.local.", None)
# WLED lets a user save a space in its mDNS name (wled/WLED#5999).
ODD = Advertised("odd._wled._tcp.local.", "lamp .local.", IPv4Address("127.0.0.4"))
ODD_WITHOUT_ADDRESS = replace(ODD, address=None)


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
    monkeypatch.setattr(wled_discovery, "WLED_SEARCH_S", 0.05)
    resolve_only(monkeypatch, {"wled-kitchen.local": "127.0.0.2"})
    fake = install_virtuals(fake_ledfx())
    fake.thread_executor = None  # the loop's own
    real_devices(fake)
    yield fake


async def search(core: MagicMock) -> list[FoundWLED]:
    found: list[FoundWLED] = []
    await WLEDDiscovery(core).find_wleds(found)
    return found


async def test_it_reports_each_wled_and_adds_none(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    mdns = FakeMdns(KITCHEN, PORCH, SHY, ODD)
    mdns.install(monkeypatch)
    found = await search(core)
    assert sorted(found, key=lambda wled: wled.address) == [
        FoundWLED(
            type="wled",
            name="Kitchen",
            address="127.0.0.2",
            config={"ip_address": "127.0.0.2"},
            device_id=None,
        ),
        # Nothing can look up its host name, so it goes by its address.
        FoundWLED(
            type="wled",
            name="127.0.0.4",
            address="127.0.0.4",
            config={"ip_address": "127.0.0.4"},
            device_id=None,
        ),
    ]
    assert core.config.devices == []
    assert (mdns.open_browsers, mdns.open_zeroconfs) == (0, 0)


async def test_a_wled_with_an_odd_name_goes_by_its_first_address(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    odd = replace(ODD, second_address=IPv4Address("127.0.0.5"))
    FakeMdns(odd).install(monkeypatch)
    (wled,) = await search(core)
    assert wled.address == "127.0.0.4"
    assert wled.config == {"ip_address": "127.0.0.4"}


async def test_a_wled_ledfx_cant_send_to_is_named_in_the_log(
    core: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    FakeMdns(ODD_WITHOUT_ADDRESS).install(monkeypatch)
    assert await search(core) == []
    (record,) = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert "odd._wled._tcp.local." in record.getMessage()
    assert "'lamp .local.' is not an IP address or a host name" in record.getMessage()


@pytest.mark.parametrize(
    "service_name",
    ["bell\x07._wled._tcp.local.", "x" * 64 + "._wled._tcp.local."],
    ids=["control character", "too long"],
)
async def test_a_service_name_that_dns_does_not_allow_costs_only_that_wled(
    core: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    service_name: str,
) -> None:
    bad = Advertised(service_name, "wled-bad.local.", IPv4Address("127.0.0.3"))
    FakeMdns(bad, KITCHEN).install(monkeypatch)
    assert [wled.name for wled in await search(core)] == ["Kitchen"]


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("Lamp \ud800", "Lamp ?"),
        ("x" * 100_000, "x" * 64),
        (" " * 64 + "Lamp", "Lamp"),
    ],
    ids=["not UTF-8", "too long", "after many spaces"],
)
async def test_a_strange_name_can_be_shown_and_sent(
    core: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    replies: dict[str, object],
    name: str,
    shown: str,
) -> None:
    replies["127.0.0.2"] = {"name": name}
    FakeMdns(KITCHEN).install(monkeypatch)
    assert [wled.name for wled in await search(core)] == [shown]


async def test_a_wled_seen_under_two_service_names_is_listed_once(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    again = replace(KITCHEN, name="kitchen-2._wled._tcp.local.")
    FakeMdns(KITCHEN, again).install(monkeypatch)
    assert [wled.name for wled in await search(core)] == ["Kitchen"]


async def test_a_wled_whose_name_resolves_only_once_is_listed_once(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers: list[dict[str, str]] = [{"kitchen.test": "127.0.0.2"}, {}]
    lookups = iter(answers)

    async def look_up(host: str) -> IPv4Address:
        address = next(lookups).get(host)
        if address is None:
            raise OutputNotReady(f"{host} did not resolve")
        return IPv4Address(address)

    monkeypatch.setattr(wled_discovery, "look_up", look_up)
    kitchen = replace(KITCHEN, server="kitchen.test.")
    again = replace(kitchen, name="kitchen-2._wled._tcp.local.")
    FakeMdns(kitchen, again).install(monkeypatch)
    assert [wled.name for wled in await search(core)] == ["Kitchen"]
    assert next(lookups, None) is None  # it was looked up both times


async def test_a_wled_whose_address_was_lost_once_is_listed_once(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolve_only(monkeypatch, {})
    again = replace(KITCHEN, name="kitchen-2._wled._tcp.local.", address=None)
    FakeMdns(KITCHEN, again).install(monkeypatch)
    assert len(await search(core)) == 1


async def test_two_wleds_that_give_the_same_address_are_both_listed(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each may give one that only it can be reached at, first."""
    resolve_only(monkeypatch, {"kitchen.test": "127.0.0.3", "porch.test": "127.0.0.4"})
    kitchen = replace(KITCHEN, server="kitchen.test.")
    porch = replace(PORCH, server="porch.test.", address=KITCHEN.address)
    FakeMdns(kitchen, porch).install(monkeypatch)
    found = sorted(wled.config["ip_address"] for wled in await search(core))
    assert found == ["kitchen.test", "porch.test"]


async def test_a_wled_is_listed_by_its_ipv4_address(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LedFx sends to no other."""
    both = replace(
        KITCHEN, address=IPv6Address("2001:db8::7"), second_address=KITCHEN.address
    )
    FakeMdns(both).install(monkeypatch)
    (found,) = await search(core)
    assert found.address == str(KITCHEN.address)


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
    FakeMdns(KITCHEN).install(monkeypatch)
    assert [wled.name for wled in await search(core)] == ["wled-kitchen.local"]


@pytest.mark.parametrize("ip_address", ["wled-kitchen.local", "127.0.0.2", "127.0.0.9"])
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
    kitchen = replace(KITCHEN, second_address=IPv4Address("127.0.0.9"))
    porch = replace(PORCH, address=IPv4Address("127.0.0.3"))
    FakeMdns(kitchen, porch).install(monkeypatch)
    found = {wled.address: wled.device_id for wled in await search(core)}
    assert found == {"127.0.0.2": "old-lamp", "127.0.0.3": None}


async def test_no_name_server_hears_of_a_name_in_the_own_network(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A computer without mDNS asks the name server for such a name, and that may
    be the internet provider's."""
    look_up = AsyncMock()
    monkeypatch.setattr(wled_discovery, "look_up", look_up)
    FakeMdns(KITCHEN, PORCH).install(monkeypatch)
    found = [wled.config for wled in await search(core)]
    # The porch's WLED gave no address, and there is nothing else to ask.
    assert found == [{"ip_address": "127.0.0.2"}]
    look_up.assert_not_called()


async def test_a_wled_whose_host_name_does_not_resolve_is_added_by_its_address(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolve_only(monkeypatch, {})
    kitchen = replace(KITCHEN, server="kitchen.test.")
    porch = replace(PORCH, server="porch.test.")
    FakeMdns(kitchen, porch).install(monkeypatch)
    found = {wled.name: wled.config["ip_address"] for wled in await search(core)}
    # The porch's WLED gave no address, so its host name is all there is.
    assert found == {"Kitchen": "127.0.0.2", "porch.test": "porch.test"}


async def test_a_device_still_being_added_is_not_one_ledfx_has(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Adding it can still fail, and then its id names nothing."""
    initializing, may_finish = asyncio.Event(), asyncio.Event()

    async def wait(device: DDPDevice) -> None:
        initializing.set()
        await may_finish.wait()

    monkeypatch.setattr(DDPDevice, "async_initialize", wait)
    core.loop = asyncio.get_running_loop()
    config = {"name": "New lamp", "ip_address": "127.0.0.2", "pixel_count": 1}
    adding = asyncio.create_task(core.devices.add_new_device("ddp", config))
    FakeMdns(KITCHEN).install(monkeypatch)
    async with asyncio.timeout(5):
        await initializing.wait()
        [while_adding] = await search(core)
        may_finish.set()
        device = await adding
        [once_added] = await search(core)
    assert (while_adding.device_id, once_added.device_id) == (None, device.id)


async def test_it_reports_a_wled_before_the_search_ends(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wled_discovery, "WLED_SEARCH_S", 60.0)
    mdns = FakeMdns(KITCHEN)
    mdns.install(monkeypatch)
    found: list[FoundWLED] = []
    searching = asyncio.create_task(WLEDDiscovery(core).find_wleds(found))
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
    FakeMdns(KITCHEN).install(monkeypatch)
    assert [wled.name for wled in await search(core)] == ["Kitchen"]


async def test_without_a_network_it_says_why(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_network() -> None:
        raise OSError(101, "Network is unreachable")

    monkeypatch.setattr("ledfx.mdns.AsyncZeroconf", no_network)
    with pytest.raises(Unavailable, match="Network is unreachable"):
        await search(core)


@pytest.fixture
async def endless_kitchen(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[asyncio.Event]:
    """The kitchen's WLED sends its answer a byte at a time, for ever. The event:
    it was asked."""
    asked = asyncio.Event()

    async def answer(writer: asyncio.StreamWriter) -> None:
        asked.set()
        await a_body_a_little_at_a_time(writer)

    FakeMdns(KITCHEN).install(monkeypatch)
    resolve_only(monkeypatch, {"wled-kitchen.local": "127.0.0.2"})
    monkeypatch.setattr(wled_discovery, "WLED_SEARCH_S", 0.05)
    async with wled_that(answer) as wled:
        monkeypatch.setattr(wled_discovery, "WLED", MagicMock(return_value=wled))
        yield asked


@pytest.mark.usefixtures("endless_kitchen")
async def test_a_wled_that_never_finishes_its_answer_goes_by_its_host_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("ledfx.utils.WLED_ANSWER_LIMIT_S", 0.1)
    core = install_virtuals(fake_ledfx())
    core.thread_executor = None  # the loop's own
    real_devices(core)
    async with asyncio.timeout(5):
        found = await search(core)
    assert [wled.name for wled in found] == ["wled-kitchen.local"]


async def test_ledfx_can_stop_while_a_wled_never_finishes_its_answer(
    monkeypatch: pytest.MonkeyPatch, endless_kitchen: asyncio.Event
) -> None:
    """It waits for its executor's threads, so none may still be reading."""
    # Far longer than the test waits: the stop ends the request, not this limit.
    monkeypatch.setattr("ledfx.utils.WLED_ANSWER_LIMIT_S", 60.0)
    executor = ThreadPoolExecutor()
    asyncio.get_running_loop().set_default_executor(executor)
    core = fake_ledfx()
    core.thread_executor = executor
    jobs = Jobs()
    jobs.start("discover-wled", WLEDDiscovery(core).find_wleds([]))
    async with asyncio.timeout(5):
        await endless_kitchen.wait()
    async with asyncio.timeout(10):
        await jobs.cancel_all()
        stopping = threading.Thread(target=executor.shutdown, daemon=True)
        stopping.start()
        while stopping.is_alive():
            await asyncio.sleep(0.01)


async def names_added(core: MagicMock, count: int) -> list[str]:
    """The addresses of the devices LedFx has, once there are count of them."""
    async with asyncio.timeout(5):
        while len(core.config.devices) < count:
            await asyncio.sleep(0.01)
    return [entry.config["ip_address"] for entry in core.config.devices]


@pytest.fixture
async def adding(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[WLEDDiscovery, FakeMdns]]:
    """A search that adds what it finds, on a network without WLEDs."""

    async def get_config(wled: WLED) -> dict[str, object]:
        leds = {"count": 30, "rgbw": False}
        return {
            "name": wled.ip_address,
            "mac": f"aabbcc0000{wled.ip_address[-1:]}0",
            "vid": 1,
            "leds": leds,
        }

    monkeypatch.setattr(WLED, "get_config", get_config)
    resolve_only(monkeypatch, {})
    fake = FakeMdns()
    fake.install(monkeypatch)
    deliver_events(core)
    discovery = WLEDDiscovery(core)
    discovery.add_wleds()
    yield discovery, fake
    discovery.stop_adding()
    await fake.until_closed()


async def test_a_wled_that_starts_after_the_search_is_added_too(
    core: MagicMock, adding: tuple[WLEDDiscovery, FakeMdns]
) -> None:
    _, fake = adding
    await asyncio.sleep(0.1)  # WLED_SEARCH_S is over
    fake.appear(KITCHEN)
    assert await names_added(core, 1) == ["127.0.0.2"]


async def test_a_wled_that_got_another_address_is_not_added_again(
    core: MagicMock,
    adding: tuple[WLEDDiscovery, FakeMdns],
    caplog: pytest.LogCaptureFixture,
) -> None:
    discovery, fake = adding
    fake.appear(KITCHEN)
    await names_added(core, 1)
    [device] = core.devices.values()
    device.hardware_id = "aabbccddeeff"
    fake.leave(KITCHEN.name)
    fake.appear(
        replace(
            KITCHEN,
            address=IPv4Address("127.0.0.7"),
            properties={"mac": "AABBCCDDEEFF"},
        )
    )
    with caplog.at_level(logging.INFO, logger="ledfx.wled_discovery"):
        await discovery.add_wled_device(KITCHEN.name)
    assert await names_added(core, 1) == ["127.0.0.2"]
    assert "Not adding the WLED at 127.0.0.7: LedFx has it as" in caplog.text


async def test_a_wled_that_was_deleted_comes_back_with_the_next_search_only(
    core: MagicMock, adding: tuple[WLEDDiscovery, FakeMdns]
) -> None:
    discovery, fake = adding
    fake.appear(KITCHEN)
    await names_added(core, 1)
    # The search heard it twice, with a goodbye between. Until both adds
    # (start_on_loop) have ended, the second could still add it.
    while any("_run_then_let_go" in repr(task) for task in asyncio.all_tasks()):
        await asyncio.sleep(0.001)
    [device] = core.devices.values()
    core.devices.destroy(device.id)
    core.config.devices.clear()
    fake.appear(KITCHEN)  # it says so again, now and then
    await asyncio.sleep(0.05)
    assert core.config.devices == []
    discovery.add_wleds()
    assert await names_added(core, 1) == ["127.0.0.2"]
    assert fake.opened == 1


async def test_ledfxs_stop_ends_the_search_that_adds(
    core: MagicMock, adding: tuple[WLEDDiscovery, FakeMdns]
) -> None:
    _, fake = adding
    async with asyncio.timeout(5):
        while not fake.open_browsers:
            await asyncio.sleep(0.001)
    core.events.fire_event(LedFxShutdownEvent())
    await fake.until_closed()


async def test_without_a_network_the_log_says_why_no_wled_is_added(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    no_network = MagicMock(side_effect=OSError(101, "Network is unreachable"))
    monkeypatch.setattr("ledfx.mdns.AsyncZeroconf", no_network)
    WLEDDiscovery(core).add_wleds()
    async with asyncio.timeout(5):
        while not caplog.records:
            await asyncio.sleep(0.001)
    await asyncio.sleep(0.01)
    [record] = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert "Network is unreachable" in record.getMessage()
