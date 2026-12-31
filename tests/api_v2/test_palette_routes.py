"""/api/v2/colors and /api/v2/gradients over a real palette and VirtualManager."""

from collections.abc import Iterator
from typing import TypedDict
from unittest.mock import MagicMock

import pytest

from ledfx.color import (
    LEDFX_COLOR_IDS,
    LEDFX_COLORS,
    LEDFX_GRADIENT_IDS,
    LEDFX_GRADIENTS,
)
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import Preset, Scene
from ledfx.scenes import SceneManager
from tests.api_v2.virtuals_client import Client, core_of, expect_problem
from tests.test_utilities.palette import color_id, saved_colors, saved_gradients
from tests.test_utilities.virtuals_core import cfg, enter_safe_mode, running_core

COLORS = "/api/v2/colors"
GRADIENTS = "/api/v2/gradients"
DAWN = "linear-gradient(90deg, #ff0000 0%, #ffff00 100%)"
DUSK = "linear-gradient(90deg, #0000ff 0%, #800080 100%)"
MINE = color_id(0)
RED = LEDFX_COLOR_IDS["red"]

# Everything below is the same for both, so each test runs on each.
KINDS = pytest.mark.parametrize(
    ("path", "value", "other_value"),
    [(COLORS, "#010203", "#ffffff"), (GRADIENTS, DAWN, DUSK)],
)


class EntryJson(TypedDict):
    id: str
    name: str
    value: str
    builtin: bool


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


async def create(client: Client, path: str, name: str, value: str) -> EntryJson:
    resp = await client.post(path, json={"name": name, "value": value})
    assert resp.status == 201, await resp.text()
    entry: EntryJson = await resp.json()
    assert resp.headers["Location"] == f"{path}/{entry['id']}"
    return entry


@pytest.mark.parametrize(
    ("path", "built_in"), [(COLORS, LEDFX_COLORS), (GRADIENTS, LEDFX_GRADIENTS)]
)
async def test_the_list_has_the_built_ins(
    v2_client: Client, path: str, built_in: dict[str, str]
) -> None:
    listed: list[EntryJson] = await (await v2_client.get(path)).json()
    assert {entry["name"]: entry["value"] for entry in listed} == built_in
    assert all(entry["builtin"] for entry in listed)


@KINDS
async def test_an_entry_from_its_creation_to_its_end(
    v2_client: Client, path: str, value: str, other_value: str
) -> None:
    entry = await create(v2_client, path, " Mine ", value)
    where = f"{path}/{entry['id']}"
    expected = {"id": entry["id"], "name": "Mine", "value": value, "builtin": False}
    assert entry == expected
    assert await (await v2_client.get(where)).json() == expected
    assert (await (await v2_client.get(path)).json())[-1] == expected

    resp = await v2_client.patch(where, json={"value": other_value})
    assert await resp.json() == {**expected, "value": other_value}
    resp = await v2_client.patch(where, json={"name": "Ours"})
    assert await resp.json() == {**expected, "name": "Ours", "value": other_value}

    assert (await v2_client.delete(where)).status == 204
    await expect_problem(await v2_client.get(where), 404, "not-found")
    await expect_problem(await v2_client.patch(where, json={}), 404, "not-found")
    await expect_problem(await v2_client.delete(where), 404, "not-found")


@KINDS
@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"value": "nonsense"}, "value"),
        ({"name": ""}, "name"),
        ({"name": None}, "name"),
        ({"builtin": True}, "builtin"),
    ],
)
async def test_what_does_not_fit_is_refused(
    v2_client: Client,
    path: str,
    value: str,
    other_value: str,
    change: dict[str, object],
    field: str,
) -> None:
    entry = await create(v2_client, path, "Mine", value)
    body = {"name": "New", "value": other_value, **change}
    for resp in (
        await v2_client.post(path, json=body),
        await v2_client.patch(f"{path}/{entry['id']}", json=change),
    ):
        problem = await expect_problem(resp, 422, "validation")
        assert problem["errors"][0]["loc"] == ["body", field]


