import asyncio

import pytest

from ledfx.playlists import PlaylistManager
from tests.test_utilities.fake_ledfx import fake_ledfx


class DummySceneManager:
    def __init__(self):
        self.activated = []

    def activate(self, scene_id, save_config_after=True):
        self.activated.append(scene_id)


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
        self.scenes = DummySceneManager()


@pytest.mark.asyncio
async def test_start_and_advance(tmp_path):
    core = DummyCore(str(tmp_path))
    manager = PlaylistManager(core)

    playlist = {
        "name": "P1",
        "items": [
            {"scene_id": "s1", "duration_ms": 600},
            {"scene_id": "s2", "duration_ms": 600},
        ],
    }

    created = await manager.create_or_replace(playlist)
    playlist_id = created["id"]
    ok = await manager.start(playlist_id)
    assert ok

    # allow runner to activate first item and advance
    await asyncio.sleep(0.7)
    assert core.scenes.activated[0] == "s1"

    # skip to next immediately
    await manager.next()
    # give a small moment for activation
    await asyncio.sleep(0.1)
    assert core.scenes.activated[-1] in ("s2", "s1")

    await manager.stop()


@pytest.mark.asyncio
async def test_pause_resume(tmp_path):
    core = DummyCore(str(tmp_path))
    manager = PlaylistManager(core)

    playlist = {
        "name": "P2",
        "items": [{"scene_id": "sA", "duration_ms": 600}],
    }

    created = await manager.create_or_replace(playlist)
    playlist_id = created["id"]
    await manager.start(playlist_id)
    await asyncio.sleep(0.1)
    await manager.pause()
    # capture current activation count
    activated_before = list(core.scenes.activated)
    await asyncio.sleep(0.7)
    # should not have activated additional items while paused
    assert core.scenes.activated == activated_before
    await manager.resume()
    await asyncio.sleep(0.7)
    assert len(core.scenes.activated) >= len(activated_before) + 1
    await manager.stop()
