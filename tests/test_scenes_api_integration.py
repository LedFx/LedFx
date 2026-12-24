"""Integration tests for scenes API with action field support."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from ledfx.api.scenes import ScenesEndpoint
from ledfx.api.scenes_id import SceneEndpoint
from ledfx.configuration.models import Scene
from ledfx.events import SceneDeletedEvent
from ledfx.playlists import PlaylistManager
from ledfx.preset_manager import PresetManager
from ledfx.scenes import SceneManager
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.v1_requests import call_v1
from tests.test_utilities.virtuals_core import enter_safe_mode

BUILTIN_PRESETS = {
    "scroll": {
        "rainbow-scroll": {
            "name": "Rainbow Scroll",
            "config": {"speed": 2, "gradient": "rainbow"},
        }
    }
}


@pytest.fixture(autouse=True)
def builtin_presets():
    with patch.dict("ledfx.presets.ledfx_presets", BUILTIN_PRESETS, clear=True):
        yield


class MockLedFx:
    """Mock LedFx instance for testing."""

    def __init__(self):
        fake = fake_ledfx({"scenes": {}, "user_presets": {}})
        self.config = fake.config
        self.config_store = fake.config_store
        self.loop = fake.loop
        self.config_dir = "/tmp/test"
        self.virtuals = MagicMock()
        self.virtuals.get.return_value = None  # there are none
        self.effects = MagicMock()
        self.effects.types.return_value = ["bars", "scroll", "energy"]
        self.events = MagicMock()
        self.integrations = MagicMock()
        self.playlists = PlaylistManager(self)
        fake.effects = self.effects
        self.presets = PresetManager(fake)
        self.palette = fake.palette
        self.song_moments = fake.song_moments
        self.scenes = SceneManager(self)


@pytest.mark.asyncio
async def test_post_scene_preserves_action_fields():
    """Test that POST /api/scenes preserves action fields."""
    mock_ledfx = MockLedFx()
    endpoint = ScenesEndpoint(mock_ledfx)

    request_data = {
        "name": "Test Scene",
        "virtuals": {
            "v1": {
                "action": "activate",
                "type": "bars",
                "config": {"speed": 2},
            },
            "v2": {"action": "stop"},
            "v3": {"action": "forceblack"},
            "v4": {"action": "ignore"},
            "v5": {
                "action": "activate",
                "type": "scroll",
                "preset": "rainbow-scroll",
            },
        },
    }

    mock_request = AsyncMock()
    mock_request.json = AsyncMock(return_value=request_data)

    response = await endpoint.post(mock_request)
    data = json.loads(response.body.decode())

    assert data["status"] == "success"
    scene_config = data["scene"]["config"]

    # Verify all action fields are preserved
    assert scene_config["virtuals"]["v1"]["action"] == "activate"
    assert scene_config["virtuals"]["v1"]["type"] == "bars"
    assert scene_config["virtuals"]["v2"]["action"] == "stop"
    assert scene_config["virtuals"]["v3"]["action"] == "forceblack"
    assert scene_config["virtuals"]["v4"]["action"] == "ignore"
    assert scene_config["virtuals"]["v5"]["action"] == "activate"
    assert scene_config["virtuals"]["v5"]["type"] == "scroll"
    assert scene_config["virtuals"]["v5"]["preset"] == "rainbow-scroll"


@pytest.mark.asyncio
async def test_post_scene_preserves_legacy_format():
    """Test that POST /api/scenes preserves legacy format."""
    mock_ledfx = MockLedFx()
    endpoint = ScenesEndpoint(mock_ledfx)

    request_data = {
        "name": "Legacy Scene",
        "virtuals": {
            "v1": {"type": "energy", "config": {"intensity": 5}},
            "v2": {},
        },
    }

    mock_request = AsyncMock()
    mock_request.json = AsyncMock(return_value=request_data)

    response = await endpoint.post(mock_request)
    data = json.loads(response.body.decode())

    assert data["status"] == "success"
    scene_config = data["scene"]["config"]

    # Legacy format should be preserved (no action field added)
    assert scene_config["virtuals"]["v1"]["type"] == "energy"
    assert "action" not in scene_config["virtuals"]["v1"]
    assert scene_config["virtuals"]["v2"] == {}


@pytest.mark.asyncio
async def test_post_scene_mixed_legacy_and_new():
    """Test that POST can handle mixed legacy and new format in same scene."""
    mock_ledfx = MockLedFx()
    endpoint = ScenesEndpoint(mock_ledfx)

    request_data = {
        "name": "Mixed Scene",
        "virtuals": {
            "v1": {"type": "bars", "config": {"speed": 1}},  # Legacy
            "v2": {"action": "stop"},  # New
            "v3": {},  # Legacy empty
            "v4": {
                "action": "activate",
                "type": "scroll",
                "preset": "rainbow-scroll",
            },  # New
        },
    }

    mock_request = AsyncMock()
    mock_request.json = AsyncMock(return_value=request_data)

    response = await endpoint.post(mock_request)
    data = json.loads(response.body.decode())

    assert data["status"] == "success"
    scene_config = data["scene"]["config"]

    # Legacy entries preserved
    assert scene_config["virtuals"]["v1"]["type"] == "bars"
    assert "action" not in scene_config["virtuals"]["v1"]
    assert scene_config["virtuals"]["v3"] == {}

    # New format preserved
    assert scene_config["virtuals"]["v2"]["action"] == "stop"
    assert scene_config["virtuals"]["v4"]["action"] == "activate"
    assert scene_config["virtuals"]["v4"]["preset"] == "rainbow-scroll"


@pytest.mark.asyncio
async def test_get_scenes_includes_preset_detection():
    """Test that GET /api/scenes includes preset detection."""
    mock_ledfx = MockLedFx()
    mock_ledfx.config.scenes = {
        "scene-1": {
            "name": "Scene 1",
            "virtuals": {
                "v1": {
                    "action": "activate",
                    "type": "scroll",
                    "config": {"speed": 2, "gradient": "rainbow"},
                },
            },
        },
    }

    endpoint = ScenesEndpoint(mock_ledfx)

    response = await endpoint.get()
    data = json.loads(response.body.decode())

    assert data["status"] == "success"
    assert "scenes" in data
    assert "scene-1" in data["scenes"]

    # Check preset was detected and added
    virtual_config = data["scenes"]["scene-1"]["virtuals"]["v1"]
    assert virtual_config["preset"] == "rainbow-scroll"
    assert virtual_config["preset_category"] == "ledfx_presets"


@pytest.mark.asyncio
async def test_get_scene_by_id_includes_preset_detection():
    """Test that GET /api/scenes/{id} includes preset detection."""
    mock_ledfx = MockLedFx()
    mock_ledfx.config.scenes = {
        "my-scene": {
            "name": "My Scene",
            "virtuals": {
                "v1": {
                    "action": "activate",
                    "type": "scroll",
                    "config": {"speed": 2, "gradient": "rainbow"},
                },
            },
        },
    }

    endpoint = SceneEndpoint(mock_ledfx)

    response = await endpoint.get("my-scene")
    data = json.loads(response.body.decode())

    assert data["status"] == "success"
    assert data["scene"]["id"] == "my-scene"

    virtual_config = data["scene"]["config"]["virtuals"]["v1"]
    assert virtual_config["preset"] == "rainbow-scroll"
    assert virtual_config["preset_category"] == "ledfx_presets"


@pytest.mark.asyncio
async def test_delete_scene_by_id_restful():
    """Test that DELETE /api/scenes/{id} works."""
    mock_ledfx = MockLedFx()
    mock_ledfx.config.scenes["test-scene"] = Scene(name="Test Scene")

    endpoint = SceneEndpoint(mock_ledfx)

    response = await endpoint.delete("test-scene")
    data = json.loads(response.body.decode())

    assert data["status"] == "success"
    assert "test-scene" in data["payload"]["reason"]

    # Verify scene was deleted
    assert "test-scene" not in mock_ledfx.config.scenes
    mock_ledfx.config_store.request_save.assert_called_once()


@pytest.mark.asyncio
async def test_delete_nonexistent_scene_returns_error():
    """Test that deleting a nonexistent scene returns an error."""
    mock_ledfx = MockLedFx()
    endpoint = SceneEndpoint(mock_ledfx)

    response = await endpoint.delete("missing-scene")
    data = json.loads(response.body.decode())

    assert data["status"] == "failed"
    assert "Scene not found" in data["payload"]["reason"]


@pytest.mark.asyncio
async def test_post_scene_with_upsert():
    """Test that POST with explicit id performs upsert."""
    mock_ledfx = MockLedFx()
    endpoint = ScenesEndpoint(mock_ledfx)

    # Create initial scene
    request_data = {
        "name": "Original Scene",
        "virtuals": {"v1": {"action": "stop"}},
    }

    mock_request = AsyncMock()
    mock_request.json = AsyncMock(return_value=request_data)

    response = await endpoint.post(mock_request)
    data = json.loads(response.body.decode())

    assert data["status"] == "success"
    scene_id = data["scene"]["id"]
    assert data["scene"]["config"]["name"] == "Original Scene"

    # Now upsert with same id and new name
    request_data_2 = {
        "id": scene_id,
        "name": "Updated Scene",
        "virtuals": {"v1": {"action": "forceblack"}},
    }

    mock_request.json = AsyncMock(return_value=request_data_2)
    response = await endpoint.post(mock_request)
    data = json.loads(response.body.decode())

    assert data["status"] == "success"
    assert data["scene"]["id"] == scene_id
    assert data["scene"]["config"]["name"] == "Updated Scene"
    assert data["scene"]["config"]["virtuals"]["v1"]["action"] == "forceblack"

    # Test upsert without name (name should remain unchanged)
    request_data_3 = {
        "id": scene_id,
        "virtuals": {"v1": {"action": "ignore"}},
    }

    mock_request.json = AsyncMock(return_value=request_data_3)
    response = await endpoint.post(mock_request)
    data = json.loads(response.body.decode())

    assert data["status"] == "success"
    assert data["scene"]["id"] == scene_id
    assert (
        data["scene"]["config"]["name"] == "Updated Scene"
    )  # Name preserved from previous update
    assert data["scene"]["config"]["virtuals"]["v1"]["action"] == "ignore"


@pytest.mark.asyncio
async def test_get_scenes_handles_virtuals_without_type_or_config():
    """Test that GET handles virtuals with only action field."""
    mock_ledfx = MockLedFx()
    mock_ledfx.config.scenes = {
        "scene-1": {
            "name": "Scene 1",
            "virtuals": {
                "v1": {"action": "stop"},
                "v2": {"action": "ignore"},
                "v3": dict[str, object](),  # Legacy empty
            },
        },
    }

    endpoint = ScenesEndpoint(mock_ledfx)

    response = await endpoint.get()
    data = json.loads(response.body.decode())

    assert data["status"] == "success"

    # Should not crash, and should not add preset fields for action-only virtuals
    virtuals = data["scenes"]["scene-1"]["virtuals"]
    assert "preset" not in virtuals["v1"]
    assert "preset" not in virtuals["v2"]
    assert "preset" not in virtuals["v3"]


@pytest.mark.asyncio
async def test_post_scene_warns_preset_without_type():
    """Test that POST /api/scenes logs warning when preset is provided without type."""
    mock_ledfx = MockLedFx()
    endpoint = ScenesEndpoint(mock_ledfx)

    request_data = {
        "name": "Invalid Preset Scene",
        "virtuals": {
            "v1": {
                "action": "activate",
                "preset": "rainbow-scroll",  # Missing required 'type' field
            },
        },
    }

    mock_request = MagicMock()
    mock_request.json = AsyncMock(return_value=request_data)

    with (
        patch("ledfx.api.scenes._LOGGER") as mock_logger,
    ):
        response = await endpoint.post(mock_request)
        data = json.loads(response.body.decode())

        assert data["status"] == "success"
        # Should have logged a warning about missing type
        mock_logger.warning.assert_called_once()
        warning_msg = mock_logger.warning.call_args[0][0]
        assert "preset" in warning_msg.lower()
        assert "type" in warning_msg.lower()
        warning_args = mock_logger.warning.call_args[0][1:]
        assert "v1" in warning_args


@dataclass
class V1Reply:
    """What a v1 route answered."""

    http_status: int
    status: str  # "success" or "failed"
    reason: str | None  # the payload's reason, when it has one


# Both v1 routes that delete a scene: the body's id, or the id in the path.
V1_DELETE_ROUTES = ["/api/scenes", "/api/scenes/{scene_id}"]


async def send_to_scenes_route(
    ledfx: MagicMock, method: str, body: Mapping[str, object]
) -> V1Reply:
    """Send a request to /api/scenes, as a client would."""
    http_status, reply = await call_v1(ScenesEndpoint(ledfx), method, body)
    payload = reply.get("payload", {})
    return V1Reply(http_status, reply["status"], payload.get("reason"))


async def delete_scene_through_v1(
    ledfx: MagicMock, route: str, scene_id: str
) -> V1Reply:
    """DELETE a scene through one of V1_DELETE_ROUTES, as a request would."""
    if route == "/api/scenes":
        return await send_to_scenes_route(ledfx, "DELETE", {"id": scene_id})
    http_status, reply = await call_v1(
        SceneEndpoint(ledfx), "DELETE", {}, scene_id=scene_id
    )
    payload = reply.get("payload", {})
    return V1Reply(http_status, reply["status"], payload.get("reason"))


def core_with_doomed_scene() -> MagicMock:
    """A fake core holding scene "doomed", with the real SceneManager and
    PlaylistManager."""
    ledfx = fake_ledfx({"scenes": {"doomed": {"name": "Doomed"}}})
    ledfx.playlists = PlaylistManager(ledfx)
    ledfx.scenes = SceneManager(ledfx)
    return ledfx


def deleted_scene_ids(ledfx: MagicMock) -> list[str]:
    """The scene ids of the SceneDeletedEvents the core fired."""
    fired = [call.args[0] for call in ledfx.events.fire_event.call_args_list]
    return [event.scene_id for event in fired if isinstance(event, SceneDeletedEvent)]


@pytest.mark.parametrize("route", V1_DELETE_ROUTES)
async def test_v1_delete_tells_listeners_the_scene_is_gone(route: str) -> None:
    """The v1 routes delete through the SceneManager, which fires
    SceneDeletedEvent."""
    ledfx = core_with_doomed_scene()
    reply = await delete_scene_through_v1(ledfx, route, "doomed")
    assert (reply.http_status, reply.status) == (200, "success")
    assert "doomed" not in ledfx.config.scenes
    assert deleted_scene_ids(ledfx) == ["doomed"]
    ledfx.config_store.request_save.assert_called_once()


@pytest.mark.parametrize("route", V1_DELETE_ROUTES)
async def test_v1_delete_is_refused_in_safe_mode(route: str) -> None:
    """Nothing could be saved, so the scene stays and nobody hears of it."""
    ledfx = core_with_doomed_scene()
    enter_safe_mode(ledfx)
    reply = await delete_scene_through_v1(ledfx, route, "doomed")
    assert reply == V1Reply(
        200,
        "failed",
        "Config changes are disabled in safe mode: config.json is not valid JSON",
    )
    assert "doomed" in ledfx.config.scenes
    assert deleted_scene_ids(ledfx) == []
    ledfx.config_store.request_save.assert_not_called()


# Each v1 request that creates or changes scene "doomed".
V1_SCENE_WRITES: dict[str, tuple[str, Mapping[str, object]]] = {
    "create": ("POST", {"name": "New", "virtuals": {}}),
    "create-from-snapshot": ("POST", {"name": "New"}),
    "update": ("POST", {"id": "doomed", "name": "Changed"}),
    "rename": ("PUT", {"id": "doomed", "action": "rename", "name": "Changed"}),
}


@pytest.mark.parametrize(
    ("method", "body"), list(V1_SCENE_WRITES.values()), ids=list(V1_SCENE_WRITES)
)
async def test_v1_scene_writes_are_refused_in_safe_mode(
    method: str, body: Mapping[str, object]
) -> None:
    """They went through the SceneManager's safe-mode check: a change that
    could never be saved is refused, not made in memory only."""
    ledfx = core_with_doomed_scene()
    enter_safe_mode(ledfx)
    reply = await send_to_scenes_route(ledfx, method, body)
    assert reply == V1Reply(
        200,
        "failed",
        "Config changes are disabled in safe mode: config.json is not valid JSON",
    )
    assert ledfx.config.scenes == {"doomed": Scene(name="Doomed")}
    ledfx.config_store.request_save.assert_not_called()
