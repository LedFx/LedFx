"""/api/v2/effects, and saved effects wherever v2 has an effect."""

import gc
import weakref
from collections.abc import Iterator
from pathlib import Path
from typing import TypedDict
from unittest.mock import MagicMock

import pytest
from PIL import Image as PilImage

from ledfx.api.v2.models.plugins import effect_variant
from ledfx.api.v2.routes import effects
from ledfx.configuration.models import EffectDefinition
from ledfx.effect_builder.node_types import NODE_TYPES
from ledfx.saved_effects import SavedEffects
from ledfx.scenes import SceneManager
from tests.api_v2.virtuals_client import (
    BIRD,
    IDS,
    Client,
    core_of,
    expect_problem,
    told,
)
from tests.test_utilities.virtuals_core import enter_safe_mode, running_core

Json = dict[str, object]
PATH = "/api/v2/effects"
SCENES = "/api/v2/scenes"
SCHEMAS = "/api/v2/schemas/effect"
GONE = "eff_0000000000"
NEWER: Json = {"version": 99, "nodes": [], "output": None}


class DefinitionJson(TypedDict):
    id: str
    name: str
    builtin: bool
    definition: Json
    available: bool
    problems: list[Json]
    missing_pictures: list[str]


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in running_core(monkeypatch, IDS):
        core.scenes = SceneManager(core)
        yield core


def _waves(speed: object = 0.2, *dials: str) -> Json:
    return {
        "version": 1,
        "nodes": [{"id": "a", "type": "waves", "params": {"speed": speed}}],
        "output": "a",
        "dials": [{"id": dial, "node": "a", "param": dial} for dial in dials],
    }


def _nodes(definition: Json) -> list[object]:
    nodes = definition["nodes"]
    assert isinstance(nodes, list)
    return nodes


async def _save(
    client: Client, name: str = "Mine", definition: Json | None = None
) -> DefinitionJson:
    body = {"name": name, "definition": definition or _waves(0.2, "width")}
    resp = await client.post(PATH, json=body)
    assert resp.status == 201, await resp.text()
    saved: DefinitionJson = await resp.json()
    assert resp.headers["Location"] == f"{PATH}/{saved['id']}"
    return saved


async def _own(client: Client) -> list[DefinitionJson]:
    """The effects that people saved, from the list of all."""
    listed: list[DefinitionJson] = await (await client.get(PATH)).json()
    return [effect for effect in listed if not effect["builtin"]]


# ---- the routes ------------------------------------------------------------


async def test_the_built_in_effects_come_first(v2_client: Client) -> None:
    saved = await _save(v2_client, "A wave")
    listed = await (await v2_client.get(PATH)).json()
    built_in = sorted(core_of(v2_client).effects.classes())
    assert [effect["id"] for effect in listed] == [*built_in, saved["id"]]
    rainbow = {"id": "rainbow", "name": "Rainbow", "builtin": True, "available": True}
    assert rainbow in listed
    assert await (await v2_client.get(f"{PATH}/rainbow")).json() == rainbow


async def test_a_built_in_effect_stays_as_it_is(v2_client: Client) -> None:
    where = f"{PATH}/rainbow"
    body: Json = {"name": "Mine", "definition": _waves()}
    changed = await expect_problem(
        await v2_client.put(where, json=body), 409, "conflict"
    )
    assert changed["message"]["key"] == "builtin_effect_not_changeable"
    deleted = await expect_problem(await v2_client.delete(where), 409, "conflict")
    assert deleted["message"]["key"] == "builtin_effect_not_deletable"


async def test_what_uses_a_built_in_effect(v2_client: Client) -> None:
    await v2_client.put(f"{BIRD}/effect", json={"type": "scroll"})
    presets = "/api/v2/effects/scroll/presets"
    body: Json = {"name": "Mine", "config": Json()}
    made = await (await v2_client.post(presets, json=body)).json()
    used = await (await v2_client.get(f"{PATH}/scroll/usage")).json()
    assert used["virtual_ids"] == [IDS.bird]
    assert [preset["preset_id"] for preset in used["presets"]] == [made["id"]]