@KINDS
async def test_a_blank_name_is_refused(
    v2_client: Client, path: str, value: str, other_value: str
) -> None:
    resp = await v2_client.post(path, json={"name": "  ", "value": value})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "name"]


@KINDS
async def test_a_name_that_is_taken_is_a_conflict(
    v2_client: Client, path: str, value: str, other_value: str
) -> None:
    await create(v2_client, path, "Mine", value)
    other = await create(v2_client, path, "Other", value)
    for taken in ("mine", "GOLD" if path == COLORS else "rainbow"):
        resp = await v2_client.post(path, json={"name": taken, "value": value})
        await expect_problem(resp, 409, "conflict")
        resp = await v2_client.patch(f"{path}/{other['id']}", json={"name": taken})
        await expect_problem(resp, 409, "conflict")


async def test_a_color_is_answered_as_hex(v2_client: Client) -> None:
    assert (await create(v2_client, COLORS, "Mine", "teal"))["value"] == "#008080"


async def test_a_built_in_stays(v2_client: Client) -> None:
    resp = await v2_client.patch(f"{COLORS}/{RED}", json={"value": "#000000"})
    await expect_problem(resp, 409, "conflict")
    resp = await v2_client.delete(f"{COLORS}/{RED}")
    await expect_problem(resp, 409, "conflict")


async def test_an_entry_with_a_name_v2_would_refuse_can_be_changed(
    v2_client: Client,
) -> None:
    """v1 and old configs can have one, such as no name at all."""
    core = core_of(v2_client)
    core.config.user_colors.update(saved_colors({"": "#010203"}))
    resp = await v2_client.patch(f"{COLORS}/{MINE}", json={"value": "#ffffff"})
    assert resp.status == 200
    assert (await resp.json())["name"] == ""


async def test_an_entry_named_with_half_an_emoji_can_be_read_and_changed(
    v2_client: Client,
) -> None:
    """v1 can store one, and JSON allows it."""
    name = "Sea \ud83d"
    core_of(v2_client).config.user_colors.update(saved_colors({name: "#010203"}))
    [shown] = [e for e in await (await v2_client.get(COLORS)).json() if e["id"] == MINE]
    assert shown["name"] == name
    resp = await v2_client.patch(f"{COLORS}/{MINE}", json={"value": "#ffffff"})
    assert resp.status == 200, await resp.text()
    assert await resp.json() == {**shown, "value": "#ffffff"}


async def test_an_entry_in_use(v2_client: Client) -> None:
    core = core_of(v2_client)
    core.config.user_gradients.update(saved_gradients({"Dawn": DAWN}))
    (dawn,) = core.config.user_gradients
    bird = core.virtuals.set_effect(
        VirtualId("dj bird"), "gradient", cfg({"gradient": dawn})
    )
    resp = await v2_client.delete(f"{GRADIENTS}/{dawn}")
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["message"] == {
        "key": "gradient_in_use",
        "params": {"name": "Dawn", "users": '"dj bird"'},
    }
    assert problem["in_use_by"] == {"kind": "virtual", "id": "dj bird"}
    await v2_client.patch(f"{GRADIENTS}/{dawn}", json={"value": DUSK})
    assert bird.active_effect.config.gradient == DUSK


async def test_an_entry_in_a_preset_names_the_preset(v2_client: Client) -> None:
    config = core_of(v2_client).config
    config.user_gradients.update(saved_gradients({"Dawn": DAWN}))
    (dawn,) = config.user_gradients
    soft = Preset(name="Soft", config={"gradient": dawn})
    config.user_presets["gradient"] = {"prs_soft": soft}
    resp = await v2_client.delete(f"{GRADIENTS}/{dawn}")
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["in_use_by"] == {"kind": "preset", "id": "prs_soft"}


