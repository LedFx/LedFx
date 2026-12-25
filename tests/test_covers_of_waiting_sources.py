"""Each source's cover waits with its track while another source shows."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.assets import StagedAsset
from ledfx.events import Event as LedFxEvent
from ledfx.events import NowPlayingArtworkChangedEvent
from ledfx.nowplaying import service as service_module
from ledfx.nowplaying.models import TrackMetadata
from ledfx.nowplaying.service import NowPlayingService
from tests.test_utilities.covers import show_cover
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_web import png_bytes

# The width of each source's cover.
WIDTHS = {
    "sendspin": 11,
    "spotify": 5,
    "mpris": 3,
    "smtc": 2,
    "mpris:app": 7,
    "mpris:video": 13,
}


@pytest.fixture
async def service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[NowPlayingService]:
    core: MagicMock = fake_ledfx({"now_playing_enabled": True})
    core.loop = asyncio.get_running_loop()
    core.config_dir = str(tmp_path)
    service = NowPlayingService(core)
    monkeypatch.setattr(service._art_resolver, "on_track_changed", MagicMock())
    yield service
    service.cancel_album_art_lookup()


@pytest.fixture
def look_up(service: NowPlayingService) -> MagicMock:
    look_up = service._art_resolver.on_track_changed
    assert isinstance(look_up, MagicMock)
    return look_up


def play(service: NowPlayingService, source: str, title: str = "Song") -> None:
    track = TrackMetadata(source, title=f"{title} of {source}", artist="Artist")
    service.set_metadata(source, track)


def bring_cover(service: NowPlayingService, source: str) -> None:
    cover = service.prepare_artwork(
        source, png_bytes(WIDTHS[source], 4), "image/png", None
    )
    assert cover is not None
    service.publish_artwork(cover)


def width_shown(service: NowPlayingService) -> int | None:
    artwork = service.get_current().artwork
    return None if artwork is None else artwork.width


def paths(tmp_path: Path) -> list[Path]:
    """The cover on show first, then those that wait."""
    covers = [path for path in tmp_path.rglob("*") if path.is_file()]
    return sorted(covers, key=lambda path: path.name.startswith("."))


def files(service: NowPlayingService, tmp_path: Path) -> list[bytes]:
    """What is on the disk, in the order of paths()."""
    return [path.read_bytes() for path in paths(tmp_path)]


@pytest.mark.parametrize("source", ["spotify", "mpris", "smtc"])
async def test_a_song_shows_again_with_its_cover_at_once(
    service: NowPlayingService, look_up: MagicMock, tmp_path: Path, source: str
) -> None:
    play(service, source)
    bring_cover(service, source)
    own, other = png_bytes(WIDTHS[source], 4), png_bytes(WIDTHS["sendspin"], 4)
    play(service, "sendspin")
    assert width_shown(service) is None
    bring_cover(service, "sendspin")
    assert files(service, tmp_path) == [other, own]

    look_up.reset_mock()
    service.clear("sendspin")
    assert width_shown(service) == WIDTHS[source]
    assert files(service, tmp_path) == [own]
    look_up.assert_not_called()  # it has the cover


async def test_the_same_song_from_another_source_has_that_ones_cover(
    service: NowPlayingService,
) -> None:
    for source in ("smtc", "sendspin"):
        service.set_metadata(source, TrackMetadata(source, title="Song"))
        bring_cover(service, source)
    assert width_shown(service) == WIDTHS["sendspin"]
    service.clear("sendspin")
    assert width_shown(service) == WIDTHS["smtc"]


async def test_a_cover_that_comes_while_its_source_waits_shows_with_its_song(
    service: NowPlayingService, tmp_path: Path
) -> None:
    play(service, "sendspin")
    bring_cover(service, "sendspin")
    play(service, "smtc")
    bring_cover(service, "smtc")
    bring_cover(service, "smtc")  # in place of the first one
    assert width_shown(service) == WIDTHS["sendspin"]
    assert len(files(service, tmp_path)) == 2
    service.clear("sendspin")
    assert width_shown(service) == WIDTHS["smtc"]


async def test_the_next_song_of_a_waiting_player_does_not_get_the_last_ones_cover(
    service: NowPlayingService, look_up: MagicMock, tmp_path: Path
) -> None:
    play(service, "smtc")
    bring_cover(service, "smtc")
    play(service, "sendspin")
    play(service, "smtc", "Next song")
    service.request_album_art_lookup("smtc")  # the player has none for it
    look_up.assert_not_called()

    service.clear("sendspin")
    assert width_shown(service) is None
    assert files(service, tmp_path) == []
    look_up.assert_called_once()


async def test_a_cover_that_comes_late_needs_no_search(
    service: NowPlayingService, look_up: MagicMock
) -> None:
    play(service, "sendspin")
    play(service, "smtc")
    service.request_album_art_lookup("smtc")
    bring_cover(service, "smtc")
    service.clear("sendspin")
    assert width_shown(service) == WIDTHS["smtc"]
    look_up.assert_not_called()


def colors(service: NowPlayingService) -> str | None:
    return service.get_current().current_gradient


async def test_the_colors_stay_until_the_other_source_has_its_cover(
    service: NowPlayingService,
) -> None:
    """Effects would show their own gradient for a moment."""
    play(service, "mpris")
    bring_cover(service, "mpris")
    last = colors(service)
    assert last is not None
    play(service, "spotify")
    assert (width_shown(service), colors(service)) == (None, last)

    service.drop_the_last_tracks_cover()  # none was found
    assert colors(service) is None


async def test_the_colors_do_not_wait_forever_for_a_cover(
    service: NowPlayingService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Sendspin server doesn't say that a song has none."""
    monkeypatch.setattr(service_module, "ARTWORK_DOWNLOAD_SECONDS", 0.02)
    play(service, "mpris")
    bring_cover(service, "mpris")
    play(service, "sendspin")
    assert colors(service) is not None
    await asyncio.sleep(0.1)
    assert colors(service) is None