async def test_no_built_in_effect_has_a_word_of_a_path_for_its_id(
    v2_client: Client,
) -> None:
    """/effects/validate would be its own path otherwise."""
    fixed = {
        route.path.removeprefix("/effects/")
        for route in effects.router.routes
        if route.path.startswith("/effects/") and "{" not in route.path
    }
    assert fixed == {"validate"}
    assert not fixed & set(core_of(v2_client).effects.classes())


async def test_a_saved_effect_from_its_creation_to_its_end(v2_client: Client) -> None:
    saved = await _save(v2_client, " Mine ")
    where = f"{PATH}/{saved['id']}"
    expected: Json = {
        "id": saved["id"],
        "name": "Mine",
        "builtin": False,
        "definition": _waves(0.2, "width"),
        "available": True,
        "missing_pictures": [],
    }
    assert saved == expected
    assert await (await v2_client.get(where)).json() == expected
    assert await _own(v2_client) == [expected]

    changed: Json = {"name": "Ours", "definition": _waves(1)}
    resp = await v2_client.put(where, json=changed)
    assert await resp.json() == {**expected, **changed, "adjusted": []}

    assert (await v2_client.delete(where)).status == 204
    await expect_problem(await v2_client.get(where), 404, "not-found")
    await expect_problem(await v2_client.put(where, json=changed), 404, "not-found")
    await expect_problem(await v2_client.delete(where), 404, "not-found")
    notices = [notice for notice in told(v2_client) if notice[0] != "virtual"]
    assert notices == [
        (resource, resource_id, change)
        for change in ("changed", "changed", "removed")
        for resource, resource_id in (
            ("effect", saved["id"]),
            ("schema", f"effect/{saved['id']}"),
        )
    ]


@pytest.mark.parametrize("path", [PATH, f"{PATH}/validate"])
async def test_all_that_is_wrong_is_told_at_once(v2_client: Client, path: str) -> None:
    definition = _waves({"formula": "1 + ?"})
    definition["nodes"] = [
        *_nodes(definition),
        {"id": "b", "type": "solid", "params": {"brightness": 7}},
    ]
    body: Json = {"definition": definition}
    if path == PATH:
        body["name"] = "Mine"
    problem = await expect_problem(
        await v2_client.post(path, json=body), 422, "validation"
    )
    assert [error["loc"] for error in problem["errors"]] == [
        ["body", "definition", "nodes", 0, "params", "speed", "formula", 4],
        ["body", "definition", "nodes", 1, "params", "brightness"],
    ]


@pytest.mark.parametrize("path", [PATH, f"{PATH}/validate"])
async def test_a_dial_with_a_name_that_ledfx_uses(v2_client: Client, path: str) -> None:
    dial: Json = {"id": "model_config", "node": "a", "param": "width"}
    body: Json = {"definition": {**_waves(), "dials": [dial]}}
    if path == PATH:
        body["name"] = "Mine"
    resp = await v2_client.post(path, json=body)
    [error] = (await expect_problem(resp, 422, "validation"))["errors"]
    assert error["loc"] == ["body", "definition", "dials", 0, "id"]
    assert error["type"] == "dial_id_reserved"
    assert await _own(v2_client) == []


async def test_a_dial_named_like_a_setting_that_only_v1_shows(
    v2_client: Client,
) -> None:
    dials = [
        {"id": "audio_device", "node": "a", "param": "width"},
        {"id": "complex_segments", "node": "a", "param": "speed"},
    ]
    saved = await _save(v2_client, definition={**_waves(), "dials": dials})
    form = await (await v2_client.get(f"{SCHEMAS}/{saved['id']}")).json()
    assert {"audio_device", "complex_segments"} <= set(form["schema"]["properties"])


