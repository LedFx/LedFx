"""The Spotify integration follows Soloist, Spotify's speaker program (#3138)."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from pydantic import JsonValue

from ledfx.errors import Conflict
from ledfx.integrations import IntegrationManager, Status
from ledfx.integrations.spotify import Spotify
from ledfx.messages import message_in
from ledfx.nowplaying.album_art.resolver import AlbumArtResolver
from ledfx.nowplaying.models import TrackMetadata
from ledfx.nowplaying.service import NowPlayingService
from tests.test_utilities.covers import show_cover
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_soloist import (
    CHOSEN,
    NOT_CHOSEN_YET,
    SONG,
    FakeSoloist,
    entity,
    playback_state,
    position,
    this_speaker,
)
from tests.test_utilities.fake_web import png_bytes
from tests.test_utilities.ports import port_of_its_own
from tests.test_utilities.sentences import key_of
from tests.test_utilities.waiting import until

# As older versions stored it: without a port.
STORED: dict[str, object] = {
    "integrations": [
        {"id": "spotify", "type": "spotify", "config": {"name": "Spotify"}, "data": {}}
    ]
}


@pytest.fixture
def lookup(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """In place of the search for a cover, which asks MusicBrainz."""
    lookup = MagicMock()
    monkeypatch.setattr(AlbumArtResolver, "on_track_changed", lookup)
    return lookup


@pytest.fixture
async def core(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lookup: MagicMock
) -> AsyncIterator[MagicMock]:
    monkeypatch.setattr("ledfx.integrations.spotify.RETRY_AFTER", 0.05)
    core = fake_ledfx(STORED)
    core.loop = asyncio.get_running_loop()
    core.config_dir = str(tmp_path)
    core.now_playing = NowPlayingService(core)
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)
    yield core
    await core.integrations.close_all_connections()


async def switched_on(core: MagicMock, port: int) -> Spotify:
    await core.integrations.update("spotify", {"name": "Spotify", "port": port})
    await core.integrations.set_active("spotify", True)
    return core.integrations.get_of_type("spotify", Spotify)


def shown(core: MagicMock) -> TrackMetadata | None:
    return core.now_playing.get_current().metadata


def where(core: MagicMock) -> tuple[float | None, bool | None] | None:
    """The second of the song, and whether it plays."""
    track = shown(core)
    return None if track is None else (track.position_now(), track.playing)


async def track_after(core: MagicMock, *messages: JsonValue) -> TrackMetadata:
    async with FakeSoloist(CHOSEN, *messages) as soloist:
        await switched_on(core, soloist.port)
        await until(lambda: shown(core) is not None)
        track = shown(core)
    assert track is not None
    return track


async def test_a_song_on_soloist_is_what_plays_now(core: MagicMock) -> None:
    """LedFx came in the middle of it: what Soloist says is 40 seconds old."""
    track = await track_after(
        core, playback_state(SONG, position(45000, seconds_ago=40))
    )

    assert (track.title, track.artist, track.album) == (
        "My Song",
        "First Artist",
        "My Album",
    )
    assert track.track_id == "spotify:track:2JRo0gjbX4GrCqBYdRohoo"
    assert (track.duration, track.playing) == (210, True)
    assert track.position == pytest.approx(85, abs=2)
    assert track.artwork_url is None  # Spotify's covers may not be changed


@pytest.mark.parametrize("allowed", [False, True])
async def test_a_songs_cover_is_searched_only_when_people_allow_it(
    core: MagicMock, lookup: MagicMock, allowed: bool
) -> None:
    """The search tells MusicBrainz what plays."""
    core.config.now_playing_enabled = allowed
    await track_after(core, playback_state(SONG, position(45000)))

    assert lookup.call_count == int(allowed)


async def test_the_cover_goes_and_the_song_stays_when_people_stop_the_search(
    core: MagicMock,
) -> None:
    async with FakeSoloist(CHOSEN, playback_state(SONG, position(45000))) as soloist:
        await switched_on(core, soloist.port)
        await until(lambda: shown(core) is not None)
        assert show_cover(core.now_playing, "spotify", png_bytes(4, 4), "image/png")
        core.now_playing.purge()

        assert core.now_playing.get_current().artwork is None
        assert shown(core) is not None


async def test_a_search_that_still_runs_ends_when_people_stop_it(
    core: MagicMock,
) -> None:
    search = asyncio.create_task(asyncio.Event().wait())
    core.now_playing._art_resolver._resolve_task = search
    core.now_playing.purge()
    await asyncio.wait([search], timeout=5)
    assert search.cancelled()


async def test_a_song_on_a_phone_shows_only_once_soloist_takes_over(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In the order of the real one: that it is the active speaker comes last."""
    told: list[TrackMetadata] = []
    tell = core.now_playing.set_metadata

    def set_metadata(source_id: str, track: TrackMetadata) -> bool:
        told.append(track)
        return tell(source_id, track)

    monkeypatch.setattr(core.now_playing, "set_metadata", set_metadata)
    on_the_phone = [
        playback_state(SONG, position(3000), is_active=False),
        playback_state(SONG, position(3000, speed=0), status="idle", is_active=False),
        playback_state(SONG, position(0, speed=0), status="buffering", is_active=False),
        playback_state(SONG, position(3200), is_active=False),
        {"type": "position_sync", "position": position(3300)},
    ]
    async with FakeSoloist({**CHOSEN, "is_active": False}, *on_the_phone) as soloist:
        await switched_on(core, soloist.port)
        await until(lambda: bool(soloist.clients))
        await soloist.say(this_speaker(True))
        await until(lambda: shown(core) is not None)

    [track] = told
    assert track.playing
    assert track.position == pytest.approx(3.3, abs=2)


