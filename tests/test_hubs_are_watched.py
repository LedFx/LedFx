"""LedFx asks its hubs whether they are there, and follows a Hue bridge to its new
address. The login goes to nobody but the bridge that it was made for."""

import asyncio
import json
import logging
import socket
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from ipaddress import IPv4Address
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from ledfx import hubs as hubs_module
from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.models import HubEntry
from ledfx.core import LedFxCore
from ledfx.devices.hue import HueDevice
from ledfx.hubs import HubManager
from ledfx.hue_bridge import BridgeAccess, BridgeIdentity, HubTrouble
from ledfx.log_queue import LogQueue
from ledfx.trouble import TroubleCode
from tests.test_utilities.device_core import core_on_a_fake_network

BRIDGE_ID = "001788fffeaabbcc"
CERTIFICATE = "a" * 64
OLD, NEW = "192.0.2.4", "192.0.2.5"


@dataclass
class Bridge:
    bridge_id: str = BRIDGE_ID
    certificate: str = CERTIFICATE
    knows_login: bool = True
    name: str = ""


@dataclass
class Network:
    """The bridges, by their address."""

    bridges: dict[str, Bridge] = field(default_factory=dict)
    # The addresses that got the login.
    got_login: list[str] = field(default_factory=list)
    asked: list[str] = field(default_factory=list)
    # What happens while a bridge at an address is asked.
    meanwhile: dict[str, Callable[[], None]] = field(default_factory=dict)

    async def bridge_at(self, address: str) -> Bridge:
        self.asked.append(address)
        await asyncio.sleep(0)
        self.meanwhile.get(address, lambda: None)()
        bridge = self.bridges.get(address)
        if bridge is None:
            raise HubTrouble("Nothing answers at its address", TroubleCode.NO_ANSWER)
        return bridge

    async def identity_at(self, address: str, port: int) -> BridgeIdentity:
        assert port == 443
        bridge = await self.bridge_at(address)
        return BridgeIdentity(bridge.bridge_id, bridge.certificate, bridge.name)

    async def takes_login(self, access: BridgeAccess, port: int) -> bool:
        address = str(access.address)
        bridge = await self.bridge_at(address)
        assert (port, access.username) == (443, "me")
        assert access.certificate == bridge.certificate
        self.got_login.append(address)
        return bridge.knows_login


def hue_hub(**changes: object) -> dict[str, object]:
    return {
        "id": "hub_hue",
        "type": "hue",
        "name": "Philips Hue bridge",
        "address": OLD,
        "port": 443,
        "login": {"username": "me", "clientkey": "00"},
    } | changes


def hue_device(device_id: str) -> dict[str, object]:
    return {
        "id": device_id,
        "type": "hue",
        "hub_id": "hub_hue",
        "config": {"name": device_id, "group_name": device_id},
    }


