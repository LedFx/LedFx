"""The scene editor copies a built-in preset's settings from /api/config into a
scene, and shows the preset that v1 then finds for the scene."""

from collections.abc import AsyncIterator, Iterator
from unittest.mock import MagicMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from ledfx.api.config import ConfigEndpoint
from ledfx.api.presets import PresetsEndpoint
from ledfx.api.scenes import ScenesEndpoint
from ledfx.api.scenes_id import SceneEndpoint
from ledfx.presets import ledfx_presets
from ledfx.scenes import SceneManager
from tests.test_utilities.virtuals_core import running_core
from tests.v1_golden.harness import build_app

BIRD = "dj bird"
Client = TestClient[web.Request, web.Application]


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in running_core(monkeypatch):
        core.scenes = SceneManager(core)
        yield core


@pytest.fixture
async def client(ledfx: MagicMock) -> AsyncIterator[Client]:
    endpoints = (ConfigEndpoint, PresetsEndpoint, ScenesEndpoint, SceneEndpoint)
    async with TestClient(TestServer(build_app(ledfx, endpoints))) as client:
        yield client


async def _library(client: Client) -> dict[str, dict[str, dict[str, object]]]:
    response = await client.get("/api/config", json="ledfx_presets")
    assert response.status == 200
    library = (await response.json())["ledfx_presets"]
    return library


async def test_a_scene_with_a_built_in_preset_shows_that_preset(
    client: Client, ledfx: MagicMock
) -> None:
    ledfx.virtuals.set_effect(BIRD, "singleColor", None)
    created = await client.post("/api/scenes", json={"name": "Edited"})
    scene_id = (await created.json())["scene"]["id"]
    library = await _library(client)
    other: dict[str, str | None] = {}  # what is shown instead of the preset
    for effect_type in ledfx.effects.types():
        for preset_id, preset in library.get(effect_type, {}).items():
            entry = {
                "type": effect_type,
                "config": preset["config"],
                "preset": preset_id,
            }
            body = {"id": scene_id, "name": "Edited", "virtuals": {BIRD: entry}}
            saved = await client.post("/api/scenes", json=body)
            assert saved.status == 200
            answer = await (await client.get(f"/api/scenes/{scene_id}")).json()
            found = answer["scene"]["config"]["virtuals"][BIRD]
            if found.get("preset_category") != "ledfx_presets":
                other[f"{effect_type}/{preset_id}"] = None
            elif found["preset"] != preset_id:
                other[f"{effect_type}/{preset_id}"] = found["preset"]
    # These two have the same settings as an earlier preset of their type.
    assert other == {"filter/red-low": "reset", "singleColor/yellow": "orange"}


async def test_the_config_has_every_stored_built_in_preset_and_no_other(
    client: Client,
) -> None:
    """Not "reset", which LedFx makes from the defaults, and also the presets of
    an effect type that isn't registered (template2d)."""
    shown = {
        effect_type: list(of) for effect_type, of in (await _library(client)).items()
    }
    assert shown == {effect_type: list(of) for effect_type, of in ledfx_presets.items()}


async def test_the_presets_in_the_config_do_not_depend_on_what_was_listed(
    client: Client, ledfx: MagicMock
) -> None:
    before = await _library(client)
    for effect_type in ledfx.effects.types():
        listed = await client.get(f"/api/effects/{effect_type}/presets")
        assert listed.status == 200
    assert await _library(client) == before
