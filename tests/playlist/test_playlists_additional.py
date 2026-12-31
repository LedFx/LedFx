import asyncio
import json
import logging
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from aiohttp import web

from ledfx.api.playlists import PlaylistsEndpoint
from ledfx.events import (
    Event,
    PlaylistPausedEvent,
    PlaylistResumedEvent,
    PlaylistStoppedEvent,
)
from ledfx.playlists import PlaylistManager
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.logged import logged


class DummyCoreWithEvents:
    def __init__(self, tmpdir):
        self.config_dir = tmpdir
        fake = fake_ledfx({"playlists": {}, "scenes": {}})
        self.config = fake.config
        self.config_store = fake.config_store
        self.virtuals = fake.virtuals
        self.scenes = type(
            "S",
            (),
            {
                "activated": [],
                "activate": lambda self, s: self.activated.append(s),
                "log_name": lambda self, scene_id: scene_id,
            },
        )()
        # simple event collector
        self.events = type(
            "E",
            (),
            {"fired": [], "fire_event": lambda self, e: self.fired.append(e)},
        )()


@pytest.mark.asyncio
async def test_events_include_timing_fields(tmp_path):
    core = DummyCoreWithEvents(str(tmp_path))
    manager = PlaylistManager(core)

    playlist = {
        "name": "Evt1",
        "items": [{"scene_id": "s1", "duration_ms": 700}],
    }
    created = await manager.create_or_replace(playlist)
    playlist_id = created["id"]
    await manager.start(playlist_id)
    await asyncio.sleep(0.05)

    # ensure we recorded events and that at least one has effective_duration_ms
    fired = list(core.events.fired)
    assert len(fired) > 0
    assert any(hasattr(ev, "effective_duration_ms") for ev in fired)
    # pause should produce a paused event with remaining_ms
    await manager.pause()
    await asyncio.sleep(0.01)
    assert any(hasattr(ev, "remaining_ms") for ev in core.events.fired)
    await manager.stop()