async def test_what_uses_an_entry(v2_client: Client) -> None:
    core = core_of(v2_client)
    core.scenes = SceneManager(core)
    core.config.user_gradients.update(saved_gradients({"Dawn": DAWN, "Dusk": DUSK}))
    dawn, dusk = core.config.user_gradients
    linked = {"gradient": dawn}
    for scene_id, gradient in (("evening", dawn), ("copied", DAWN), ("night", dusk)):
        effect = {"type": "gradient", "config": {"gradient": gradient}}
        core.config.scenes[scene_id] = Scene.model_validate(
            {"name": f"The {scene_id}", "virtuals": {"dj bird": effect}}
        )
    # Two types can each have a preset with the same id.
    core.config.user_presets.update(
        {
            "gradient": {
                "soft": Preset(name="Soft", config=linked),
                "copied": Preset(name="Copied", config={"gradient": DAWN}),
            },
            "melt": {"soft": Preset(name="Soft too", config=linked)},
        }
    )
    core.virtuals.set_effect(VirtualId("mirror"), "gradient", cfg(linked))
    shown = {
        path: await (await v2_client.get(f"{path}/usage")).json()
        for path in (f"{GRADIENTS}/{dawn}", f"{COLORS}/{RED}")
    }
    assert shown == {
        f"{GRADIENTS}/{dawn}": {
            "virtual_ids": ["mirror"],
            "scene_ids": ["evening"],
            "presets": [
                {"effect_id": "gradient", "preset_id": "soft", "name": "Soft"},
                {"effect_id": "melt", "preset_id": "soft", "name": "Soft too"},
            ],
            "effect_ids": [],
            "playlist_ids": [],
        },
        # A built-in that nothing uses.
        f"{COLORS}/{RED}": {
            "virtual_ids": [],
            "scene_ids": [],
            "presets": [],
            "effect_ids": [],
            "playlist_ids": [],
        },
    }
    problem = await expect_problem(
        await v2_client.delete(f"{GRADIENTS}/{dawn}"), 409, "conflict"
    )
    assert problem["message"]["params"] == {
        "name": "Dawn",
        "users": '"Mirror", "The evening", "Soft", "Soft too"',
    }


async def test_a_built_in_has_users_too(v2_client: Client) -> None:
    rainbow = LEDFX_GRADIENT_IDS["Rainbow"]
    core_of(v2_client).virtuals.set_effect(
        VirtualId("dj bird"), "gradient", cfg({"gradient": rainbow})
    )
    usage = await (await v2_client.get(f"{GRADIENTS}/{rainbow}/usage")).json()
    assert usage["virtual_ids"] == ["dj bird"]


@pytest.mark.parametrize("path", [COLORS, GRADIENTS])
async def test_the_usage_of_nothing_is_not_found(v2_client: Client, path: str) -> None:
    await expect_problem(await v2_client.get(f"{path}/gone/usage"), 404, "not-found")


@KINDS
async def test_safe_mode_refuses_changes_but_serves_reads(
    v2_client: Client, path: str, value: str, other_value: str
) -> None:
    entry = await create(v2_client, path, "Mine", value)
    where = f"{path}/{entry['id']}"
    enter_safe_mode(core_of(v2_client))
    for resp in (
        await v2_client.post(path, json={"name": "New", "value": value}),
        await v2_client.patch(where, json={"value": other_value}),
        await v2_client.delete(where),
    ):
        await expect_problem(resp, 409, "safe-mode")
    assert (await v2_client.get(where)).status == 200


@pytest.mark.parametrize(
    "value",
    [
        "linear-gradient(90deg, )",
        "linear-gradient(90deg, #ff0000 nan%, #0000ff 100%)",
        "linear-gradient(90deg, #ff0000 0%, #0000ff inf%)",
    ],
    ids=["no color", "nan", "infinity"],
)
async def test_a_gradient_that_cannot_be_drawn_is_refused(
    v2_client: Client, value: str
) -> None:
    entry = await create(v2_client, GRADIENTS, "Mine", DAWN)
    for resp in (
        await v2_client.post(GRADIENTS, json={"name": "New", "value": value}),
        await v2_client.patch(f"{GRADIENTS}/{entry['id']}", json={"value": value}),
    ):
        problem = await expect_problem(resp, 422, "validation")
        assert problem["errors"][0]["loc"] == ["body", "value"]
