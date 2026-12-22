"""Which hubs LedFx has at an address where a bridge or server was found."""

import socket
from collections.abc import AsyncIterator
from ipaddress import IPv4Address
from types import SimpleNamespace
from unittest.mock import MagicMock

import psutil
import pytest

from ledfx.configuration.models import HubType
from ledfx.hubs import HubManager
from tests.test_utilities.device_core import ADDRESS_OF_HOST, core_on_a_fake_network

HUE_AT = IPv4Address("192.0.2.4")
SERVER_AT = IPv4Address("127.0.0.1")
# The address of the computer that runs LedFx.
OWN_ADDRESS = IPv4Address("192.0.2.20")


def hub(hub_id: str, hub_type: str, address: str, port: int) -> dict[str, object]:
    return {
        "id": hub_id,
        "type": hub_type,
        "name": hub_id,
        "address": address,
        "port": port,
    }


CONFIG: dict[str, object] = {
    "hubs": [
        hub("one-login", "hue", "192.0.2.4", 443),
        hub("other-login", "hue", "192.0.2.4", 443),
        hub("other-bridge", "hue", "192.0.2.5", 443),
        hub("by-name", "hue", "hue.test", 443),
        hub("here", "openrgb", "localhost", 6742),
        hub("here-too", "openrgb", "127.0.0.1", 6742),
        hub("other-port", "openrgb", "127.0.0.1", 6743),
        hub("in-the-network", "openrgb", "192.0.2.20", 6742),
        hub("other-computer", "openrgb", "192.0.2.21", 6742),
    ],
    "devices": [
        {
            "id": "lounge",
            "type": "hue",
            "hub_id": "by-name",
            "config": {"name": "Lounge", "group_name": "Lounge"},
        }
    ],
}


@pytest.fixture
async def core(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    vpn = SimpleNamespace(
        family=socket.AF_INET, address=str(OWN_ADDRESS), netmask=None, ptp="10.0.0.1"
    )
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: {"tun0": [vpn]})
    async with core_on_a_fake_network(monkeypatch, CONFIG) as core:
        core.hosts = ["192.0.2.30"]  # never the addresses of a VPN
        yield core


@pytest.mark.parametrize(
    ("hub_type", "address", "port", "found"),
    [
        ("hue", HUE_AT, 443, ["one-login", "other-login"]),
        ("hue", HUE_AT, 444, []),
        ("hue", IPv4Address("192.0.2.6"), 443, []),
        ("openrgb", HUE_AT, 443, []),
        ("openrgb", HUE_AT, 6742, []),
        ("openrgb", SERVER_AT, 6742, ["here", "here-too", "in-the-network"]),
        ("openrgb", OWN_ADDRESS, 6742, ["here", "here-too", "in-the-network"]),
        ("openrgb", IPv4Address("192.0.2.21"), 6742, ["other-computer"]),
        ("openrgb", IPv4Address("127.0.1.1"), 6743, ["other-port"]),
    ],
)
async def test_the_hubs_at_an_address(
    core: MagicMock,
    hub_type: HubType,
    address: IPv4Address,
    port: int,
    found: list[str],
) -> None:
    hubs = HubManager(core).at(hub_type, address, port)
    assert [hub.id for hub in hubs] == found


async def test_a_hub_with_a_host_name_is_where_its_device_looked_it_up(
    core: MagicMock,
) -> None:
    address = IPv4Address(ADDRESS_OF_HOST["hue.test"])
    assert HubManager(core).at("hue", address, 443) == []
    await core.devices.get("lounge").resolve_address()
    (hub,) = HubManager(core).at("hue", address, 443)
    assert hub.id == "by-name"
    assert HubManager(core).at("hue", HUE_AT, 443) != [hub]


async def test_a_host_name_can_be_of_this_computer(core: MagicMock) -> None:
    address = ADDRESS_OF_HOST["hue.test"]
    assert IPv4Address(address).is_loopback and address != str(SERVER_AT)
    await core.devices.get("lounge").resolve_address()
    for own in (SERVER_AT, OWN_ADDRESS):
        (hub,) = HubManager(core).at("hue", own, 443)
        assert hub.id == "by-name"


async def test_the_system_does_not_say_which_addresses_it_has(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(psutil, "net_if_addrs", MagicMock(side_effect=OSError))
    hubs = HubManager(core)
    assert [hub.id for hub in hubs.at("openrgb", OWN_ADDRESS, 6742)] == [
        "in-the-network"
    ]
