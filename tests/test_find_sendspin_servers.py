"""What a search for Sendspin servers says of those that answer. What v1 makes of
it, the addresses and the urls are in v1_golden/test_sendspin_discover_golden."""

from dataclasses import replace
from ipaddress import IPv4Address

import pytest

from ledfx import mdns_manager
from ledfx.sendspin.discovery import (
    SENDSPIN_SERVICE,
    FoundSendspinServer,
    find_sendspin_servers,
)
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_mdns import Advertised, FakeMdns

KITCHEN = Advertised(
    f"Eg-HpzjKb8In1EqfW_x.{SENDSPIN_SERVICE}",
    "kitchen.local.",
    IPv4Address("192.0.2.7"),
    port=8927,
    properties={"name": "Kitchen", "path": "/sendspin"},
)
URL = "ws://192.0.2.7:8927/sendspin"


async def search(
    monkeypatch: pytest.MonkeyPatch, *services: Advertised, stored: str = "ws://x/"
) -> list[FoundSendspinServer]:
    FakeMdns(*services).install(monkeypatch, mdns_manager)
    ledfx = fake_ledfx({"sendspin_servers": {"oven": {"server_url": stored}}})
    found: list[FoundSendspinServer] = []
    await find_sendspin_servers(ledfx.sendspin_servers, found, seconds=0.05)
    return found


@pytest.mark.parametrize(
    ("stored", "server_id"),
    [
        ("ws://192.0.2.9:8927/sendspin", None),
        (URL, "oven"),
        # A search finds no login or token: the one LedFx has keeps its own.
        ("ws://me:secret@192.0.2.7:8927/sendspin?token=t", "oven"),
        ("ws://me:secret@192.0.2.7:8927/other", None),
    ],
)
async def test_it_reports_a_server_and_the_one_ledfx_has(
    monkeypatch: pytest.MonkeyPatch, stored: str, server_id: str | None
) -> None:
    assert await search(monkeypatch, KITCHEN, stored=stored) == [
        FoundSendspinServer("Kitchen", "192.0.2.7", 8927, URL, server_id)
    ]


async def test_an_address_that_leads_nowhere_is_passed_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Some servers announce the address they listen on: every one."""
    listens_on_all = replace(
        KITCHEN,
        address=IPv4Address("0.0.0.0"),
        second_address=KITCHEN.address,
    )
    (found,) = await search(monkeypatch, listens_on_all)
    assert found.address == "192.0.2.7"


@pytest.mark.parametrize(
    ("sent", "shown"),
    [
        ("  Küche 🎵 ", "Küche 🎵"),
        ("x" * 200, "x" * 128),
        (None, "Eg-HpzjKb8In1EqfW_x"),
        ("", "Eg-HpzjKb8In1EqfW_x"),
        ("   ", "Eg-HpzjKb8In1EqfW_x"),
        (b"Caf\xe9", "Eg-HpzjKb8In1EqfW_x"),
        ("Living\nroom", "Eg-HpzjKb8In1EqfW_x"),
        ("Living\x00room", "Eg-HpzjKb8In1EqfW_x"),
    ],
)
async def test_it_shows_only_a_usable_name(
    monkeypatch: pytest.MonkeyPatch, sent: str | bytes | None, shown: str
) -> None:
    named = Advertised(
        KITCHEN.name, KITCHEN.server, KITCHEN.address, properties={"name": sent}
    )
    (found,) = await search(monkeypatch, named)
    assert found.name == shown


async def test_a_server_that_cannot_be_read_costs_only_itself(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # DNS allows no name with a control character.
    bad = Advertised(f"bad\x07name.{SENDSPIN_SERVICE}", "bad.local.")
    assert [server.name for server in await search(monkeypatch, bad, KITCHEN)] == [
        "Kitchen"
    ]