async def test_an_effect_in_a_layer_is_checked_as_strictly_as_on_a_light(
    v2_client: Client,
) -> None:
    shows = {"type": "rainbow", "config": {"brightness": "1", "no_such": 1}}
    also = {"type": "plasma2d", "config": {"gradient": "grd_abcdefghjk"}}
    nodes = [
        {"id": "a", "type": "effect", "params": {"effect": shows}},
        {"id": "b", "type": "effect", "params": {"effect": also}},
        {"id": "c", "type": "effect", "params": {"effect": {"type": "blender"}}},
    ]
    body: Json = {"definition": {"version": 1, "nodes": nodes, "output": "a"}}
    resp = await v2_client.post(f"{PATH}/validate", json=body)
    problem = await expect_problem(resp, 422, "validation")
    at: list[object] = ["body", "definition", "nodes"]
    assert [error["loc"] for error in problem["errors"]] == [
        [*at, 0, "params", "effect", "config", "brightness"],
        [*at, 0, "params", "effect", "config", "no_such"],
        [*at, 1, "params", "effect", "config", "gradient"],
        [*at, 2, "params", "effect", "type"],
    ]


async def test_an_effect_says_whether_a_layer_can_show_it(v2_client: Client) -> None:
    own = await _save(v2_client)
    forms = await (await v2_client.get(SCHEMAS)).json()
    not_usable = {form["type"] for form in forms if not form["usable_as_layer"]}
    # One that runs others, one that names a light, and one that people made.
    assert not_usable == {"blender", "radial", own["id"]}


async def test_an_effect_in_a_layer_comes_back_as_it_was_sent(
    v2_client: Client,
) -> None:
    shows = {"type": "rainbow", "config": {"speed": 2}}
    node: Json = {"id": "a", "type": "effect", "params": {"effect": shows}}
    definition: Json = {"version": 1, "nodes": [node], "output": "a"}
    saved = await _save(v2_client, definition=definition)
    assert saved["definition"] == definition


async def test_a_good_definition_passes_the_check_and_is_not_saved(
    v2_client: Client,
) -> None:
    resp = await v2_client.post(f"{PATH}/validate", json={"definition": _waves()})
    assert resp.status == 204
    assert await _own(v2_client) == []


async def test_a_color_in_it_must_exist(v2_client: Client) -> None:
    solid: Json = {"id": "a", "type": "solid", "params": {"color": "col_abcdefghjk"}}
    body: Json = {"definition": {"version": 1, "nodes": [solid], "output": "a"}}
    resp = await v2_client.post(f"{PATH}/validate", json=body)
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"][-2:] == ["params", "color"]


async def test_a_definition_has_a_size_limit(v2_client: Client) -> None:
    long = _waves()
    long["nodes"] = [{"id": "a", "type": "waves", "name": "x" * 70_000}]
    resp = await v2_client.post(f"{PATH}/validate", json={"definition": long})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["message"] == {
        "key": "effect_definition_too_large",
        "params": {"most_kb": 64},
    }


async def test_a_name_that_is_taken(v2_client: Client) -> None:
    saved = await _save(v2_client)
    for name, holder in (("mine", saved["id"]), ("Single Color", "single_color")):
        body: Json = {"name": name, "definition": _waves()}
        problem = await expect_problem(
            await v2_client.post(PATH, json=body), 409, "conflict"
        )
        assert problem["in_use_by"] == {"kind": "effect", "id": holder}


async def test_what_uses_it(v2_client: Client) -> None:
    solid: Json = {"id": "a", "type": "solid", "params": {"color": "col_0000000001"}}
    drawing: Json = {"version": 1, "nodes": [solid], "output": "a"}
    effect_id = (await _save(v2_client, definition=drawing))["id"]
    where = f"{PATH}/{effect_id}/usage"
    unused: Json = {
        "virtual_ids": list[str](),
        "scene_ids": list[str](),
        "presets": list[Json](),
        "effect_ids": list[str](),
        "playlist_ids": list[str](),
    }
    assert await (await v2_client.get(where)).json() == unused
    body: Json = {"type": effect_id}
    await v2_client.put(f"{BIRD}/effect", json=body)
    presets = f"/api/v2/effects/{effect_id}/presets"
    made = await v2_client.post(presets, json={"name": "Wide", "config": Json()})
    preset_id = (await made.json())["id"]
    assert await (await v2_client.get(where)).json() == {
        **unused,
        "virtual_ids": [IDS.bird],
        "presets": [{"effect_id": effect_id, "preset_id": preset_id, "name": "Wide"}],
    }
    color = await v2_client.get("/api/v2/colors/col_0000000001/usage")
    assert await color.json() == {**unused, "effect_ids": [effect_id]}
    gone = await v2_client.get(f"{PATH}/{GONE}/usage")
    await expect_problem(gone, 404, "not-found")


