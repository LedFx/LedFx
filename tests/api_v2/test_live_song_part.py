"""subscribe_song_part over the websocket."""

import asyncio
from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from ledfx.api.v2.live import close, song_part
from ledfx.effects.audio import SECTION_BUILDUP, SECTION_DROP, SongSection
from ledfx.song_parts import SongParts
from tests.api_v2.live_client import Json, LiveServer, serve_live
from tests.test_utilities.waiting import until
from tests.test_utilities.websocket_server import make_core


@pytest.fixture
async def parts() -> SongParts:
    return SongParts(
        SimpleNamespace(
            loop=asyncio.get_running_loop(),
            audio_service=SimpleNamespace(hears_sound=True),
        )
    )


@pytest.fixture
async def server(parts: SongParts) -> AsyncIterator[LiveServer]:
    core = make_core()
    core.song_parts = parts
    async with serve_live(core, [song_part.live, close.live]) as served:
        yield served


def hear(parts: SongParts, section: int) -> None:
    audio = MagicMock()
    audio.sections.return_value = SongSection(section, 0.5, 0.0, False)
    parts.hear(audio)


def said(part: str | None) -> Json:
    return {"type": "song_part", "id": 7, "part": part}


async def test_the_part_comes_at_once_and_when_it_changes(
    server: LiveServer, parts: SongParts
) -> None:
    client = await server.connect()
    answer = await client.ask("subscribe_song_part", 7)
    assert answer == {"type": "ok", "id": 7, "fps": None}
    assert await client.receive() == said(None)  # no block of sound has come yet
    hear(parts, SECTION_BUILDUP)
    assert await client.receive() == said("build")
    hear(parts, SECTION_BUILDUP)
    await client.expect_nothing_more()

    another = await server.connect()
    await another.ask("subscribe_song_part", 7)
    assert await another.receive() == said("build")
    hear(parts, SECTION_DROP)
    assert await client.receive() == await another.receive() == said("drop")


@pytest.mark.parametrize("closes", [True, False])
async def test_nobody_watches_once_the_client_has_closed_it_or_is_gone(
    server: LiveServer, parts: SongParts, closes: bool
) -> None:
    client = await server.connect()
    await client.ask("subscribe_song_part", 7)
    assert len(parts._watchers) == 1
    if closes:
        await client.send("close", 7)
    else:
        await client.socket.close()
    await until(lambda: parts._watchers == ())
