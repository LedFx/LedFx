"""API v1 shows and takes the lights of a Blender as settings of it, as it always did
(ledfx/api/v1_blender.py)."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.api.config import ConfigEndpoint
from ledfx.api.effects import EffectsEndpoint as AllEffectsEndpoint
from ledfx.api.presets import PresetsEndpoint
from ledfx.api.scenes import ScenesEndpoint
from ledfx.api.v1_blender import settings_in_v1, taken_from_v1
from ledfx.api.virtual import VirtualEndpoint
from ledfx.api.virtual_effects import EffectsEndpoint
from ledfx.api.virtual_presets import VirtualPresetsEndpoint
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import EffectPart
from ledfx.effects.blender import Blender
from ledfx.scenes import SceneManager
from tests.test_utilities.v1_requests import call_v1
from tests.test_utilities.virtuals_core import (
    another_light,
    cfg,
    lights_shown,
    running_core,
)

pytestmark = pytest.mark.asyncio

MATRIX = VirtualId("matrix")
FIRE = EffectPart(type="fire")
# A light, stretched. Another one, repeated. And an effect of its own.
MIXED = {
    "mask": another_light("mirror", fit="stretch"),
    "foreground": another_light("dj bird", fit="tile"),
    "background": FIRE,
}
IN_V1 = {
    "mask": "mirror",
    "mask_stretch": "2d full",
    "foreground": "dj bird",
    "foreground_stretch": "2d tile",
    "background": "",
    "background_stretch": "2d full",
}


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """ "matrix" runs a Blender with the parts MIXED."""
    for core in running_core(monkeypatch):
        core.scenes = SceneManager(core)
        core.virtuals.set_effect(MATRIX, "blender", cfg({}), parts=MIXED)
        yield core


def parts_of(core: MagicMock, virtual_id: str = MATRIX) -> dict[str, EffectPart]:
    effect = core.virtuals.get_or_raise(virtual_id).running_effect
    assert isinstance(effect, Blender)
    return effect.to_store().parts


def of_v1(config: object) -> dict[str, object]:
    """The settings that only v1's Blender has."""
    assert isinstance(config, dict)
    return {name: config[name] for name in IN_V1}


# ---- the two ways


async def test_there_and_back_is_the_same() -> None:
    shown = settings_in_v1("blender", {"invert_mask": True}, MIXED)
    assert shown == {"invert_mask": True, **IN_V1}
    assert taken_from_v1("blender", shown, MIXED) == ({"invert_mask": True}, MIXED)


@pytest.mark.parametrize(
    ("sent", "expected"),
    [
        ({"background": "mirror"}, {"background": another_light("mirror")}),
        ({"mask": ""}, {"mask": None}),
        ({"mask": "dj bird"}, {"mask": another_light("dj bird")}),
        ({"mask_stretch": "2d tile"}, {"mask": another_light("mirror", fit="tile")}),
        ({"background_stretch": "2d tile"}, {}),
        # Nobody checks the settings that a client of v1 puts into a scene.
        ({"mask_stretch": "zoom"}, {}),
        ({"mask": 5}, {"mask": None}),
    ],
)
async def test_what_a_client_changes(
    sent: dict[str, object], expected: dict[str, EffectPart | None]
) -> None:
    _, parts = taken_from_v1("blender", {**IN_V1, **sent}, MIXED)
    for name, part in {**MIXED, **expected}.items():
        if part is None:
            assert name not in parts
        else:
            assert parts[name].type == part.type
            assert part.config.items() <= parts[name].config.items()


async def test_another_effect_is_left_as_it_is() -> None:
    settings = {"mask": "mirror"}
    assert settings_in_v1("gone", settings, {}) == settings
    assert taken_from_v1("gone", settings, {}) == (settings, {})


# ---- the routes


async def test_a_light_shows_them(ledfx: MagicMock) -> None:
    _, answer = await call_v1(EffectsEndpoint(ledfx), "GET", virtual_id=MATRIX)
    assert of_v1(answer["effect"]["config"]) == IN_V1
    _, answer = await call_v1(VirtualEndpoint(ledfx), "GET", virtual_id=MATRIX)
    assert of_v1(answer[MATRIX]["effect"]["config"]) == IN_V1
    _, answer = await call_v1(AllEffectsEndpoint(ledfx), "GET")
    assert of_v1(answer["effects"][MATRIX]["effect_config"]) == IN_V1