async def test_a_change_names_what_it_adjusted(v2_client: Client) -> None:
    saved = await _save(v2_client, definition=_waves(0.2, "width"))
    where = f"{PATH}/{saved['id']}"
    wide: Json = {"width": 2}
    body: Json = {"type": saved["id"], "config": wide}
    assert (await v2_client.put(f"{BIRD}/effect", json=body)).status == 200
    presets = f"/api/v2/effects/{saved['id']}/presets"
    resp = await v2_client.post(presets, json={"name": "Wide", "config": wide})
    preset = await resp.json()

    changed: Json = {"name": "Mine", "definition": _waves()}
    resp = await v2_client.put(where, json=changed)
    assert (await resp.json())["adjusted"] == [
        {"kind": "virtual", "id": IDS.bird},
        {"kind": "preset", "id": preset["id"]},
    ]
    # Nothing is left that a later request would be refused for.
    resp = await v2_client.patch(f"{BIRD}/effect", json={"config": {"brightness": 0.5}})
    assert resp.status == 200, await resp.text()
    resp = await v2_client.patch(
        f"{presets}/{preset['id']}", json={"config": {"brightness": 0.5}}
    )
    assert resp.status == 200, await resp.text()
    resp = await v2_client.delete(where)
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["in_use_by"] == {"kind": "virtual", "id": IDS.bird}


async def test_safe_mode_comes_first(v2_client: Client) -> None:
    saved = await _save(v2_client)
    enter_safe_mode(core_of(v2_client))
    good: Json = {"name": "Mine", "definition": NEWER}
    await expect_problem(await v2_client.post(PATH, json=good), 409, "safe-mode")
    where = f"{PATH}/{GONE}"
    await expect_problem(await v2_client.put(where, json=good), 409, "safe-mode")
    await expect_problem(await v2_client.delete(where), 409, "safe-mode")
    assert (await v2_client.get(f"{PATH}/{saved['id']}")).status == 200


async def test_one_from_a_newer_ledfx_can_be_renamed(
    v2_client: Client, v2_ledfx: MagicMock
) -> None:
    v2_ledfx.config.effect_definitions[GONE] = EffectDefinition(
        name="Newer", definition=NEWER
    )
    v2_ledfx.saved_effects = SavedEffects(v2_ledfx)
    [shown] = await _own(v2_client)
    assert shown["available"] is False
    assert shown["problems"][0]["loc"] == ["version"]
    resp = await v2_client.put(
        f"{PATH}/{GONE}", json={"name": "Later", "definition": NEWER}
    )
    assert (await resp.json())["name"] == "Later"
    assert GONE not in {s["type"] for s in await (await v2_client.get(SCHEMAS)).json()}


# ---- as an effect like any other -------------------------------------------


async def test_it_is_in_the_list_of_effects_with_its_dials(v2_client: Client) -> None:
    built_in = await (await v2_client.get(SCHEMAS)).json()
    saved = await _save(v2_client)
    listed = await (await v2_client.get(SCHEMAS)).json()
    assert listed[:-1] == built_in
    schema = listed[-1]
    assert (schema["type"], schema["name"]) == (saved["id"], "Mine")
    assert (schema["summary"], schema["search_words"]) == (None, [])
    assert schema["schema"]["properties"]["width"]["maximum"] == 4
    assert "background_color" in schema["hidden"]
    one = await v2_client.get(f"{SCHEMAS}/{saved['id']}")
    assert await one.json() == schema
    await expect_problem(await v2_client.get(f"{SCHEMAS}/{GONE}"), 404, "not-found")


