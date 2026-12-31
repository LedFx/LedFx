"""Deleting an item takes every stored reference to it along, in one save
(finding 10 of the ids plan: deletes left references to nothing)."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.store import ConfigStore
from ledfx.effects import EffectRegistry
from ledfx.events import BaseConfigUpdateEvent, PlaylistStoppedEvent
from ledfx.integrations import IntegrationManager
from ledfx.nowplaying.service import NowPlayingService
from ledfx.playlists import PlaylistManager
from ledfx.preset_manager import PresetManager
from ledfx.scenes import SceneManager
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.logged import logged
from tests.test_utilities.resource_changes import resource_changes
from tests.test_utilities.song_moments import stored_triggers, with_song_moments
from tests.test_utilities.stored_listeners import without_ids

CONFIG: dict[str, object] = {
    "scenes": {
        "chill": {"name": "Chill"},
        "party": {"name": "Party"},
        "spare": {"name": "Spare"},
    },
    "startup_scene_id": "chill",
    "silence_scene": {"enabled": True, "scene_id": "chill", "timeout_seconds": 7},
    "integrations": [
        {
            "id": "spotify",
            "type": "spotify",
            "config": {"name": "Spotify"},
            "data": {
                "chill": {"song1-0": ["song1", "Song One", 0]},
                "party": {"song2-0": ["song2", "Song Two", 0]},
            },
        },
        {
            "id": "qlc",
            "type": "qlc",
            "config": {"name": "QLC+"},
            "data": [
                ["scene_activated", {"scene_id": "chill"}, True, {"1": 255}],
                ["scene_activated", {"scene_id": "party"}, True, {"2": 255}],
                ["effect_set", {"effect_name": "Rainbow"}, True, {"3": 255}],
                # No filter: it is sent for every scene.
                ["scene_activated", None, True, {"4": 255}],
            ],
        },
    ],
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
        # No items: it plays every scene.
        "everything": {"id": "everything", "name": "Everything", "items": []},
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
    core = fake_ledfx(with_song_moments(CONFIG))
    core.config_store = ConfigStore(str(tmp_path), core.config)
    core.effects = EffectRegistry(core)
    core.scenes = SceneManager(core)
    core.playlists = PlaylistManager(core)
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)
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
    assert list(core.config.playlists) == ["morning", "everything"]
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


def playlist_scenes(core: MagicMock) -> dict[str, list[str]]:
    """The scenes of each playlist, as stored; the manager's own copy holds
    the same."""
    stored = {
        playlist_id: [item.scene_id for item in playlist.items]
        for playlist_id, playlist in core.config.playlists.items()
    }
    held = {
        playlist_id: [item["scene_id"] for item in playlist["items"]]
        for playlist_id, playlist in core.playlists.list_playlists().items()
    }
    assert held == stored
    return stored


def stored_data(core: MagicMock, integration_id: str) -> object:
    """What an integration keeps, as stored and as it holds it."""
    stored = next(
        entry.data for entry in core.config.integrations if entry.id == integration_id
    )
    assert core.integrations.get(integration_id).stored_data == stored
    return stored


async def test_a_deleted_scene_leaves_the_playlists(
    core: MagicMock, saves: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    """A playlist left with no items is deleted, as no items means every
    scene, and the log says so; one that had none is kept."""
    with caplog.at_level(logging.INFO, logger="ledfx.playlists"):
        await core.scenes.destroy("chill")
    [deleted] = logged(caplog, "ledfx.playlists", logging.INFO)
    assert deleted.args == ("Evening (evening)", "Chill (chill)")
    assert playlist_scenes(core) == {"morning": ["party"], "everything": []}
    assert core.config.startup_playlist_id == ""
    saves.assert_called_once_with()


async def test_a_deleted_scene_leaves_the_startup_and_silence_settings(
    core: MagicMock, saves: MagicMock
) -> None:
    """The silence scene is switched off too: enabled with no scene, it
    would clear every virtual on silence."""
    await core.scenes.destroy("chill")
    assert core.config.startup_scene_id == ""
    silence_scene = core.config.silence_scene
    assert (silence_scene.scene_id, silence_scene.enabled) == (None, False)
    assert silence_scene.timeout_seconds == 7
    fired = [call.args[0] for call in core.events.fire_event.call_args_list]
    [update] = [event for event in fired if isinstance(event, BaseConfigUpdateEvent)]
    assert update.config == {"silence_scene": {"scene_id": None, "enabled": False}}
    saves.assert_called_once_with()


async def test_only_a_deleted_startup_scene_changes_the_settings(
    core: MagicMock,
) -> None:
    core.config.startup_scene_id = "spare"
    await core.scenes.destroy("party")
    assert ("config", None, "changed") not in resource_changes(core)
    await core.scenes.destroy("spare")
    assert ("config", None, "changed") in resource_changes(core)


async def test_a_deleted_scene_leaves_the_integrations(
    core: MagicMock, saves: MagicMock
) -> None:
    await core.scenes.destroy("chill")
    assert stored_triggers(core) == {"party": {"song2-0": ["song2", "Song Two", 0]}}
    assert without_ids(stored_data(core, "qlc")) == [
        ["scene_activated", {"scene_id": "party"}, True, {"2": 255}],
        ["effect_set", {"effect_name": "Rainbow"}, True, {"3": 255}],
        ["scene_activated", None, True, {"4": 255}],
    ]
    # The one listener of the deleted QLC+ event stopped listening.
    core.events.add_listener.return_value.assert_called_once_with()
    saves.assert_called_once_with()


async def test_a_scene_delete_that_failed_can_be_tried_again(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as failing:
        failing.setattr(
            core.integrations, "forget_scene", MagicMock(side_effect=RuntimeError)
        )
        with pytest.raises(RuntimeError):
            await core.scenes.destroy("chill")
    assert "chill" in core.config.scenes

    await core.scenes.destroy("chill")

    assert "chill" not in core.config.scenes
    assert playlist_scenes(core) == {"morning": ["party"], "everything": []}
    assert stored_triggers(core) == {"party": {"song2-0": ["song2", "Song Two", 0]}}


async def test_deleting_a_scene_nothing_names_changes_nothing_else(
    core: MagicMock, saves: MagicMock
) -> None:
    before = core.config.model_dump()
    del before["scenes"]["spare"]
    await core.scenes.destroy("spare")
    assert core.config.model_dump() == before
    saves.assert_called_once_with()


async def test_a_running_playlist_left_with_no_items_stops(core: MagicMock) -> None:
    core.loop = asyncio.get_running_loop()
    assert await core.playlists.start("evening")
    await core.scenes.destroy("chill")
    assert (await core.playlists.get_state())["active_playlist"] is None
    fired = [call.args[0] for call in core.events.fire_event.call_args_list]
    stopped = [event for event in fired if isinstance(event, PlaylistStoppedEvent)]
    assert [event.playlist_id for event in stopped] == ["evening"]


async def delete_playlist_evening(core: MagicMock) -> None:
    await core.playlists.delete("evening")


async def delete_its_only_scene(core: MagicMock) -> None:
    await core.scenes.destroy("chill")


@pytest.mark.parametrize(
    ("delete", "started"),
    [
        # A playlist's delete takes its turn after the start, and stops it.
        (delete_playlist_evening, True),
        # A scene's delete drops the playlist at once, before it starts.
        (delete_its_only_scene, False),
    ],
)
async def test_a_playlist_deleted_while_it_waits_to_start_does_not_play(
    core: MagicMock, delete: Callable[[MagicMock], Awaitable[None]], started: bool
) -> None:
    core.loop = asyncio.get_running_loop()
    assert await core.playlists.start("morning")
    await asyncio.sleep(0)  # it plays
    starting = asyncio.create_task(core.playlists.start("evening"))
    await asyncio.sleep(0)  # "evening" waits for "morning" to stop

    await delete(core)

    assert await starting == started
    assert (await core.playlists.get_state())["active_playlist"] is None


async def test_a_running_playlist_with_scenes_left_plays_on(core: MagicMock) -> None:
    """The deleted scene leaves the run too, and the next one is up."""
    core.loop = asyncio.get_running_loop()
    assert await core.playlists.start("morning", mode="sequence")
    await core.scenes.destroy("chill")
    state = await core.playlists.get_state()
    assert (state["active_playlist"], state["scenes"]) == (
        "morning",
        ["party"],
    )
    assert await core.playlists.next()
    assert (await core.playlists.get_state())["scene_id"] == "party"
    assert await core.playlists.start("morning")
    assert (await core.playlists.get_state())["scenes"] == ["party"]
    await core.playlists.stop()
