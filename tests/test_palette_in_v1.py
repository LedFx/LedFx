"""What API v1, which knows no palette ids, answers and stores for settings that
refer to a saved gradient."""

import json
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.api.presets import PresetsEndpoint
from ledfx.api.scenes import ScenesEndpoint
from ledfx.api.scenes_id import SceneEndpoint
from ledfx.api.virtual_presets import VirtualPresetsEndpoint
from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import Scene
from ledfx.scenes import SceneManager
from tests.test_utilities.palette import gradient_id, saved_gradients
from tests.test_utilities.virtuals_core import cfg, running_core
from tests.v1_golden.harness import Step, build_app, replay

ENDPOINTS = (PresetsEndpoint, ScenesEndpoint, SceneEndpoint, VirtualPresetsEndpoint)

DAWN = "linear-gradient(90deg, #ff0000 0%, #ffff00 100%)"
DUSK = "linear-gradient(90deg, #0000ff 0%, #800080 100%)"
BIRD = VirtualIdStr("dj bird")
DAWN_ID = gradient_id(0)


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """A core where "dj bird" runs a gradient the user saved."""
    for core in running_core(monkeypatch):
        core.config.user_gradients.update(saved_gradients({"Dawn": DAWN}))
        core.scenes = SceneManager(core)
        core.virtuals.set_effect(BIRD, "gradient", cfg({"gradient": DAWN_ID}))
        yield core


async def answer(ledfx: MagicMock, step: Step) -> str:
    """The body v1 answers, as text: ids show anywhere in it."""
    (record,) = await replay(build_app(ledfx, ENDPOINTS), [step])
    assert isinstance(record, dict)
    assert record["status"] == 200
    return str(record["body"])


def scene_with(gradient: str) -> dict[str, object]:
    config: dict[str, object] = {"gradient": gradient}
    return {
        "name": "Evening",
        "virtuals": {"dj bird": {"type": "gradient", "config": config}},
    }


def gradient_in_scene(ledfx: MagicMock, scene_id: str) -> object:
    config = ledfx.scenes.get_or_raise(scene_id).virtuals[BIRD].config
    return config["gradient"]


async def test_a_scene_shows_the_value(ledfx: MagicMock) -> None:
    scene_id = ledfx.scenes.create(Scene.model_validate(scene_with(DAWN_ID)))
    for path in ("/api/scenes", f"/api/scenes/{scene_id}"):
        body = await answer(ledfx, ("GET", path, None))
        assert DAWN in body
        assert DAWN_ID not in body


async def test_a_new_scene_is_linked_as_the_light_is(ledfx: MagicMock) -> None:
    snapshot: dict[str, object] = {"name": "Snapshot"}
    for number, body in enumerate((snapshot, scene_with(DAWN))):
        shown = await answer(
            ledfx, ("POST", "/api/scenes", {**body, "name": f"S{number}"})
        )
        assert DAWN in shown
        assert DAWN_ID not in shown
        scene_id = json.loads(shown)["scene"]["id"]
        assert gradient_in_scene(ledfx, scene_id) == DAWN_ID


async def test_a_scene_sent_back_stays_linked(ledfx: MagicMock) -> None:
    scene_id = ledfx.scenes.create(Scene.model_validate(scene_with(DAWN_ID)))
    ledfx.virtuals.clear_effect(BIRD)
    changed = {**scene_with(DAWN), "id": scene_id, "name": "Night"}
    await answer(ledfx, ("POST", "/api/scenes", changed))
    assert gradient_in_scene(ledfx, scene_id) == DAWN_ID
    await answer(ledfx, ("POST", "/api/scenes", {**scene_with(DUSK), "id": scene_id}))
    assert gradient_in_scene(ledfx, scene_id) == DUSK


async def test_a_preset_shows_the_value_and_is_active(ledfx: MagicMock) -> None:
    save: Step = ("POST", "/api/virtuals/dj%20bird/presets", {"name": "Calm"})
    saved = await answer(ledfx, save)
    listed = await answer(ledfx, ("GET", "/api/effects/gradient/presets", None))
    of_light = await answer(ledfx, ("GET", "/api/virtuals/dj%20bird/presets", None))
    for body in (saved, listed, of_light):
        assert DAWN in body
        assert DAWN_ID not in body
    preset_id = json.loads(saved)["preset"]["id"]
    assert (
        ledfx.config.user_presets["gradient"][preset_id].config["gradient"] == DAWN_ID
    )
    assert json.loads(of_light)["user_presets"][preset_id]["active"] is True