async def test_its_settings_are_worked_out_once_for_each_change(
    v2_client: Client, v2_ledfx: MagicMock
) -> None:
    """Each step of a slider checks its value against them."""
    effect_id = (await _save(v2_client, definition=_waves(0.2, "width")))["id"]
    before = effect_variant(effect_id, v2_ledfx.effects)
    assert effect_variant(effect_id, v2_ledfx.effects) is before
    changed: Json = {"name": "Mine", "definition": _waves(0.3)}
    assert (await v2_client.put(f"{PATH}/{effect_id}", json=changed)).status == 200
    now = effect_variant(effect_id, v2_ledfx.effects)
    assert before.model_fields.keys() - now.model_fields.keys() == {"width"}


async def test_what_it_was_before_a_change_does_not_stay_in_memory(
    v2_client: Client, v2_ledfx: MagicMock
) -> None:
    """People change an effect many times while they build it."""
    effect_id = (await _save(v2_client, definition=_waves(0.2, "width")))["id"]
    await v2_client.put(f"{BIRD}/effect", json={"type": effect_id})
    models: list[weakref.ref[type[object]]] = []
    for speed in (0.3, 0.4, 0.5):
        models.append(weakref.ref(v2_ledfx.effects.get_class(effect_id).config_model()))
        for path in (SCHEMAS, f"{SCHEMAS}/{effect_id}", BIRD):
            assert (await v2_client.get(path)).status == 200
        resp = await v2_client.patch(f"{BIRD}/effect", json={"config": {"width": 1}})
        assert resp.status == 200, await resp.text()
        changed: Json = {"name": "Mine", "definition": _waves(speed, "width")}
        assert (await v2_client.put(f"{PATH}/{effect_id}", json=changed)).status == 200
    gc.collect()
    assert [model() for model in models] == [None, None, None]


async def test_a_light_runs_it(v2_client: Client) -> None:
    effect_id = (await _save(v2_client))["id"]
    effect = f"{BIRD}/effect"
    resp = await v2_client.put(effect, json={"type": effect_id, "config": {"width": 1}})
    assert resp.status == 200, await resp.text()
    shown = (await resp.json())["effect"]
    assert shown["type"] == effect_id
    assert (shown["config"]["width"], shown["config"]["brightness"]) == (1, 1)

    resp = await v2_client.patch(effect, json={"config": {"width": 2}})
    assert (await resp.json())["config"]["width"] == 2
    assert (await (await v2_client.get(BIRD)).json())["effect"]["type"] == effect_id
    history = await (await v2_client.get(f"{BIRD}/effect-history")).json()
    assert effect_id in {entry["type"] for entry in history}

    for wrong in ({"width": 9}, {"width": "1"}, {"height": 1}):
        resp = await v2_client.patch(effect, json={"config": wrong})
        await expect_problem(resp, 422, "validation")


async def test_a_type_that_was_never_saved(v2_client: Client) -> None:
    resp = await v2_client.put(f"{BIRD}/effect", json={"type": GONE})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "type"]


async def test_deleting_one_in_use_says_where(v2_client: Client) -> None:
    effect_id = (await _save(v2_client))["id"]
    await v2_client.put(f"{BIRD}/effect", json={"type": effect_id})
    resp = await v2_client.delete(f"{PATH}/{effect_id}")
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["message"] == {
        "key": "effect_in_use",
        "params": {"name": "Mine", "users": '"dj bird"'},
    }


async def test_a_dials_label_stays_as_it_was_typed(v2_client: Client) -> None:
    """Glow Level is also what LedFx would make of glow_level."""
    dial = {"id": "glow_level", "node": "a", "param": "speed", "label": "Glow Level"}
    saved = await _save(v2_client, definition={**_waves(), "dials": [dial]})
    listed = await (await v2_client.get(f"{SCHEMAS}/{saved['id']}")).json()
    assert listed["schema"]["properties"]["glow_level"]["title"] == "Glow Level"


