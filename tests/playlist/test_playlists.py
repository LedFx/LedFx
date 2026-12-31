import asyncio
from pathlib import Path

import pytest
from pydantic import ValidationError

from ledfx.errors import NotFound
from ledfx.ids import IdKind, is_id
from ledfx.playlists import PlaylistManager
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.sentences import refused_with


class DummyCore:
    def __init__(self, tmpdir):
        self.config_dir = tmpdir
        fake = fake_ledfx({"playlists": {}, "scenes": {}})
        self.config = fake.config
        self.config_store = fake.config_store
        self.virtuals = fake.virtuals
        self.events = fake.events
        self.scenes = type(
            "S",
            (),
            {
                "scenes": {},
                "activated": [],
                "activate": lambda self, s: self.activated.append(s),
                "log_name": lambda self, scene_id: scene_id,
            },
        )()


@pytest.mark.asyncio
async def test_create_and_list_playlists(tmp_path):
    core = DummyCore(str(tmp_path))
    manager = PlaylistManager(core)

    playlist = {
        "name": "Evening",
        "items": [{"scene_id": "s1", "duration_ms": 500}, {"scene_id": "s2"}],
    }

    p = await manager.create_or_replace(playlist)
    playlist_id = p["id"]
    assert is_id(IdKind.PLAYLIST, playlist_id)
    assert playlist_id in manager.list_playlists()

    # ensure persisted in core.config
    assert core.config.playlists[playlist_id].name == "Evening"


@pytest.mark.asyncio
async def test_a_client_chooses_no_id(tmp_path: Path) -> None:
    core = DummyCore(str(tmp_path))
    manager = PlaylistManager(core)
    with refused_with(NotFound, "playlist_not_found"):
        await manager.create_or_replace({"id": "evening", "name": "Evening"})
    assert core.config.playlists == {}


@pytest.mark.asyncio
async def test_validation_rejects_short_duration(tmp_path):
    core = DummyCore(str(tmp_path))
    manager = PlaylistManager(core)

    bad = {
        "name": "Bad",
        "items": [{"scene_id": "s1", "duration_ms": 100}],
    }
    with pytest.raises(ValidationError):
        # create_or_replace is async, await it properly
        await manager.create_or_replace(bad)


@pytest.mark.asyncio
async def test_delete_stops_active_playlist(tmp_path):
    core = DummyCore(str(tmp_path))
    manager = PlaylistManager(core)

    playlist = {
        "name": "To Delete",
        "items": [
            {"scene_id": "s1", "duration_ms": 500},
            {"scene_id": "s2", "duration_ms": 500},
        ],
    }

    created = await manager.create_or_replace(playlist)
    playlist_id = created["id"]

    ok = await manager.start(playlist_id)
    assert ok is True
    # give the runner a moment to start
    await asyncio.sleep(0.01)

    # delete should stop the playlist and return True
    deleted = await manager.delete(playlist_id)
    assert deleted is True

    # active playlist should be cleared and task should be None
    assert manager._active_playlist_id is None
    assert manager._task is None