async def test_a_page_reads_changes_and_writes(ledfx: MagicMock) -> None:
    endpoint = EffectsEndpoint(ledfx)
    before = parts_of(ledfx)
    _, answer = await call_v1(endpoint, "GET", virtual_id=MATRIX)
    config = {**answer["effect"]["config"], "invert_mask": True}
    for method in ("PUT", "POST"):
        body = {"type": "blender", "config": config}
        _, answer = await call_v1(endpoint, method, body, virtual_id=MATRIX)
        assert answer["effect"]["config"] == config
        assert parts_of(ledfx) == before


async def test_one_setting_chooses_a_light(ledfx: MagicMock) -> None:
    endpoint = EffectsEndpoint(ledfx)
    body = {"config": {"background": "empty"}}
    _, answer = await call_v1(endpoint, "PUT", body, virtual_id=MATRIX)
    assert of_v1(answer["effect"]["config"]) == {**IN_V1, "background": "empty"}
    lights = {"mask": "mirror", "foreground": "dj bird", "background": "empty"}
    assert lights_shown(parts_of(ledfx)) == lights
    body = {"config": {"mask": ""}}
    await call_v1(endpoint, "PUT", body, virtual_id=MATRIX)
    del lights["mask"]
    assert lights_shown(parts_of(ledfx)) == lights
    entry = ledfx.virtuals.get_or_raise(MATRIX).entry
    assert lights_shown(entry.effect.parts) == lights


async def test_a_blender_starts_with_its_lights(ledfx: MagicMock) -> None:
    body = {"type": "blender", "config": {"mask": "mirror", "foreground": "matrix"}}
    endpoint = EffectsEndpoint(ledfx)
    await call_v1(endpoint, "POST", body, virtual_id="dj bird")
    expected = {"mask": "mirror", "foreground": "matrix"}
    assert lights_shown(parts_of(ledfx, "dj bird")) == expected
    # Without settings, those from before come back.
    await call_v1(endpoint, "POST", {"type": "rainbow"}, virtual_id="dj bird")
    await call_v1(endpoint, "POST", {"type": "blender"}, virtual_id="dj bird")
    assert lights_shown(parts_of(ledfx, "dj bird")) == expected


async def test_a_refused_setting_is_named(ledfx: MagicMock) -> None:
    before = parts_of(ledfx)
    for method in ("PUT", "POST"):
        body = {"type": "blender", "config": {"mask_stretch": "zoom"}}
        status, answer = await call_v1(
            EffectsEndpoint(ledfx), method, body, virtual_id=MATRIX
        )
        assert status == 400
        assert answer["errors"][0]["loc"] == ["mask_stretch"]
    assert parts_of(ledfx) == before


def lights_and_types(core: MagicMock) -> dict[str, object]:
    """The light that each part shows, or the type of its effect."""
    return {
        name: part.config.get("virtual_id", part.type)
        for name, part in parts_of(core).items()
    }


async def test_all_lights_get_a_blender(ledfx: MagicMock) -> None:
    body = {
        "action": "apply_global_effect",
        "type": "blender",
        "virtuals": ["dj bird", MATRIX],
        "config": {"mask": "mirror"},
    }
    await call_v1(AllEffectsEndpoint(ledfx), "PUT", body)
    assert lights_shown(parts_of(ledfx, "dj bird")) == {"mask": "mirror"}
    assert lights_and_types(ledfx) == {"mask": "mirror", "background": "fire"}
    del body["config"]
    await call_v1(AllEffectsEndpoint(ledfx), "PUT", body)
    assert lights_and_types(ledfx) == {"mask": "mirror", "background": "fire"}
    # As for a single light, this takes away the lights that v1 shows.
    await call_v1(AllEffectsEndpoint(ledfx), "PUT", {**body, "config": {}})
    assert parts_of(ledfx, "dj bird") == {}
    assert lights_and_types(ledfx) == {"background": "fire"}


async def test_all_lights_lose_a_light(ledfx: MagicMock) -> None:
    body = {"action": "apply_global_effect", "type": "blender"}
    chosen = {**body, "config": {"mask": "mirror"}}
    await call_v1(AllEffectsEndpoint(ledfx), "PUT", chosen)
    assert lights_shown(parts_of(ledfx, "dj bird")) == {"mask": "mirror"}
    await call_v1(AllEffectsEndpoint(ledfx), "PUT", {**body, "config": {"mask": ""}})
    assert parts_of(ledfx, "dj bird") == {}
    assert lights_and_types(ledfx) == {"background": "fire"}