async def test_a_virtual_sets_what_an_effect_in_a_layer_shows(
    v2_client: Client,
) -> None:
    shown = {"type": "rainbow", "config": {"blur": 2}}
    definition: Json = {
        "version": 1,
        "nodes": [{"id": "a", "type": "effect", "params": {"effect": shown}}],
        "output": "a",
        "dials": [{"id": "soft", "node": "a", "param": "effect", "setting": "blur"}],
    }
    saved = await _save(v2_client, definition=definition)
    assert saved["definition"] == definition
    on_virtual = f"/api/v2/virtuals/{IDS.bird}/effect"
    resp = await v2_client.put(on_virtual, json={"type": saved["id"]})
    assert (await resp.json())["effect"]["config"]["soft"] == 2
    resp = await v2_client.patch(on_virtual, json={"config": {"soft": 7}})
    assert (await resp.json())["config"]["soft"] == 7
    for bad in (11, "a lot"):
        resp = await v2_client.patch(on_virtual, json={"config": {"soft": bad}})
        [error] = (await expect_problem(resp, 422, "validation"))["errors"]
        assert error["loc"][-1] == "soft"


@pytest.mark.parametrize("setting", ["blur", "gradient_roll", "advanced"])
async def test_a_dial_that_forms_would_hide_is_refused(
    v2_client: Client, setting: str
) -> None:
    """Of a matrix effect, blur does nothing in a layer."""
    shown = {"type": "noise2d", "config": {}}
    dial = {"id": "it", "node": "a", "param": "effect", "setting": setting}
    definition: Json = {
        "version": 1,
        "nodes": [{"id": "a", "type": "effect", "params": {"effect": shown}}],
        "output": "a",
        "dials": [dial],
    }
    resp = await v2_client.post(PATH, json={"name": "Mine", "definition": definition})
    [error] = (await expect_problem(resp, 422, "validation"))["errors"]
    assert error["loc"] == ["body", "definition", "dials", 0, "setting"]


async def test_presets_follow_a_change_of_the_dials(v2_client: Client) -> None:
    effect_id = (await _save(v2_client))["id"]
    presets = f"/api/v2/effects/{effect_id}/presets"
    body: Json = {"name": "Wide", "config": {"width": 3}}
    resp = await v2_client.post(presets, json=body)
    assert resp.status == 201, await resp.text()
    preset = await resp.json()
    assert preset["effect"]["config"]["width"] == 3

    definition = _waves(0.2, "width")
    definition["dials"] = [{"id": "width", "node": "a", "param": "depth"}]
    replaced: Json = {"name": "Mine", "definition": definition}
    assert (await v2_client.put(f"{PATH}/{effect_id}", json=replaced)).status == 200
    # 3 is no depth: the preset shows and starts what its default is.
    where = f"{presets}/{preset['id']}"
    assert (await (await v2_client.get(where)).json())["effect"]["config"]["width"] == 1
    ref: Json = {"type": effect_id, "preset_id": preset["id"]}
    resp = await v2_client.post(f"{BIRD}/apply-preset", json=ref)
    assert (await resp.json())["effect"]["config"]["width"] == 1
    active = await (await v2_client.get(f"{BIRD}/presets")).json()
    assert {p["name"] for p in active if p["active"]} == {"reset", "Wide"}
    resp = await v2_client.patch(where, json={"config": {"brightness": 0.5}})
    assert resp.status == 200, await resp.text()


async def test_a_copy_of_a_light_follows_a_change_too(v2_client: Client) -> None:
    effect_id = (await _save(v2_client, definition=_waves(0.2, "width")))["id"]
    wide: Json = {"width": 2}
    await v2_client.put(f"{BIRD}/effect", json={"type": effect_id, "config": wide})
    presets = f"/api/v2/effects/{effect_id}/presets"
    resp = await v2_client.post(presets, json={"name": "Wide", "config": wide})
    preset_id = (await resp.json())["id"]
    copy = await v2_client.post(f"{BIRD}/duplicate", json={"name": "Second"})
    copy_id = (await copy.json())["id"]
    assert (await (await v2_client.get(BIRD)).json())["matching_preset_id"] == preset_id

    changed: Json = {"name": "Mine", "definition": _waves()}
    resp = await v2_client.put(f"{PATH}/{effect_id}", json=changed)
    assert (await resp.json())["adjusted"] == [
        {"kind": "virtual", "id": IDS.bird},
        {"kind": "virtual", "id": copy_id},
        {"kind": "preset", "id": preset_id},
    ]


