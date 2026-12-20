"""Deleting an item takes every stored reference to it along, in one save
(finding 10 of the ids plan: deletes left references to nothing)."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.store import ConfigStore
from ledfx.effects import EffectRegistry
from ledfx.nowplaying.service import NowPlayingService
from ledfx.playlists import PlaylistManager
from ledfx.preset_manager import PresetManager
from tests.test_utilities.fake_ledfx import fake_ledfx

CONFIG: dict[str, object] = {
    "startup_playlist_id": "evening",
    "playlists": {
        "evening": {
            "id": "evening",
            "name": "Evening",
            "items": [{"scene_id": "chill"}],
        },
        "morning": {
            "id": "morning",
            "name": "Morning",
            "items": [{"scene_id": "chill"}, {"scene_id": "party"}],
        },
    },
    "user_presets": {
        "texter2d": {
            "big-text": {"name": "Big text", "config": {}},
            "reset": {"name": "Reset", "config": {}},
        },
        "rainbow": {"big-text": {"name": "Big text", "config": {}}},
    },
    "now_playing": {"track_text": {"preset": "big-text", "virtual_ids": ["matrix"]}},
}


@pytest.fixture
def core(tmp_path: Path) -> MagicMock:
    """A core over CONFIG with the real managers and a real ConfigStore, so
    a transaction holds back the saves asked for inside it."""
    core = fake_ledfx(CONFIG)
    core.config_store = ConfigStore(str(tmp_path), core.config)
    core.effects = EffectRegistry(core)
    core.playlists = PlaylistManager(core)
    core.presets = PresetManager(core)
    core.now_playing = NowPlayingService(core)
    return core


@pytest.fixture
def saves(core: MagicMock, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Called once for each write of config.json: with no loop running, the
    store writes as soon as a save is asked for."""
    save_now = MagicMock()
    monkeypatch.setattr(core.config_store, "save_now", save_now)
    return save_now


async def test_the_startup_playlist_is_forgotten_with_its_playlist(
    core: MagicMock, saves: MagicMock
) -> None:
    assert await core.playlists.delete("evening")
    assert core.config.startup_playlist_id == ""
    assert list(core.config.playlists) == ["morning"]
    saves.assert_called_once_with()


async def test_deleting_another_playlist_keeps_the_startup_one(
    core: MagicMock, saves: MagicMock
) -> None:
    assert await core.playlists.delete("morning")
    assert core.config.startup_playlist_id == "evening"
    saves.assert_called_once_with()


def test_track_text_forgets_a_deleted_preset(core: MagicMock, saves: MagicMock) -> None:
    core.presets.delete("texter2d", "big-text")
    assert core.config.now_playing.track_text.preset == ""
    assert core.now_playing.config["track_text"]["preset"] == ""
    # The rest of the track text settings stay.
    assert core.config.now_playing.track_text.virtual_ids == ["matrix"]
    saves.assert_called_once_with()


def test_track_text_keeps_its_preset_when_another_effects_goes(
    core: MagicMock, saves: MagicMock
) -> None:
    """Presets of two effects may share an id: track text uses texter2d's."""
    core.presets.delete("rainbow", "big-text")
    assert core.config.now_playing.track_text.preset == "big-text"
    saves.assert_called_once_with()


def test_track_text_keeps_a_built_in_preset_of_the_same_id(
    core: MagicMock, saves: MagicMock
) -> None:
    """The "reset" preset is built in, and found before the user's preset of that id."""
    core.now_playing.update_config({"track_text": {"preset": "reset"}})
    saves.reset_mock()
    core.presets.delete("texter2d", "reset")
    assert core.config.now_playing.track_text.preset == "reset"
    saves.assert_called_once_with()