async def test_a_pause_and_a_seek_are_followed(core: MagicMock) -> None:
    async with FakeSoloist(CHOSEN, playback_state(SONG, position(45000))) as soloist:
        await switched_on(core, soloist.port)
        await until(lambda: shown(core) is not None)

        at_50 = position(50000, speed=0)
        await soloist.say(playback_state(SONG, at_50, status="paused"))
        await until(lambda: where(core) == (50, False))

        await soloist.say(
            {"type": "position_sync", "position": position(120000, speed=0)}
        )
        await until(lambda: where(core) == (120, False))
        track = shown(core)
        assert track is not None
        assert track.title == "My Song"


async def test_soloist_gets_the_commands_that_it_takes_now(core: MagicMock) -> None:
    start = playback_state(
        SONG, position(45000), takes=("skip_next", "skip_prev", "pause", "shuffle")
    )
    async with FakeSoloist(CHOSEN, start) as soloist:
        await switched_on(core, soloist.port)
        await until(lambda: shown(core) is not None)
        for action in ("pause", "next", "previous"):
            await core.now_playing.control(action)
        with pytest.raises(Conflict):
            await core.now_playing.control("play")

        paused = position(50000, speed=0)
        await soloist.say(playback_state(SONG, paused, status="paused", takes=["play"]))
        await until(lambda: where(core) == (50, False))
        await core.now_playing.control("play")
        await until(lambda: len(soloist.received) == 4)
    assert soloist.received == [
        {"type": "command", "command": command}
        for command in ("pause", "skip_next", "skip_prev", "play")
    ]


async def test_a_skip_is_no_pause(core: MagicMock) -> None:
    async with FakeSoloist(CHOSEN, playback_state(SONG, position(45000))) as soloist:
        await switched_on(core, soloist.port)
        await until(lambda: shown(core) is not None)
        next_song = entity("spotify:track:2", "Next Song")
        loading = position(0, speed=0)
        await soloist.say(playback_state(next_song, loading, status="buffering"))
        await until(lambda: getattr(shown(core), "title", None) == "Next Song")
        track = shown(core)
        assert track is not None
        assert track.playing


@pytest.mark.parametrize(
    "goes",
    [
        this_speaker(False),
        playback_state(SONG, position(45000), is_active=False),
        playback_state({"uri": "", "entity_type": "", "decorations": {}}, position(0)),
        NOT_CHOSEN_YET,
    ],
    ids=["another speaker", "inactive", "nothing plays", "logged out"],
)
async def test_the_song_goes_when_soloist_plays_it_no_more(
    core: MagicMock, goes: JsonValue
) -> None:
    async with FakeSoloist(CHOSEN, playback_state(SONG, position(45000))) as soloist:
        await switched_on(core, soloist.port)
        await until(lambda: shown(core) is not None)
        await soloist.say(goes)
        await until(lambda: shown(core) is None)


@pytest.mark.parametrize(
    "item",
    [entity("spotify:ad:1", "Buy this"), entity("spotify:episode:1", "Episode 1")],
)
async def test_an_advert_and_a_podcast_are_no_songs(
    core: MagicMock, item: JsonValue
) -> None:
    track = await track_after(core, playback_state(item, position(0)))

    assert track.title in ("Buy this", "Episode 1")
    assert (track.artist, track.album, track.track_id) == (None, None, None)


async def test_ledfx_says_to_choose_soloist_until_somebody_does(
    core: MagicMock,
) -> None:
    async with FakeSoloist(NOT_CHOSEN_YET) as soloist:
        spotify = await switched_on(core, soloist.port)
        await until(lambda: spotify.trouble is not None)
        assert spotify.trouble is not None
        message = message_in(spotify.trouble.told)
        assert message is not None
        assert message.key == "spotify_soloist_not_chosen"
        assert message.values == {"speaker": "LedFx"}
        assert spotify.status == Status.CONNECTING

        await soloist.say(CHOSEN, {"type": "volume_changed", "volume": 42})
        await until(lambda: spotify.status == Status.CONNECTED)
        assert spotify.trouble is None
        # LedFx only listens: before the login each question is an error.
        assert soloist.received == []


async def test_ledfx_connects_when_soloist_starts_and_after_a_restart(
    core: MagicMock,
) -> None:
    port = port_of_its_own()
    spotify = await switched_on(core, port)
    await until(lambda: spotify.trouble is not None)
    assert spotify.trouble is not None
    assert key_of(spotify.trouble.told) == "spotify_soloist_not_answering"
    playing = playback_state(SONG, position(45000))

    async with FakeSoloist(CHOSEN, playing, port=port):
        await until(lambda: shown(core) is not None)
        assert spotify.status == Status.CONNECTED
    await until(lambda: shown(core) is None)
    assert spotify.status == Status.CONNECTING

    async with FakeSoloist(CHOSEN, playing, port=port):
        await until(lambda: shown(core) is not None)


async def test_switched_off_it_lets_the_song_go(core: MagicMock) -> None:
    async with FakeSoloist(CHOSEN, playback_state(SONG, position(45000))) as soloist:
        spotify = await switched_on(core, soloist.port)
        await until(lambda: shown(core) is not None)
        await core.integrations.set_active("spotify", False)
        await until(lambda: spotify.status == Status.DISCONNECTED)
        assert shown(core) is None


async def test_v1_calls_it_connected_without_soloist(core: MagicMock) -> None:
    """LedFx's old page follows Spotify by itself, and only while it is that."""
    spotify = await switched_on(core, port_of_its_own())
    await until(lambda: spotify.trouble is not None)

    assert spotify.status == Status.CONNECTING
    assert spotify.status_in_v1 == Status.CONNECTED
    await core.integrations.set_active("spotify", False)
    assert spotify.status_in_v1 == Status.DISCONNECTED  # while it still closes
