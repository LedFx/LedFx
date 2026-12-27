import json
from collections.abc import Mapping

import pytest
from typing_extensions import override

from ledfx.api.scenes_id import SceneEndpoint
from ledfx.configuration.plugin import PluginConfig
from ledfx.preset_manager import PresetManager
from ledfx.scenes import SceneManager
from tests.test_utilities.fake_ledfx import fake_ledfx


class _DummySceneManager(SceneManager):
    @override
    def is_active(self, scene_id: str) -> bool:
        return scene_id == "active-scene"


class _DummyEffectClass:
    @staticmethod
    def get_combined_default_schema():
        return {}

    @staticmethod
    def config_model() -> type[PluginConfig]:
        return PluginConfig


class _DummyEffectRegistry:
    def types(self):
        return ["bars"]

    def knows(self, type_id: str) -> bool:
        return type_id in self.types()

    def lights_can_run(self, type_id: str) -> bool:
        return self.knows(type_id)

    def fitting(
        self, _type_id: str, settings: Mapping[str, object]
    ) -> Mapping[str, object]:
        return settings

    def get_class(self, _effect_id):
        return _DummyEffectClass


class _DummyLedFx:
    def __init__(self, scenes_config, presets_config=None, user_presets_config=None):
        fake = fake_ledfx(
            {
                "scenes": scenes_config,
                "user_presets": user_presets_config or {},
            }
        )
        self.config = fake.config
        self.config_store = fake.config_store
        self.scenes = _DummySceneManager(fake)
        self.effects = fake.effects = _DummyEffectRegistry()
        self.palette = fake.palette
        self.presets = PresetManager(fake)


@pytest.mark.asyncio
async def test_get_scene_returns_scene_with_id_and_config():
    scene_id = "test-scene"
    scene_config = {
        "name": "Test Scene",
        "virtuals": {
            "v1": {"type": "bars", "config": {"speed": 2}},
        },
    }
    ledfx = _DummyLedFx({scene_id: scene_config})
    endpoint = SceneEndpoint(ledfx)

    response = await endpoint.get(scene_id)
    assert response.status == 200

    data = json.loads(response.body.decode())
    assert data["status"] == "success"
    assert data["scene"]["id"] == scene_id
    assert data["scene"]["config"]["name"] == "Test Scene"
    assert data["scene"]["config"]["active"] is False


@pytest.mark.asyncio
async def test_get_scene_returns_active_flag_true_for_active_scene():
    scene_id = "active-scene"
    scene_config = {
        "name": "Active Scene",
        "virtuals": {},
    }
    ledfx = _DummyLedFx({scene_id: scene_config})
    endpoint = SceneEndpoint(ledfx)

    response = await endpoint.get(scene_id)
    data = json.loads(response.body.decode())

    assert data["scene"]["config"]["active"] is True


@pytest.mark.asyncio
async def test_get_scene_returns_error_for_nonexistent_scene():
    ledfx = _DummyLedFx({})
    endpoint = SceneEndpoint(ledfx)

    response = await endpoint.get("nonexistent")
    assert response.status == 200
    data = json.loads(response.body.decode())
    assert data["status"] == "failed"


@pytest.mark.asyncio
async def test_get_scene_handles_empty_virtual_effect():
    scene_id = "empty-virtual-scene"
    scene_config = {
        "name": "Empty Virtual Scene",
        "virtuals": {
            "v1": {},
        },
    }
    ledfx = _DummyLedFx({scene_id: scene_config})
    endpoint = SceneEndpoint(ledfx)

    response = await endpoint.get(scene_id)
    data = json.loads(response.body.decode())

    virtuals = data["scene"]["config"]["virtuals"]
    assert "preset" not in virtuals["v1"]
    assert "preset_category" not in virtuals["v1"]


@pytest.mark.asyncio
async def test_get_scene_handles_scene_with_no_virtuals():
    scene_id = "no-virtuals-scene"
    scene_config = {
        "name": "No Virtuals Scene",
    }
    ledfx = _DummyLedFx({scene_id: scene_config})
    endpoint = SceneEndpoint(ledfx)

    response = await endpoint.get(scene_id)
    data = json.loads(response.body.decode())

    assert data["status"] == "success"
    assert data["scene"]["config"]["virtuals"] == {}  # the model always has it
