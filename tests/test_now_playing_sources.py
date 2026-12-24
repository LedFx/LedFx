"""A source of what plays says for itself what LedFx has to know of it: a new one needs
no change in the service or in the core."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

import ledfx.core
import ledfx.nowplaying.service
from ledfx.nowplaying import sources
from ledfx.nowplaying.models import TrackMetadata
from ledfx.nowplaying.service import NowPlayingService
from ledfx.nowplaying.sources import Source, add_source
from tests.test_utilities.fake_ledfx import fake_ledfx


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> NowPlayingService:
    monkeypatch.setattr(sources, "_known", dict(sources._known))
    core: MagicMock = fake_ledfx()
    core.config_dir = str(tmp_path)
    return NowPlayingService(core)


def play(service: NowPlayingService, source_id: str) -> None:
    service.set_metadata(source_id, TrackMetadata(source_id=source_id, title="Song"))


def test_its_rank_decides_whether_it_takes_over(service: NowPlayingService) -> None:
    add_source(Source("radio", rank=3, brings_covers=True))
    play(service, "mpris")
    play(service, "radio")
    assert service.get_current().active_source_id == "radio"
    play(service, "spotify")
    assert service.get_current().active_source_id == "spotify"


@pytest.mark.parametrize("is_switched", [False, True])
def test_the_switch_for_the_players_here_ends_only_one_of_them(
    service: NowPlayingService, is_switched: bool
) -> None:
    add_source(Source("radio", rank=3, brings_covers=True, is_switched=is_switched))
    play(service, "radio")
    service.purge()
    assert service.get_current().active_source_id == (None if is_switched else "radio")


@pytest.mark.parametrize("enabled", [False, True])
def test_its_songs_are_looked_up_only_when_people_allow_it(
    service: NowPlayingService, monkeypatch: pytest.MonkeyPatch, enabled: bool
) -> None:
    """The search for a cover tells MusicBrainz what plays."""
    add_source(Source("radio", rank=3))
    service._ledfx.config.now_playing_enabled = enabled
    look_up = MagicMock()
    monkeypatch.setattr(service._art_resolver, "on_track_changed", look_up)
    metadata = TrackMetadata(source_id="radio", title="Song", artist="Artist")
    service.set_metadata("radio", metadata)
    assert look_up.called is enabled


def test_the_service_names_no_source() -> None:
    text = Path(ledfx.nowplaying.service.__file__).read_text(encoding="utf-8")
    assert sources._known.keys() == {
        "sendspin",
        "spotify",
        "music_assistant",
        "mpris",
        "smtc",
    }
    assert [name for name in sources._known if f'"{name}"' in text] == []


def test_the_core_names_no_player() -> None:
    text = Path(ledfx.core.__file__).read_text(encoding="utf-8").lower()
    assert [name for name in ("smtc", "mpris", "soloist") if name in text] == []