@pytest.mark.asyncio
async def test_an_event_that_fails_is_logged_and_the_playlist_goes_on(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    core = DummyCoreWithEvents(str(tmp_path))
    manager = PlaylistManager(core)
    created = await manager.create_or_replace(
        {"name": "Loud", "items": [{"scene_id": "s1", "duration_ms": 10000}]}
    )
    core.events = MagicMock(fire_event=MagicMock(side_effect=RuntimeError("broken")))

    assert await manager.start(created["id"])
    await asyncio.sleep(0)
    assert await manager.pause()
    assert await manager.resume()
    await manager.stop()

    failures = logged(caplog, "ledfx.playlists", logging.ERROR)
    not_sent = {failure.args for failure in failures}
    for event_type in ("started", "advanced", "paused", "resumed", "stopped"):
        assert (f"playlist_{event_type}",) in not_sent


@pytest.mark.asyncio
async def test_recovery_checkpoint_preserves_playlist_position_and_order(
    tmp_path: Path,
):
    core = DummyCoreWithEvents(str(tmp_path))
    manager = PlaylistManager(core)
    created = await manager.create_or_replace(
        {
            "name": "Recovery",
            "items": [
                {"scene_id": f"scene-{index}", "duration_ms": 10000}
                for index in range(4)
            ],
            "mode": "shuffle",
        }
    )
    playlist_id = created["id"]
    await manager.start(playlist_id)
    await asyncio.sleep(0.02)
    checkpoint = manager.recovery_checkpoint()
    await manager.pause()

    assert checkpoint["active"] is True
    assert checkpoint["playlist_id"] == playlist_id
    assert len(checkpoint["order"]) == 4
    assert checkpoint["remaining_ms"] is not None
    assert await manager.restore_checkpoint(checkpoint)
    state = await manager.get_state()
    assert state["active_playlist"] == playlist_id
    assert state["index"] == checkpoint["index"]
    assert state["order"] == checkpoint["order"]
    await manager.stop()


@pytest.mark.asyncio
async def test_delete_emits_stopped_event(tmp_path):
    core = DummyCoreWithEvents(str(tmp_path))
    manager = PlaylistManager(core)

    playlist = {
        "name": "Del1",
        "items": [{"scene_id": "x", "duration_ms": 1000}],
    }
    created = await manager.create_or_replace(playlist)
    playlist_id = created["id"]
    await manager.start(playlist_id)
    await asyncio.sleep(0.01)

    # delete should stop and fire a stopped event
    await manager.delete(playlist_id)
    await asyncio.sleep(0.01)
    fired_types = [getattr(e, "event_type", None) for e in core.events.fired]
    assert "playlist_stopped" in fired_types


def make_minimal_ledfx_for_endpoint(tmp_path):
    # minimal object with config used by PlaylistManager
    ledfx = type("L", (), {})()
    fake = fake_ledfx({"playlists": {}})
    ledfx.config = fake.config
    ledfx.config_store = fake.config_store
    ledfx.config_dir = str(tmp_path)
    ledfx.playlists = PlaylistManager(ledfx)  # as LedFxCore does at startup
    return ledfx


@pytest.mark.asyncio
async def test_active_endpoint_returns_null_when_inactive(tmp_path):
    ledfx = make_minimal_ledfx_for_endpoint(tmp_path)
    endpoint = PlaylistsEndpoint(ledfx)

    class DummyRequest:
        def __init__(self, data):
            self._data = data

        async def json(self):
            return self._data

    req = DummyRequest({"action": "state"})
    resp: web.Response = await endpoint.put(req)
    body = json.loads(resp.text)
    # The action-based state returns an object; ensure active_playlist is None
    assert body.get("data").get("state").get("active_playlist") is None


@pytest.mark.asyncio
async def test_get_playlists_endpoint_returns_empty_when_no_playlists(
    tmp_path,
):
    """Ensure the collection GET endpoint returns an empty mapping when none exist."""
    ledfx = make_minimal_ledfx_for_endpoint(tmp_path)
    endpoint = PlaylistsEndpoint(ledfx)
    resp: web.Response = await endpoint.get()
    body = json.loads(resp.text)
    # PlaylistsEndpoint.bare_request_success returns the payload directly
    assert body == {"playlists": {}}


@pytest.mark.asyncio
async def test_empty_playlist_resolves_to_all_scenes(tmp_path):
    """Empty items list should resolve to all available scenes at start time."""
    core = DummyCoreWithEvents(str(tmp_path))
    # Add some scenes to the config (matches real LedFx structure)
    core.config.scenes = {
        "scene1": {"name": "scene1"},
        "scene2": {"name": "scene2"},
        "scene3": {"name": "scene3"},
    }
    manager = PlaylistManager(core)

    created = await manager.create_or_replace({"name": "Empty", "items": []})
    playlist_id = created["id"]
    ok = await manager.start(playlist_id)
    # Should succeed because empty list resolves to all scenes
    assert ok is True

    # Verify runtime items were populated with all scene IDs
    state = await manager.get_state()
    assert state.get("active_playlist") == playlist_id

    await manager.stop()


@pytest.mark.asyncio
async def test_empty_playlist_fails_when_no_scenes(tmp_path):
    """Empty items list should fail if there are no scenes available."""
    core = DummyCoreWithEvents(str(tmp_path))
    # No scenes available
    core.config.scenes.clear()
    manager = PlaylistManager(core)

    created = await manager.create_or_replace({"name": "Empty", "items": []})
    playlist_id = created["id"]
    ok = await manager.start(playlist_id)
    # Should fail because no scenes to resolve to
    assert ok is False


@pytest.mark.asyncio
async def test_jitter_bounds(tmp_path):
    core = DummyCoreWithEvents(str(tmp_path))
    manager = PlaylistManager(core)

    playlist = {
        "name": "J1",
        "items": [{"scene_id": "s", "duration_ms": 1000}],
        "timing": {"jitter": {"enabled": True, "factor_min": 0.5, "factor_max": 2.0}},
    }
    created = await manager.create_or_replace(playlist)
    playlist_id = created["id"]
    await manager.start(playlist_id)
    await asyncio.sleep(0.05)
    state = await manager.get_state()
    eff = state.get("effective_duration_ms")
    assert eff is not None
    # should be between 500 (clamp) and 2000 (1k * 2.0)
    assert 500 <= eff <= 2000
    await manager.stop()


@pytest.mark.asyncio
async def test_empty_playlist_get_state_returns_scenes(tmp_path):
    """get_state should return the resolved scenes list for empty playlists."""
    core = DummyCoreWithEvents(str(tmp_path))
    # Add scenes in a specific order
    core.config.scenes = {
        "scene-alpha": {"name": "scene-alpha"},
        "scene-beta": {"name": "scene-beta"},
        "scene-gamma": {"name": "scene-gamma"},
    }
    manager = PlaylistManager(core)

    # Create empty playlist in sequence mode
    created = await manager.create_or_replace(
        {
            "name": "Empty Sequence",
            "items": [],
            "mode": "sequence",
        }
    )
    playlist_id = created["id"]
    ok = await manager.start(playlist_id)
    assert ok is True

    # Get state and verify scenes are included
    state = await manager.get_state()
    assert state.get("active_playlist") == playlist_id
    assert state.get("mode") == "sequence"

    # Should have scenes list with all scene IDs
    scenes = state.get("scenes")
    assert scenes is not None
    assert len(scenes) == 3
    # In sequence mode, should match the order from config
    assert set(scenes) == {"scene-alpha", "scene-beta", "scene-gamma"}

    # Should have order matching scenes
    order = state.get("order")
    assert order is not None
    assert len(order) == 3

    # Verify scene_id is set to current item
    scene_id = state.get("scene_id")
    assert scene_id in {"scene-alpha", "scene-beta", "scene-gamma"}

    await manager.stop()


@pytest.mark.asyncio
async def test_events_name_the_scene_that_is_up_in_a_shuffled_playlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "ledfx.playlists.random.sample", MagicMock(return_value=[2, 0, 1])
    )
    core = DummyCoreWithEvents(str(tmp_path))
    scenes = MagicMock()
    core.scenes = scenes
    manager = PlaylistManager(core)
    created = await manager.create_or_replace(
        {
            "name": "Shuffled",
            "mode": "shuffle",
            "items": [
                {"scene_id": scene_id, "duration_ms": 10000}
                for scene_id in ("first", "second", "third")
            ],
        }
    )

    await manager.start(created["id"])
    await asyncio.sleep(0.05)
    await manager.pause()
    await manager.resume()
    await manager.stop()

    assert [call.args[0] for call in scenes.activate.call_args_list] == ["third"]
    named = {
        event.event_type: event.scene_id
        for event in core.events.fired
        if isinstance(
            event, PlaylistPausedEvent | PlaylistResumedEvent | PlaylistStoppedEvent
        )
    }
    assert named == {
        Event.PLAYLIST_PAUSED: "third",
        Event.PLAYLIST_RESUMED: "third",
        Event.PLAYLIST_STOPPED: "third",
    }
