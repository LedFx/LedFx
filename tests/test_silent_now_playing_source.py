"""A source that names no track, as a connected Sendspin server that plays nothing,
doesn't hide what another one plays."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.nowplaying.models import TrackMetadata
from ledfx.nowplaying.service import NowPlayingService
from tests.test_utilities.covers import show_cover
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_web import png_bytes


@pytest.fixture
async def service(
    tmp_path: Path, finds_no_album_art: None
) -> AsyncIterator[NowPlayingService]:
    core: MagicMock = fake_ledfx()
    core.loop = asyncio.get_running_loop()
    core.config_dir = str(tmp_path)
    service = NowPlayingService(core)
    yield service
    service.cancel_album_art_lookup()


def tell(
    service: NowPlayingService, source: str, title: str | None, position: float = 0
) -> None:
    track = TrackMetadata(
        source_id=source, title=title, position=position, playing=title is not None
    )
    service.set_metadata(source, track)


def shown(service: NowPlayingService) -> tuple[str | None, str | None]:
    state = service.get_current()
    title = None if state.metadata is None else state.metadata.title
    return state.active_source_id, title


async def test_a_song_shows_while_the_server_is_silent(
    service: NowPlayingService,
) -> None:
    tell(service, "sendspin", None)
    tell(service, "spotify", "Song")
    assert shown(service) == ("spotify", "Song")

    tell(service, "sendspin", None)
    assert shown(service) == ("spotify", "Song")

    tell(service, "sendspin", "From the server")
    assert shown(service) == ("sendspin", "From the server")


@pytest.mark.parametrize("ends", ["it falls silent", "it goes away"])
async def test_the_song_that_plays_meanwhile_shows_when_the_server_ends(
    service: NowPlayingService, ends: str
) -> None:
    tell(service, "mpris", "A video", 10)
    tell(service, "sendspin", "From the server")
    tell(service, "spotify", "Song", 30)
    assert shown(service) == ("sendspin", "From the server")

    if ends == "it falls silent":
        tell(service, "sendspin", None)
    else:
        service.clear("sendspin")
    assert shown(service) == ("spotify", "Song")
    song = service.get_current().metadata
    assert song is not None
    assert song.position_now() == pytest.approx(30, abs=2)

    service.clear("spotify")
    assert shown(service) == ("mpris", "A video")
    service.clear("mpris")
    assert shown(service) == (None, None)


async def test_the_song_shows_once_the_server_has_taken_its_cover_away_too(
    service: NowPlayingService,
) -> None:
    """Music Assistant's stop clears the track first, and then the cover."""
    tell(service, "spotify", "Song")
    tell(service, "sendspin", "From the server")
    assert show_cover(service, "sendspin", png_bytes(4, 4), "image/png")
    tell(service, "sendspin", None)
    service.clear_artwork("sendspin")
    assert shown(service) == ("spotify", "Song")


async def test_a_song_that_ended_meanwhile_does_not_come_back(
    service: NowPlayingService,
) -> None:
    tell(service, "spotify", "Song")
    tell(service, "sendspin", "From the server")
    service.clear("spotify")
    service.clear("sendspin")
    assert shown(service) == (None, None)


async def test_a_cover_that_comes_before_its_track_keeps_its_place(
    service: NowPlayingService,
) -> None:
    """A Sendspin server can send the cover first."""
    tell(service, "spotify", "Song")
    cover = service.prepare_artwork("sendspin", png_bytes(4, 4), "image/png")
    assert cover is not None
    assert service.publish_artwork(cover, activate=True)
    tell(service, "sendspin", None)
    tell(service, "spotify", "Next Song")
    tell(service, "sendspin", "From the server")

    assert shown(service) == ("sendspin", "From the server")
    artwork = service.get_current().artwork
    assert artwork is not None
    assert artwork.source_id == "sendspin"


async def test_players_that_people_switch_off_do_not_come_back(
    service: NowPlayingService,
) -> None:
    tell(service, "mpris", "A video")
    tell(service, "sendspin", "From the server")
    assert show_cover(service, "sendspin", png_bytes(4, 4), "image/png")
    service.purge()
    service.clear("sendspin")
    assert shown(service) == (None, None)