@pytest.fixture
async def core(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    config: dict[str, object] = {
        "hubs": [hue_hub()],
        "devices": [hue_device("lounge"), hue_device("kitchen")],
    }
    async with core_on_a_fake_network(monkeypatch, config) as core:
        yield core


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> Network:
    network = Network()
    monkeypatch.setattr(hubs_module, "identity_at", network.identity_at)
    monkeypatch.setattr(hubs_module, "takes_login", network.takes_login)
    return network


@pytest.fixture
def hubs(core: MagicMock, network: Network) -> HubManager:
    network.bridges[OLD] = Bridge()
    return HubManager(core)


def only_hub(core: MagicMock) -> HubEntry:
    (hub,) = core.config.hubs
    return hub


def change_hub(core: MagicMock, **changes: object) -> None:
    """As LedFx does it: with a new entry."""
    core.config.hubs = [only_hub(core).model_copy(update=changes)]


async def settled() -> None:
    """Whatever an announcement has started is done."""
    for _ in range(20):
        await asyncio.sleep(0)


async def moved_to_new(network: Network, hubs: HubManager) -> None:
    await hubs.check_all()
    network.bridges[NEW] = network.bridges.pop(OLD)
    network.got_login.clear()


def code_of(hubs: HubManager) -> TroubleCode | None:
    trouble = hubs.trouble_of("hub_hue")
    return None if trouble is None else trouble.code


# ---- watching ----
async def test_a_bridge_that_takes_the_login_is_known_from_then_on(
    core: MagicMock, hubs: HubManager
) -> None:
    await hubs.check_all()
    hub = only_hub(core)
    assert (hub.bridge_id, hub.certificate) == (BRIDGE_ID, CERTIFICATE)
    assert hubs.trouble_of("hub_hue") is None
    core.config_store.request_save.assert_called_once_with()
    await hubs.check_all()
    core.config_store.request_save.assert_called_once_with()


async def test_a_bridge_that_refuses_the_login_is_not_remembered(
    core: MagicMock, network: Network, hubs: HubManager
) -> None:
    network.bridges[OLD].knows_login = False
    await hubs.check_all()
    assert code_of(hubs) is TroubleCode.WRONG_LOGIN
    assert only_hub(core).bridge_id is None


async def test_trouble_keeps_its_start_and_ends(
    network: Network, hubs: HubManager
) -> None:
    bridge = network.bridges.pop(OLD)
    await hubs.check_all()
    first = hubs.trouble_of("hub_hue")
    assert first is not None
    assert first.code is TroubleCode.NO_ANSWER
    await hubs.check_all()
    again = hubs.trouble_of("hub_hue")
    assert again is not None
    assert again.since == first.since
    network.bridges[OLD] = bridge
    await hubs.check_all()
    assert hubs.trouble_of("hub_hue") is None


async def test_another_bridge_at_the_address_gets_no_login(
    network: Network, hubs: HubManager
) -> None:
    await hubs.check_all()
    network.got_login.clear()
    network.bridges[OLD] = Bridge(bridge_id="001788fffe000000", certificate="b" * 64)
    await hubs.check_all()
    assert code_of(hubs) is TroubleCode.WRONG_LOGIN
    assert network.got_login == []


async def test_a_new_certificate_at_the_address_is_told_once(
    core: MagicMock,
    network: Network,
    hubs: HubManager,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await hubs.check_all()
    network.got_login.clear()
    network.bridges[OLD].certificate = "b" * 64
    with caplog.at_level(logging.WARNING):
        await hubs.check_all()
        await hubs.check_all()
    assert caplog.text.count("another certificate") == 1
    assert hubs.trouble_of("hub_hue") is None
    assert only_hub(core).certificate == CERTIFICATE
    assert network.got_login == []


async def test_another_certificate_where_ledfx_followed_the_bridge_is_trouble(
    core: MagicMock, network: Network, hubs: HubManager
) -> None:
    """Somebody can have passed on what the bridge answered, until now."""
    await hubs.check_all()
    change_hub(core, found_at=OLD)
    network.got_login.clear()
    network.bridges[OLD].certificate = "b" * 64
    await hubs.check_all()
    assert code_of(hubs) is TroubleCode.WRONG_LOGIN
    assert network.got_login == []


async def test_a_bridge_without_a_login_says_so(
    core: MagicMock, network: Network, hubs: HubManager
) -> None:
    change_hub(core, login=None)
    await hubs.check_all()
    assert code_of(hubs) is TroubleCode.WRONG_LOGIN
    assert network.got_login == []


async def test_a_host_name_that_leads_nowhere(
    core: MagicMock, hubs: HubManager
) -> None:
    change_hub(core, address="gone.test")
    await hubs.check_all()
    assert code_of(hubs) is TroubleCode.UNKNOWN_HOST


async def test_an_openrgb_server_is_there_when_its_port_is_open(
    core: MagicMock, hubs: HubManager
) -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        entry = {
            "id": "hub_rgb",
            "type": "openrgb",
            "name": "OpenRGB server",
            "address": "127.0.0.1",
            "port": port,
        }
        core.config.hubs.append(HubEntry.model_validate(entry))
        await hubs.check_all()
        assert hubs.trouble_of("hub_rgb") is None
    await hubs.check_all()
    trouble = hubs.trouble_of("hub_rgb")
    assert trouble is not None
    assert trouble.code is TroubleCode.NO_ANSWER


async def test_the_trouble_of_a_removed_hub_is_forgotten(
    core: MagicMock, network: Network, hubs: HubManager
) -> None:
    network.bridges.clear()
    await hubs.check_all()
    assert hubs.trouble_of("hub_hue") is not None
    core.config.hubs.clear()
    await hubs.check_all()
    assert hubs.trouble_of("hub_hue") is None


def replace_config(core: MagicMock) -> None:
    """As an import does."""
    core.config_store.replaced = True


async def test_nothing_is_stored_in_an_imported_config(
    core: MagicMock, network: Network, hubs: HubManager
) -> None:
    network.meanwhile[OLD] = lambda: replace_config(core)
    await hubs.check_all()
    assert only_hub(core).bridge_id is None


async def test_a_hub_that_gets_another_address_is_not_taken_for_the_old_bridge(
    core: MagicMock, network: Network, hubs: HubManager
) -> None:
    network.meanwhile[OLD] = lambda: change_hub(core, address=NEW)
    await hubs.check_all()
    assert only_hub(core).bridge_id is None


async def test_trouble_at_an_address_is_not_that_of_the_next_one(
    core: MagicMock, network: Network, hubs: HubManager
) -> None:
    network.bridges.clear()
    network.meanwhile[OLD] = lambda: change_hub(core, address=NEW)
    await hubs.check_all()
    assert hubs.trouble_of("hub_hue") is None


async def test_the_hubs_are_asked_again_and_again(
    monkeypatch: pytest.MonkeyPatch, network: Network, hubs: HubManager
) -> None:
    monkeypatch.setattr(hubs_module, "SECONDS_BETWEEN_CHECKS", 0.01)
    network.bridges.clear()
    hubs.start()
    async with asyncio.timeout(5):
        while len(network.asked) < 3:
            await asyncio.sleep(0.01)


# ---- following ----
async def test_a_bridge_is_followed_with_all_its_devices(
    core: MagicMock, network: Network, hubs: HubManager
) -> None:
    await moved_to_new(network, hubs)
    core.config_store.request_save.reset_mock()
    hubs.bridge_announced(BRIDGE_ID, [IPv4Address(NEW)])
    await settled()
    assert only_hub(core).address == NEW
    assert only_hub(core).was_followed
    assert hubs.trouble_of("hub_hue") is None
    addresses = {device.config.ip_address for device in core.devices.values()}
    assert addresses == {NEW}
    core.config_store.request_save.assert_called()
    # Following needs no login: the devices send it when they connect.
    assert network.got_login == []


async def test_a_bridge_is_found_at_any_of_the_addresses_that_it_gives(
    core: MagicMock, network: Network, hubs: HubManager
) -> None:
    await moved_to_new(network, hubs)
    network.asked.clear()
    given = [OLD, "192.0.2.61", NEW, "192.0.2.62"]
    hubs.bridge_announced(BRIDGE_ID, [IPv4Address(address) for address in given])
    await settled()
    assert only_hub(core).address == NEW
    # The one that it had is asked first, and once.
    assert network.asked == [OLD, "192.0.2.61", NEW]


async def test_an_announcement_can_not_send_ledfx_everywhere(
    network: Network, hubs: HubManager
) -> None:
    await moved_to_new(network, hubs)
    network.asked.clear()
    given = [IPv4Address(f"192.0.2.{last}") for last in range(100, 200)]
    hubs.bridge_announced(BRIDGE_ID, given)
    await settled()
    assert len(network.asked) == 1 + hubs_module._MOST_ADDRESSES


async def test_a_hub_that_got_another_bridge_is_asked_at_once(
    core: MagicMock, network: Network
) -> None:
    """Not before the first check of all, which start() begins."""
    network.bridges[OLD] = Bridge()
    lounge = core.devices.get("lounge")
    core.devices.update_device_config(lounge, {"ip_address": "192.0.2.6"})
    await settled()
    assert network.asked == []

    core.hubs.start()
    await settled()
    network.asked.clear()
    core.devices.update_device_config(lounge, {"ip_address": "192.0.2.7"})
    await settled()
    assert network.asked == ["192.0.2.7"]


async def test_a_hub_that_got_another_bridge_is_not_moved_by_an_announcement(
    core: MagicMock, network: Network
) -> None:
    network.bridges[OLD] = Bridge()
    core.virtuals.remove_device("kitchen")
    await moved_to_new(network, core.hubs)
    changes = {"ip_address": "192.0.2.6", "username": "you"}

    def change() -> None:
        core.devices.update_device_config(core.devices.get("lounge"), changes)

    network.meanwhile[NEW] = change
    core.hubs.bridge_announced(BRIDGE_ID, [IPv4Address(NEW)])
    await settled()
    assert only_hub(core).address == "192.0.2.6"


async def test_each_device_hears_that_its_bridge_moved(
    monkeypatch: pytest.MonkeyPatch, network: Network, hubs: HubManager
) -> None:
    """And not of another address alone: that can be another bridge."""
    heard: list[tuple[str, str, str]] = []

    def hear(device: HueDevice, address: str, certificate: str) -> None:
        heard.append((device.id, address, certificate))

    monkeypatch.setattr(HueDevice, "bridge_moved", hear)
    await moved_to_new(network, hubs)
    hubs.bridge_announced(BRIDGE_ID, [IPv4Address(NEW)])
    await settled()
    assert heard == [("lounge", NEW, CERTIFICATE), ("kitchen", NEW, CERTIFICATE)]


@pytest.mark.parametrize(
    "found",
    [
        pytest.param(None, id="nobody"),
        pytest.param(Bridge(certificate="b" * 64), id="same id, other certificate"),
        pytest.param(Bridge(bridge_id="001788fffe000000"), id="other id"),
    ],
)
async def test_a_false_announcement_is_not_followed(
    core: MagicMock, network: Network, hubs: HubManager, found: Bridge | None
) -> None:
    await hubs.check_all()
    network.bridges = {} if found is None else {NEW: found}
    network.got_login.clear()
    hubs.bridge_announced(BRIDGE_ID, [IPv4Address(NEW)])
    await settled()
    assert only_hub(core).address == OLD
    assert NEW in network.asked
    assert network.got_login == []


async def test_a_bridge_that_still_answers_where_it_was_stays_there(
    core: MagicMock, network: Network, hubs: HubManager
) -> None:
    await hubs.check_all()
    network.bridges[NEW] = network.bridges[OLD]
    hubs.bridge_announced(BRIDGE_ID, [IPv4Address(NEW)])
    await settled()
    assert only_hub(core).address == OLD
    assert NEW not in network.asked


async def test_a_bridge_set_by_its_host_name_is_not_followed(
    core: MagicMock, network: Network, hubs: HubManager
) -> None:
    await moved_to_new(network, hubs)
    change_hub(core, address="gone.test")
    hubs.bridge_announced(BRIDGE_ID, [IPv4Address(NEW)])
    await settled()
    assert only_hub(core).address == "gone.test"


async def test_a_bridge_that_was_never_reached_is_not_followed(
    core: MagicMock, network: Network, hubs: HubManager
) -> None:
    network.bridges[NEW] = network.bridges.pop(OLD)
    hubs.bridge_announced(BRIDGE_ID, [IPv4Address(NEW)])
    await settled()
    assert only_hub(core).address == OLD
    assert network.asked == []


async def test_many_announcements_ask_once_in_a_while(
    monkeypatch: pytest.MonkeyPatch,
    core: MagicMock,
    network: Network,
    hubs: HubManager,
) -> None:
    monkeypatch.setattr(hubs_module, "SECONDS_BEFORE_ANOTHER_ADDRESS", 0.05)
    await hubs.check_all()
    bridge = network.bridges.pop(OLD)
    network.asked.clear()
    for last in range(10, 40):
        hubs.bridge_announced(BRIDGE_ID, [IPv4Address(f"192.0.2.{last}")])
    await settled()
    assert network.asked == [OLD, "192.0.2.10"]
    network.bridges[NEW] = bridge
    async with asyncio.timeout(5):
        while only_hub(core).address != NEW:
            hubs.bridge_announced(BRIDGE_ID, [IPv4Address(NEW)])
            await asyncio.sleep(0.01)


async def test_an_announcement_of_another_bridge_asks_nobody(
    core: MagicMock, network: Network, hubs: HubManager
) -> None:
    await moved_to_new(network, hubs)
    network.asked.clear()
    hubs.bridge_announced("001788fffe000000", [IPv4Address(NEW)])
    await settled()
    assert network.asked == []


async def test_an_announcement_of_the_known_address_asks_nobody(
    network: Network, hubs: HubManager
) -> None:
    await hubs.check_all()
    network.asked.clear()
    hubs.bridge_announced(BRIDGE_ID, [IPv4Address(OLD)])
    await settled()
    assert network.asked == []


async def test_a_hub_that_was_changed_meanwhile_is_left_alone(
    core: MagicMock, network: Network, hubs: HubManager
) -> None:
    await moved_to_new(network, hubs)
    network.meanwhile[NEW] = lambda: change_hub(core, address="192.0.2.77")
    hubs.bridge_announced(BRIDGE_ID, [IPv4Address(NEW)])
    await settled()
    assert NEW in network.asked
    assert only_hub(core).address == "192.0.2.77"


async def test_no_bridge_is_followed_into_an_imported_config(
    core: MagicMock, network: Network, hubs: HubManager
) -> None:
    await moved_to_new(network, hubs)
    network.meanwhile[NEW] = lambda: replace_config(core)
    hubs.bridge_announced(BRIDGE_ID, [IPv4Address(NEW)])
    await settled()
    assert NEW in network.asked
    assert only_hub(core).address == OLD


# ---- the whole LedFx ----
def test_ledfx_asks_its_hubs_from_its_start_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.core.freeze_what_stays", MagicMock())
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    monkeypatch.setattr(
        "ledfx.core.HttpServer",
        MagicMock(return_value=MagicMock(start=AsyncMock(), stop=AsyncMock())),
    )
    hub = hue_hub(address="gone.invalid")
    config = {"schema_version": CURRENT_SCHEMA_VERSION, "hubs": [hub]}
    (tmp_path / "config.json").write_text(json.dumps(config))
    monkeypatch.setattr("socket.getaddrinfo", MagicMock(side_effect=socket.gaierror))
    core = LedFxCore(str(tmp_path), offline_mode=True)

    async def run() -> TroubleCode | None:
        await core.async_start()
        async with asyncio.timeout(10):
            while code_of(core.hubs) is None:
                await asyncio.sleep(0.01)
        code = code_of(core.hubs)
        await core.async_stop(4)
        return code

    try:
        assert core.loop.run_until_complete(run()) is TroubleCode.UNKNOWN_HOST
    finally:
        core.loop.close()