async def test_pages_and_lights_hear_of_a_cover_that_is_back(
    service: NowPlayingService, monkeypatch: pytest.MonkeyPatch
) -> None:
    play(service, "smtc")
    bring_cover(service, "smtc")
    own, own_colors = service.get_current().artwork, colors(service)
    assert own is not None
    play(service, "sendspin")
    service.clear_artwork("sendspin")
    assert colors(service) is None

    told: list[LedFxEvent] = []
    monkeypatch.setattr(service._ledfx.events, "fire_event", told.append)
    to_the_lights = MagicMock()
    monkeypatch.setattr(service, "_apply_album_art_to_virtuals", to_the_lights)
    service.clear("sendspin")
    covers = [each for each in told if isinstance(each, NowPlayingArtworkChangedEvent)]
    assert [(each.source_id, each.artwork) for each in covers] == [
        ("smtc", own.to_dict())
    ]
    to_the_lights.assert_called_once()
    assert colors(service) == own_colors


async def test_a_waiting_source_takes_its_cover_off(
    service: NowPlayingService, tmp_path: Path
) -> None:
    for source in ("smtc", "spotify", "sendspin"):
        play(service, source)
        bring_cover(service, source)
    assert len(files(service, tmp_path)) == 3
    service.clear_artwork("spotify")
    service.clear("smtc")
    assert files(service, tmp_path) == [png_bytes(WIDTHS["sendspin"], 4)]
    service.clear("sendspin")
    assert width_shown(service) is None


async def test_the_switch_deletes_the_covers_that_it_rules(
    service: NowPlayingService, tmp_path: Path
) -> None:
    play(service, "sendspin")
    bring_cover(service, "sendspin")
    for source in ("mpris", "spotify", "smtc"):
        play(service, source)
        bring_cover(service, source)
    service.purge()
    assert width_shown(service) == WIDTHS["sendspin"]
    assert files(service, tmp_path) == [png_bytes(WIDTHS["sendspin"], 4)]
    service.clear("sendspin")
    current = service.get_current()
    assert (current.active_source_id, current.artwork) == ("spotify", None)


async def test_each_player_on_this_computer_has_its_own_cover(
    service: NowPlayingService, look_up: MagicMock, tmp_path: Path
) -> None:
    app, video = "mpris:app", "mpris:video"
    for source, other in ((app, video), (video, app)):
        play(service, source)
        bring_cover(service, source)
        song = f"Song of {source}"
        paused = TrackMetadata(source, title=song, artist="Artist", playing=False)
        service.set_metadata(source, paused)
        service._make_room()
        look_up.reset_mock()
        play(service, other)
    assert width_shown(service) == WIDTHS[app]
    assert len(files(service, tmp_path)) == 2
    look_up.assert_not_called()

    service.purge()
    assert service.get_current().active_source_id is None
    async with asyncio.timeout(5):
        # A thread deletes them. Windows wouldn't let it while the test reads one.
        while paths(tmp_path):
            await asyncio.sleep(0.005)


async def test_a_cover_that_comes_after_the_switch_leaves_no_file(
    service: NowPlayingService, tmp_path: Path
) -> None:
    play(service, "smtc")
    late = service.prepare_artwork("smtc", png_bytes(4, 4), "image/png", None)
    assert late is not None and len(paths(tmp_path)) == 1
    service.purge()
    assert not service.publish_artwork(late)
    assert paths(tmp_path) == []


async def test_a_servers_cover_that_waits_survives_the_switch(
    service: NowPlayingService,
) -> None:
    track = TrackMetadata("sendspin", title="Song", playing=False)
    service.set_metadata("sendspin", track)
    bring_cover(service, "sendspin")
    service._make_room()
    play(service, "mpris")
    service.purge()
    service._make_room()
    assert service.get_current().active_source_id == "sendspin"
    assert width_shown(service) == WIDTHS["sendspin"]


async def test_a_cover_whose_file_can_not_be_moved_is_left_out(
    service: NowPlayingService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows refuses it while another program has the file open."""
    play(service, "smtc")
    bring_cover(service, "smtc")
    refused = MagicMock(side_effect=PermissionError)
    monkeypatch.setattr(service_module, "withdraw_asset", refused)
    play(service, "sendspin")
    assert show_cover(service, "sendspin", png_bytes(8, 8), "image/png")
    service.clear("sendspin")
    current = service.get_current()
    assert (current.active_source_id, current.artwork) == ("smtc", None)


@pytest.mark.parametrize("title", ["Song", "Next song"])
async def test_a_cover_that_can_not_take_over_leaves_the_one_on_show(
    service: NowPlayingService, monkeypatch: pytest.MonkeyPatch, title: str
) -> None:
    """The last song's cover stays until the next one has its own."""
    play(service, "smtc")
    bring_cover(service, "smtc")
    play(service, "smtc", title)
    early = service.prepare_artwork("sendspin", png_bytes(8, 8), "image/png", None)
    assert early is not None
    refused = MagicMock(side_effect=PermissionError)
    monkeypatch.setattr(service_module, "withdraw_asset", refused)
    monkeypatch.setattr(StagedAsset, "publish", refused)
    assert not service.publish_artwork(early, activate=True)
    assert service.get_current().active_source_id == "smtc"
    assert width_shown(service) == WIDTHS["smtc"]
