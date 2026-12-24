"""What a search for Music Assistant says of the servers that answer."""

from dataclasses import replace
from ipaddress import IPv4Address

import pytest

from ledfx.mdns import Mdns
from ledfx.music_assistant_discovery import (
    MUSIC_ASSISTANT_SERVICE,
    FoundMusicAssistant,
    find_music_assistant,
)
from tests.test_utilities.fake_mdns import Advertised, FakeMdns

# As the real 2.11.0 tells it.
SERVER = Advertised(
    f"0123abcd.{MUSIC_ASSISTANT_SERVICE}",
    "musicassistant.local.",
    IPv4Address("192.0.2.7"),
    port=8096,
    properties={
        "name": "Our music",
        "server_id": "0123abcd",
        "server_version": "2.11.0",
        "schema_version": "133",
        "base_url": "https://secret.example.com",
        "homeassistant_addon": "False",
        "onboard_done": "True",
    },
)


async def search(
    monkeypatch: pytest.MonkeyPatch, server: Advertised
) -> list[FoundMusicAssistant]:
    FakeMdns(server).install(monkeypatch)
    found: list[FoundMusicAssistant] = []
    await find_music_assistant(Mdns([MUSIC_ASSISTANT_SERVICE]), found, seconds=0.05)
    return found


async def test_it_reports_a_server(monkeypatch: pytest.MonkeyPatch) -> None:
    assert await search(monkeypatch, SERVER) == [
        FoundMusicAssistant("music_assistant", "Our music", "192.0.2.7", 8096)
    ]


@pytest.mark.parametrize("name", ["Music Assistant (0d7a5701342c)", None])
async def test_a_name_that_nobody_gave_it_is_left_out(
    monkeypatch: pytest.MonkeyPatch, name: str | None
) -> None:
    """Before 2.8 it tells none, and later one with the name of its computer or
    container."""
    unnamed = replace(SERVER, port=None, properties={"name": name} if name else {})
    assert await search(monkeypatch, unnamed) == [
        FoundMusicAssistant("music_assistant", "Music Assistant", "192.0.2.7", 8095)
    ]