async def test_each_of_all_lights_keeps_the_effects_of_its_own(
    ledfx: MagicMock,
) -> None:
    """v1 can't show them, so a client that sends back what it read doesn't mean
    them."""
    virtual = ledfx.virtuals.get_or_raise(MATRIX)
    _, read = await call_v1(EffectsEndpoint(ledfx), "GET", virtual_id=MATRIX)
    body = {"action": "apply_global_effect", "type": "blender"}
    config = read["effect"]["config"] | {"mask_cutoff": 0.5}
    await call_v1(AllEffectsEndpoint(ledfx), "PUT", {**body, "config": config})
    assert virtual.running_effect.config.mask_cutoff == 0.5
    lights = {"mask": "mirror", "foreground": "dj bird"}
    assert lights_and_types(ledfx) == {**lights, "background": "fire"}
    assert lights_shown(parts_of(ledfx, "dj bird")) == lights


async def test_a_scene_shows_and_takes_them(ledfx: MagicMock) -> None:
    scenes = ScenesEndpoint(ledfx)
    _, answer = await call_v1(scenes, "POST", {"name": "Party"})
    scene_id = answer["scene"]["id"]
    shown = answer["scene"]["config"]["virtuals"][MATRIX]
    assert of_v1(shown["config"]) == IN_V1
    assert "parts" not in shown
    before = ledfx.scenes.get_or_raise(scene_id).virtuals[MATRIX]

    entry = {"type": "blender", "config": shown["config"]}
    body = {"id": scene_id, "name": "Party", "virtuals": {MATRIX: entry}}
    await call_v1(scenes, "POST", body)
    stored = ledfx.scenes.get_or_raise(scene_id).virtuals[MATRIX]
    assert (stored.config, stored.parts) == (before.config, before.parts)

    # A light that the scene doesn't have yet.
    entry = {"type": "blender", "config": {"mask": "mirror"}}
    body = {"id": scene_id, "name": "Party", "virtuals": {"dj bird": entry}}
    _, answer = await call_v1(scenes, "POST", body)
    shown = answer["scene"]["config"]["virtuals"]["dj bird"]["config"]
    assert shown["mask"] == "mirror"
    stored = ledfx.scenes.get_or_raise(scene_id).virtuals["dj bird"]
    assert lights_shown(stored.parts) == {"mask": "mirror"}
    assert "mask" not in stored.config
    ledfx.scenes.activate(scene_id)
    assert lights_shown(parts_of(ledfx, "dj bird")) == {"mask": "mirror"}


async def test_a_scene_names_the_preset_that_it_has(ledfx: MagicMock) -> None:
    preset_id = ledfx.presets.save_running_effect(MATRIX, "Mine")
    _, answer = await call_v1(ScenesEndpoint(ledfx), "POST", {"name": "Party"})
    _, listed = await call_v1(ScenesEndpoint(ledfx), "GET")
    shown = listed["scenes"][answer["scene"]["id"]]["virtuals"][MATRIX]
    assert shown["preset"] == preset_id


async def test_a_preset_shows_them(ledfx: MagicMock) -> None:
    of_light = VirtualPresetsEndpoint(ledfx)
    _, saved = await call_v1(of_light, "POST", {"name": "Mine"}, virtual_id=MATRIX)
    assert of_v1(saved["preset"]["config"]) == IN_V1
    preset_id = saved["preset"]["id"]
    _, listed = await call_v1(of_light, "GET", virtual_id=MATRIX)
    assert of_v1(listed["user_presets"][preset_id]["config"]) == IN_V1
    assert listed["user_presets"][preset_id]["active"] is True
    nothing = {name: IN_V1["background"] for name in Blender.PARTS}
    reset = of_v1(listed["ledfx_presets"]["reset"]["config"])
    assert nothing.items() <= reset.items()
    _, listed = await call_v1(PresetsEndpoint(ledfx), "GET", effect_id="blender")
    assert of_v1(listed["user_presets"][preset_id]["config"]) == IN_V1

    body = {"category": "user_presets", "effect_id": "blender", "preset_id": preset_id}
    _, answer = await call_v1(of_light, "PUT", body, virtual_id="dj bird")
    assert of_v1(answer["effect"]["config"]) == IN_V1


async def test_an_export_has_the_parts_as_they_are_stored(ledfx: MagicMock) -> None:
    """Settings couldn't say what the background runs."""
    _, answer = await call_v1(ConfigEndpoint(ledfx), "GET")
    [entry] = [v for v in answer["virtuals"] if v["id"] == MATRIX]
    assert entry["effect"]["parts"]["background"]["type"] == "fire"
    assert "mask" not in entry["effect"]["config"]
