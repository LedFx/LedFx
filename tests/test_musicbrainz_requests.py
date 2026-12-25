"""How many requests MusicBrainz gets, when, and what comes of a refused one.

It answers "currently busy" to many of them, however slowly it is asked."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from unittest.mock import AsyncMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from ledfx.nowplaying.album_art import musicbrainz
from ledfx.nowplaying.album_art.base import SearchFailed
from ledfx.nowplaying.album_art.musicbrainz import MusicBrainzArtProvider
from ledfx.nowplaying.models import TrackMetadata
from tests.test_utilities.clock import HandClock

SONG = TrackMetadata("mpris", title="Song", artist="Artist", album="Album")
OTHER_SONG = TrackMetadata("mpris", title="Other", artist="Artist")


def recording(
    mbid: str, title: str = "Song", artist: str = "Artist", kind: str | None = None
) -> dict[str, object]:
    """A song on one release. The kind is that of a compilation, for example."""
    credit = [{"name": artist}]
    group = {"primary-type": "Album", "secondary-types": [kind] if kind else []}
    release = {
        "id": mbid,
        "title": "Album",
        "artist-credit": credit,
        "release-group": group,
    }
    return {
        "id": f"recording on {mbid}",
        "score": 100,
        "title": title,
        "artist-credit": credit,
        "releases": [release],
    }


@dataclass
class MusicBrainz:
    """Gives these answers, one after the other, and then finds nothing."""

    clock: HandClock
    answers: list[web.Response] = field(default_factory=list)
    asked_at: list[float] = field(default_factory=list)

    def finds(self, *recordings: dict[str, object]) -> None:
        self.answers.append(web.json_response({"recordings": recordings}))

    def is_busy(self, times: int = 1, retry_after: str | None = "1") -> None:
        headers = {} if retry_after is None else {"Retry-After": retry_after}
        self.answers += [
            web.Response(status=503, headers=headers) for _ in range(times)
        ]

    async def answer(self, request: web.Request) -> web.Response:
        self.asked_at.append(self.clock.now)
        if self.answers:
            return self.answers.pop(0)
        return web.json_response({"recordings": []})

    def pauses(self) -> list[float]:
        return [
            round(later - earlier, 3)
            for earlier, later in zip(self.asked_at, self.asked_at[1:], strict=False)
        ]


@pytest.fixture
async def server(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MusicBrainz]:
    clock = HandClock()

    async def sleep(seconds: float) -> None:
        clock.now += seconds
        await asyncio.sleep(0)

    monkeypatch.setattr(musicbrainz, "monotonic", clock)
    monkeypatch.setattr(musicbrainz, "sleep", sleep)
    musicbrainz_ = MusicBrainz(clock)
    app = web.Application()
    app.router.add_get("/", musicbrainz_.answer)
    async with TestServer(app) as http:
        monkeypatch.setattr(musicbrainz, "_MB_SEARCH_URL", str(http.make_url("/")))
        yield musicbrainz_


@pytest.fixture
def covers(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """The Cover Art Archive: the cover of each release is its id."""
    fetch = AsyncMock(side_effect=str.encode)
    monkeypatch.setattr(MusicBrainzArtProvider, "_fetch_cover_art", fetch)
    return fetch


async def test_requests_are_a_second_apart_whatever_song_asks(
    server: MusicBrainz, covers: AsyncMock
) -> None:
    provider = MusicBrainzArtProvider()
    assert await provider.resolve(SONG) is None
    assert await provider.resolve(OTHER_SONG) is None
    assert len(server.asked_at) == 7  # each has several ways to ask
    assert min(server.pauses()) >= 1

    server.clock.now += 60
    before = server.clock.now
    await provider.resolve(SONG)
    assert server.asked_at[7] == before  # nobody asked lately: at once


async def test_a_good_cover_ends_the_search(
    server: MusicBrainz, covers: AsyncMock
) -> None:
    server.finds(recording("best of", kind="Compilation"), recording("good"))
    assert await MusicBrainzArtProvider().resolve(SONG) == b"good"
    assert len(server.asked_at) == 1


@pytest.mark.parametrize(
    "poor",
    [
        recording("poor", kind="Compilation"),
        recording("poor", kind="Live"),
        recording("poor", title="Song (live)"),
        recording("poor", artist="Someone Else"),
    ],
)
async def test_a_poor_cover_waits_for_what_else_there_is(
    server: MusicBrainz, covers: AsyncMock, poor: dict[str, object]
) -> None:
    server.finds(poor)
    server.finds(recording("good"))
    assert await MusicBrainzArtProvider().resolve(SONG) == b"good"

    server.finds(poor)
    assert await MusicBrainzArtProvider().resolve(SONG) == b"poor"


async def test_a_release_without_a_cover_is_asked_for_once(
    server: MusicBrainz, covers: AsyncMock
) -> None:
    covers.side_effect = [None, b"cover"]
    server.finds(recording("bare"))
    server.finds(recording("bare"), recording("good"))
    assert await MusicBrainzArtProvider().resolve(SONG) == b"cover"
    assert [call.args for call in covers.await_args_list] == [("bare",), ("good",)]


@pytest.mark.parametrize("retry_after", ["1", None, "Fri, 25 Dec 2026 12:00:00 GMT"])
async def test_a_busy_server_is_asked_again(
    server: MusicBrainz, covers: AsyncMock, retry_after: str | None
) -> None:
    server.is_busy(retry_after=retry_after)
    server.is_busy(retry_after="7")
    server.finds(recording("good"))
    assert await MusicBrainzArtProvider().resolve(SONG) == b"good"
    assert server.pauses() == [2, 7]


async def test_a_server_that_stays_busy_does_not_say_that_there_is_no_cover(
    server: MusicBrainz, covers: AsyncMock
) -> None:
    server.is_busy(times=5)
    # What a looser search would find.
    server.finds(recording("wrong", artist="Someone Else"))
    with pytest.raises(SearchFailed):
        await MusicBrainzArtProvider().resolve(SONG)
    assert server.pauses() == [2, 5, 10, 15]
    covers.assert_not_awaited()


async def test_a_poor_cover_is_better_than_none_when_the_server_gets_busy(
    server: MusicBrainz, covers: AsyncMock
) -> None:
    server.finds(recording("poor", kind="Compilation"))
    server.is_busy(times=20)
    assert await MusicBrainzArtProvider().resolve(SONG) == b"poor"


async def test_a_long_wait_that_the_server_asks_for_is_kept_by_the_next_song(
    server: MusicBrainz, covers: AsyncMock
) -> None:
    provider = MusicBrainzArtProvider()
    server.is_busy(retry_after="600")
    for song in (SONG, OTHER_SONG):
        with pytest.raises(SearchFailed):
            await provider.resolve(song)
    assert len(server.asked_at) == 1

    server.clock.now += 600
    server.finds(recording("good", title="Other"))
    assert await provider.resolve(OTHER_SONG) == b"good"


async def test_an_odd_answer_does_not_say_that_there_is_no_cover(
    server: MusicBrainz, covers: AsyncMock
) -> None:
    """A hotel's login page, for example."""
    server.answers.append(web.Response(text="Welcome"))
    with pytest.raises(SearchFailed):
        await MusicBrainzArtProvider().resolve(SONG)
    assert len(server.asked_at) == 1