async def test_a_scene_starts_it(v2_client: Client) -> None:
    effect_id = (await _save(v2_client))["id"]
    entry: Json = {
        "virtual_id": IDS.bird,
        "action": "activate",
        "effect": {"type": effect_id, "config": {"width": 1}},
    }
    resp = await v2_client.post(SCENES, json={"name": "Party", "virtuals": [entry]})
    assert resp.status == 201, await resp.text()
    scene = await resp.json()
    assert scene["virtuals"][0]["effect"]["type"] == effect_id
    resp = await v2_client.post(f"{SCENES}/{scene['id']}/activate")
    assert resp.status == 200, await resp.text()
    shown = await (await v2_client.get(f"{BIRD}/effect")).json()
    assert (shown["type"], shown["config"]["width"]) == (effect_id, 1)


async def test_every_recipe_can_be_saved_and_run(v2_client: Client) -> None:
    recipes = await (await v2_client.get("/api/v2/effect-recipes")).json()
    assert len(recipes) >= 5
    for recipe in recipes:
        saved = await _save(v2_client, recipe["name"], recipe["definition"])
        resp = await v2_client.put(f"{BIRD}/effect", json={"type": saved["id"]})
        assert resp.status == 200, await resp.text()


@pytest.mark.parametrize("half", ["Input", "Output"])
async def test_the_documents_have_the_nodes(v2_client: Client, half: str) -> None:
    """What may be left out is not required, in a request and in an answer. A
    default would tell a client that an answer always has it."""
    document = await (await v2_client.get("/api/v2/openapi.json")).json()
    schemas = document["components"]["schemas"]
    definition = schemas[f"EffectDescription-{half}"]
    assert definition["required"] == ["version", "nodes", "output"]
    nodes = definition["properties"]["nodes"]["items"]
    assert nodes["discriminator"]["propertyName"] == "type"
    assert set(nodes["discriminator"]["mapping"]) == set(NODE_TYPES)
    assert schemas[f"EffectNode_waves-{half}"]["required"] == ["id", "type"]
    assert schemas[f"EffectNode_layer-{half}"]["required"] == ["id", "type", "inputs"]
    params = schemas[f"EffectNodeParams_waves-{half}"]
    assert "required" not in params
    dial, layer_inputs = schemas["Dial"], schemas["LayerInputs"]
    for part in (definition, params, dial, layer_inputs, schemas["FollowsSound"]):
        shown = part["properties"].values()
        assert not [property_ for property_ in shown if "default" in property_]
    number, *others = params["properties"]["width"]["anyOf"]
    assert (number["minimum"], number["maximum"]) == (0.02, 4)
    assert [kind["$ref"].rpartition("/")[2] for kind in others] == [
        "FollowsSound",
        "ByFormula",
    ]


def _pictures(*srcs: str) -> Json:
    """The second one is not drawn."""
    return {
        "version": 1,
        "nodes": [
            {"id": f"p{number}", "type": "picture", "params": {"image": src}}
            for number, src in enumerate(srcs)
        ],
        "output": "p0",
        "dials": [{"id": "logo", "node": "p0", "param": "image"}],
    }


async def test_an_effect_says_which_of_its_pictures_are_gone(
    v2_client: Client, tmp_path: Path
) -> None:
    core_of(v2_client).config_dir = str(tmp_path)
    assets = tmp_path / "assets"
    assets.mkdir()
    PilImage.new("RGB", (4, 4), "red").save(assets / "here.png")
    definition = _pictures("here.png", "gone.png", "builtin://skull.gif")
    saved = await _save(v2_client, "Logo", definition)
    where = f"{PATH}/{saved['id']}"
    assert saved["missing_pictures"] == ["gone.png"]

    (assets / "here.png").unlink()
    both = ["gone.png", "here.png"]
    assert (await (await v2_client.get(where)).json())["missing_pictures"] == both
    [listed] = await _own(v2_client)
    assert listed["missing_pictures"] == both
    body: Json = {"name": "Logo", "definition": _pictures("", "gone.png")}
    changed = await (await v2_client.put(where, json=body)).json()
    assert changed["missing_pictures"] == ["gone.png"]


