"""A source that plays comes before one that is paused, whatever their ranks."""

import asyncio
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.nowplaying.models import TrackMetadata
from ledfx.nowplaying.service import NowPlayingService
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_web import png_bytes

PAUSE_COUNTS_AFTER_S = "ledfx.nowplaying.service.PAUSE_COUNTS_AFTER_S"


@pytest.fixture
async def service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, finds_no_album_art: None
) -> AsyncIterator[NowPlayingService]:
    monkeypatch.setattr(PAUSE_COUNTS_AFTER_S, 0.02)
    core: MagicMock = fake_ledfx()
    core.loop = asyncio.get_running_loop()
    core.config_dir = str(tmp_path)
    service = NowPlayingService(core)
    yield service
    service.cancel_album_art_lookup()


def tell(service: NowPlayingService, source: str, title: str, *, playing: bool) -> None:
    track = TrackMetadata(source_id=source, title=title, position=5, playing=playing)
    service.set_metadata(source, track)


def shown(service: NowPlayingService) -> str | None:
    metadata = service.get_current().metadata
    return None if metadata is None else metadata.title


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.005)


async def test_what_plays_shows_once_the_other_is_paused(
    service: NowPlayingService,
) -> None:
    tell(service, "sendspin", "On LedFx", playing=True)
    tell(service, "spotify", "Elsewhere", playing=True)
    assert shown(service) == "On LedFx"

    tell(service, "sendspin", "On LedFx", playing=False)
    await until(lambda: shown(service) == "Elsewhere")

    tell(service, "sendspin", "On LedFx", playing=True)
    assert shown(service) == "On LedFx"


async def test_what_starts_while_the_other_is_paused_shows_at_once(
    service: NowPlayingService,
) -> None:
    tell(service, "sendspin", "On LedFx", playing=False)
    await asyncio.sleep(0.1)
    assert shown(service) == "On LedFx"
    tell(service, "mpris", "A video", playing=False)
    assert shown(service) == "On LedFx"
    tell(service, "mpris", "A video", playing=True)
    assert shown(service) == "A video"


async def test_a_track_that_loads_is_no_pause(
    service: NowPlayingService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(PAUSE_COUNTS_AFTER_S, 3600)
    tell(service, "sendspin", "On LedFx", playing=True)
    tell(service, "sendspin", "Next", playing=False)
    tell(service, "spotify", "Elsewhere", playing=True)
    assert shown(service) == "Next"


async def test_a_track_that_went_on_in_time_keeps_its_place(
    service: NowPlayingService,
) -> None:
    tell(service, "spotify", "Elsewhere", playing=True)
    tell(service, "sendspin", "On LedFx", playing=True)
    tell(service, "sendspin", "On LedFx", playing=False)
    tell(service, "sendspin", "On LedFx", playing=True)
    await asyncio.sleep(0.1)
    assert shown(service) == "On LedFx"


async def test_when_all_are_paused_the_last_one_stays(
    service: NowPlayingService,
) -> None:
    tell(service, "sendspin", "On LedFx", playing=False)
    tell(service, "spotify", "Elsewhere", playing=True)
    await until(lambda: shown(service) == "Elsewhere")
    tell(service, "spotify", "Elsewhere", playing=False)
    tell(service, "sendspin", "On LedFx", playing=False)
    await asyncio.sleep(0.1)
    assert shown(service) == "Elsewhere"


async def test_a_paused_player_that_says_nothing_of_it_counts_as_playing(
    service: NowPlayingService,
) -> None:
    track = TrackMetadata(source_id="sendspin", title="On LedFx")
    service.set_metadata("sendspin", track)
    tell(service, "spotify", "Elsewhere", playing=True)
    await asyncio.sleep(0.1)
    assert shown(service) == "On LedFx"


async def test_the_cover_of_a_paused_track_does_not_bring_it_back(
    service: NowPlayingService,
) -> None:
    tell(service, "sendspin", "On LedFx", playing=False)
    tell(service, "spotify", "Elsewhere", playing=True)
    await until(lambda: shown(service) == "Elsewhere")
    cover = service.prepare_artwork("sendspin", png_bytes(4, 4), "image/png")
    assert cover is not None
    assert not service.publish_artwork(cover, activate=True)
    assert shown(service) == "Elsewhere"


async def test_a_long_pause_does_not_start_to_count_again(
    service: NowPlayingService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Somebody closes one player and opens another."""
    monkeypatch.setattr(PAUSE_COUNTS_AFTER_S, 0.2)
    tell(service, "spotify", "Paused", playing=False)
    tell(service, "mpris", "A video", playing=True)
    await until(lambda: shown(service) == "A video")
    service.clear("mpris")
    assert shown(service) == "Paused"
    await asyncio.sleep(0)

    monkeypatch.setattr(PAUSE_COUNTS_AFTER_S, 3600)
    await asyncio.sleep(0.02)
    tell(service, "mpris", "The next video", playing=True)
    assert shown(service) == "The next video"


async def test_when_one_ends_the_next_is_one_that_plays(
    service: NowPlayingService,
) -> None:
    tell(service, "sendspin", "Ends", playing=True)
    tell(service, "spotify", "Paused", playing=False)
    tell(service, "mpris", "A video", playing=True)
    service.clear("sendspin")
    assert shown(service) == "A video"
    service.clear("mpris")
    assert shown(service) == "Paused"


async def test_a_paused_one_does_not_make_room_for_another(
    service: NowPlayingService,
) -> None:
    tell(service, "sendspin", "On LedFx", playing=False)
    tell(service, "spotify", "Also paused", playing=False)
    await asyncio.sleep(0.1)
    assert shown(service) == "On LedFx"