def _effects_of_ledfx(*pictures: str) -> Json:
    """A layer for each picture, with a GIF player."""
    nodes: list[Json] = [
        {
            "id": f"p{index}",
            "type": "effect",
            "params": {
                "effect": {"type": "gifplayer", "config": {"image_location": src}}
            },
        }
        for index, src in enumerate(pictures)
    ]
    return {"version": 1, "nodes": nodes, "output": "p0"}


async def test_a_picture_that_an_effect_of_ledfx_lacks_is_named_too(
    v2_client: Client, tmp_path: Path
) -> None:
    core_of(v2_client).config_dir = str(tmp_path)
    web = "https://example.com/cat.gif"
    definition = _effects_of_ledfx("gone.gif", web, "builtin://skull.gif", "")
    saved = await _save(v2_client, "Cats", definition)
    assert saved["missing_pictures"] == ["gone.gif"]
    [listed] = await _own(v2_client)
    assert listed["missing_pictures"] == ["gone.gif"]
    body: Json = {"definition": definition}
    draft = await (await v2_client.post("/api/v2/effect-drafts", json=body)).json()
    assert draft["missing_pictures"] == ["gone.gif"]
    [draft] = await (await v2_client.get("/api/v2/effect-drafts")).json()
    assert draft["missing_pictures"] == ["gone.gif"]


async def test_a_picture_from_the_web_is_refused(
    v2_client: Client,
) -> None:
    """In a definition, and where a light sets its dial."""
    web = "https://example.com/a.png"
    body: Json = {"name": "Logo", "definition": _pictures(web)}
    resp = await v2_client.post(PATH, json=body)
    assert resp.status == 422
    [error] = (await resp.json())["errors"]
    assert error["loc"] == ["body", "definition", "nodes", 0, "params", "image"]
    assert error["type"] == "picture_from_the_web"

    saved = await _save(v2_client, "Logo", _pictures("builtin://skull.gif"))
    schema = await (await v2_client.get(f"{SCHEMAS}/{saved['id']}")).json()
    [logo] = [
        found
        for found in _settings_named("logo", schema)
        if found.get("x-ledfx-picture") is True
    ]
    assert "pattern" in logo
    effect: Json = {"type": saved["id"], "config": {"logo": web}}
    resp = await v2_client.put(f"{BIRD}/effect", json=effect)
    assert resp.status == 422
    [error] = (await resp.json())["errors"]
    assert error["loc"] == ["body", "config", "logo"]
    assert error["type"] == "picture_from_the_web"


def _settings_named(name: str, schema: object) -> Iterator[Json]:
    """Wherever in schema there is a setting with this name."""
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key == name and isinstance(value, dict):
                yield value
            yield from _settings_named(name, value)


async def test_a_text_that_differs_from_light_to_light(v2_client: Client) -> None:
    definition: Json = {
        "version": 1,
        "nodes": [{"id": "a", "type": "text", "params": {"text": "Hello"}}],
        "output": "a",
        "dials": [{"id": "text", "node": "a", "param": "text"}],
    }
    saved = await _save(v2_client, "Sign", definition)
    effect: Json = {"type": saved["id"], "config": {"text": "Good night"}}
    resp = await v2_client.put(f"{BIRD}/effect", json=effect)
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["effect"]["config"]["text"] == "Good night"

    effect["config"] = {"text": "Good\nnight"}
    resp = await v2_client.put(f"{BIRD}/effect", json=effect)
    assert resp.status == 422
    [error] = (await resp.json())["errors"]
    assert error["loc"] == ["body", "config", "text"]
    assert error["type"] == "one_line"
