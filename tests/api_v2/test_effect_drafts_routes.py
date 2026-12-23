"""/api/v2/effect-drafts: an effect that is made while a light shows it."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import TypedDict
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualIdStr
from tests.api_v2.virtuals_client import (
    BIRD,
    IDS,
    NO_VIRTUAL,
    Client,
    core_of,
    expect_problem,
    told,
)
from tests.test_utilities.virtuals_core import cfg, enter_safe_mode, running_core

Json = dict[str, object]
PATH = "/api/v2/effect-drafts"
BIRDS_SHAPE = {"pixel_count": 50, "rows": 1}
DEFINITIONS = "/api/v2/effects"
GONE = "drf_0000000000"


class ProblemOfDraftJson(TypedDict):
    node: str | None
    loc: list[str | int]
    msg: str


class DraftJson(TypedDict):
    id: str
    name: str | None
    effect_id: str | None
    definition: Json
    revision: int
    running_revision: int
    problem: ProblemOfDraftJson | None
    missing_pictures: list[str]
    slowed: str | None
    virtual_id: str | None
    light_lost: str | None
    shape: dict[str, int] | None
    duration_s: float
    sound: str


@pytest.fixture
async def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    for core in running_core(monkeypatch, IDS):
        core.loop = asyncio.get_running_loop()
        yield core
        for draft in core.drafts.all():
            core.drafts.end(draft.id)


def _solid(color: str = "#ff0000") -> Json:
    return {
        "version": 1,
        "nodes": [{"id": "a", "type": "solid", "params": {"color": color}}],
        "output": "a",
    }


async def _start(client: Client, **body: object) -> DraftJson:
    resp = await client.post(
        PATH, json={"definition": _solid(), "virtual_id": IDS.bird, **body}
    )
    assert resp.status == 201, await resp.text()
    draft: DraftJson = await resp.json()
    assert resp.headers["Location"] == f"{PATH}/{draft['id']}"
    return draft


async def _get(client: Client, draft: DraftJson) -> DraftJson:
    shown: DraftJson = await (await client.get(f"{PATH}/{draft['id']}")).json()
    return shown


async def test_a_draft_from_its_first_definition_to_its_end(
    v2_client: Client,
) -> None:
    draft = await _start(v2_client, duration_s=180)
    where = f"{PATH}/{draft['id']}"
    expected: Json = {
        "id": draft["id"],
        "name": None,
        "effect_id": None,
        "definition": _solid(),
        "revision": 1,
        "running_revision": 1,
        "problem": None,
        "missing_pictures": [],
        "slowed": None,
        "virtual_id": IDS.bird,
        "light_lost": None,
        "shape": {"pixel_count": 50, "rows": 1},
        "duration_s": 180,
        "sound": "live",
    }
    assert draft == expected
    assert await _get(v2_client, draft) == expected
    assert await (await v2_client.get(PATH)).json() == [expected]

    changes: list[Json] = [
        {},
        {"sound": "live"},
        {"definition": _solid("#0000ff"), "name": "Mine"},
    ]
    for change in changes:
        resp = await v2_client.patch(where, json=change)
        assert resp.status == 200, await resp.text()
        revision = 2 if "definition" in change else 1
        assert await resp.json() == {
            **expected,
            **change,
            "revision": revision,
            "running_revision": revision,
        }

    resp = await v2_client.patch(where, json={"virtual_id": IDS.matrix})
    assert (await resp.json())["virtual_id"] == IDS.matrix
    assert (await v2_client.delete(where)).status == 204
    renewal: Json = {}
    for gone in (
        await v2_client.get(where),
        await v2_client.patch(where, json=renewal),
        await v2_client.delete(where),
        await v2_client.patch(where, json={"virtual_id": None}),
        await v2_client.post(f"{where}/save", json={"name": "Mine"}),
    ):
        await expect_problem(gone, 404, "not-found")
    # Renewing it is no news.
    assert [notice for notice in told(v2_client) if notice[0] == "effect_draft"] == [
        ("effect_draft", draft["id"], change)
        for change in ("changed", "changed", "changed", "removed")
    ]


async def test_the_light_names_the_draft_and_is_else_as_before(
    v2_client: Client,
) -> None:
    core_of(v2_client).virtuals.set_effect(VirtualIdStr(IDS.bird), "rainbow", cfg({}))
    before = await (await v2_client.get(BIRD)).json()
    assert before["draft"] is None
    draft = await _start(v2_client, name="Mine")
    shown = await (await v2_client.get(BIRD)).json()
    assert shown == {**before, "draft": {"id": draft["id"], "name": "Mine"}}
    await v2_client.delete(f"{PATH}/{draft['id']}")
    assert await (await v2_client.get(BIRD)).json() == before


async def test_a_person_who_operates_the_light_gets_it(v2_client: Client) -> None:
    draft = await _start(v2_client)
    resp = await v2_client.put(f"{BIRD}/effect", json={"type": "rainbow"})
    assert resp.status == 200, await resp.text()
    shown = await _get(v2_client, draft)
    assert (shown["virtual_id"], shown["light_lost"]) == (None, "effect")


async def test_a_refused_definition_changes_nothing(v2_client: Client) -> None:
    draft = await _start(v2_client)
    broken = _solid()
    broken["nodes"] = [{"id": "a", "type": "solid", "params": {"brightness": 7}}]
    for resp in (
        await v2_client.post(PATH, json={"definition": broken}),
        await v2_client.patch(f"{PATH}/{draft['id']}", json={"definition": broken}),
    ):
        problem = await expect_problem(resp, 422, "validation")
        assert [error["loc"] for error in problem["errors"]] == [
            ["body", "definition", "nodes", 0, "params", "brightness"]
        ]
    assert await (await v2_client.get(PATH)).json() == [draft]


async def test_what_fails_while_it_is_drawn_is_named_as_an_error_is(
    v2_client: Client,
) -> None:
    draft = await _start(v2_client)
    core = core_of(v2_client)
    effect = core.drafts.get_or_raise(draft["id"]).effect
    effect.running.on = MagicMock(side_effect=ValueError("broken"))
    with effect.lock:
        effect.render()
    shown = await _get(v2_client, draft)
    assert shown["problem"] == {
        "node": None,
        "loc": ["body", "definition"],
        "msg": "LedFx could not draw this effect. The log has the details.",
        "message": {"key": "effect_not_drawn", "params": {}},
    }


@pytest.mark.parametrize(
    "body",
    [
        {"virtual_id": IDS.matrix},
        {"definition": _solid(), "duration_s": 4},
        {"definition": _solid(), "duration_s": 301},
        {"definition": _solid(), "effect_id": "rainbow"},
        {"definition": _solid(), "color": "#ff0000"},
    ],
)
async def test_a_body_that_does_not_fit(v2_client: Client, body: Json) -> None:
    await expect_problem(await v2_client.post(PATH, json=body), 422, "validation")


async def test_a_draft_says_which_of_its_pictures_are_gone(
    v2_client: Client, tmp_path: Path
) -> None:
    core_of(v2_client).config_dir = str(tmp_path)
    node: Json = {"id": "a", "type": "picture", "params": {"image": "gone.png"}}
    definition: Json = {"version": 1, "nodes": [node], "output": "a"}
    draft = await _start(v2_client, definition=definition)
    assert draft["missing_pictures"] == ["gone.png"]
    assert draft["problem"] is None
    [listed] = await (await v2_client.get(PATH)).json()
    assert listed["missing_pictures"] == ["gone.png"]
    where = f"{PATH}/{draft['id']}"
    resp = await v2_client.patch(where, json={"definition": _solid()})
    assert (await resp.json())["missing_pictures"] == []


async def test_a_light_that_can_not_show_it(v2_client: Client) -> None:
    for virtual_id, status, problem in (
        (IDS.empty, 409, "conflict"),
        (NO_VIRTUAL, 404, "not-found"),
    ):
        body: Json = {"definition": _solid(), "virtual_id": virtual_id}
        await expect_problem(await v2_client.post(PATH, json=body), status, problem)


async def test_saving_answers_with_the_saved_effect(v2_client: Client) -> None:
    draft = await _start(v2_client)
    resp = await v2_client.post(f"{PATH}/{draft['id']}/save", json={"name": "Mine"})
    assert resp.status == 200, await resp.text()
    saved = await resp.json()
    definition: Json = {
        "id": saved["id"],
        "name": "Mine",
        "builtin": False,
        "definition": _solid(),
        "available": True,
        "missing_pictures": [],
    }
    assert saved == {**definition, "adjusted": []}
    listed: list[Json] = await (await v2_client.get(DEFINITIONS)).json()
    assert [effect for effect in listed if not effect["builtin"]] == [definition]
    light = await (await v2_client.get(BIRD)).json()
    assert light["effect"]["type"] == saved["id"]
    assert (light["active"], light["draft"]) == (True, None)

    draft = await _start(v2_client, definition=_solid("#0000ff"), effect_id=saved["id"])
    resp = await v2_client.post(
        f"{PATH}/{draft['id']}/save", json={"effect_id": saved["id"]}
    )
    changed: Json = {**definition, "definition": _solid("#0000ff"), "adjusted": []}
    assert await resp.json() == changed


async def test_a_name_that_is_taken_leaves_the_draft(v2_client: Client) -> None:
    draft = await _start(v2_client)
    save = f"{PATH}/{draft['id']}/save"
    await expect_problem(
        await v2_client.post(save, json={"name": "Rainbow"}), 409, "conflict"
    )
    nothing: Json = {}
    problem = await expect_problem(
        await v2_client.post(save, json=nothing), 422, "validation"
    )
    assert [error["loc"] for error in problem["errors"]] == [["body", "name"]]
    assert await _get(v2_client, draft) == draft


async def test_safe_mode_shows_drafts_and_saves_none(v2_client: Client) -> None:
    enter_safe_mode(core_of(v2_client))
    draft = await _start(v2_client)
    save = f"{PATH}/{draft['id']}/save"
    await expect_problem(
        await v2_client.post(save, json={"name": "Mine"}), 409, "safe-mode"
    )
    await expect_problem(await v2_client.get(f"{PATH}/{GONE}"), 404, "not-found")


async def test_a_draft_that_hears_a_made_up_sound(v2_client: Client) -> None:
    draft = await _start(v2_client, sound="test")
    assert draft["sound"] == "test"
    where = f"{PATH}/{draft['id']}"
    for sound in ("live", "test"):
        resp = await v2_client.patch(where, json={"sound": sound})
        assert (await resp.json())["sound"] == sound
    kept: DraftJson = await (await v2_client.patch(where, json={})).json()
    assert kept["sound"] == "test"
    resp = await v2_client.patch(where, json={"sound": "techno"})
    [error] = (await expect_problem(resp, 422, "validation"))["errors"]
    assert error["loc"] == ["body", "sound"]


async def test_a_draft_without_a_light_has_a_shape(v2_client: Client) -> None:
    shape = {"pixel_count": 256, "rows": 16}
    draft = await _start(v2_client, virtual_id=None, shape=shape)
    assert (draft["virtual_id"], draft["shape"]) == (None, shape)
    where = f"{PATH}/{draft['id']}"
    other = {"pixel_count": 30, "rows": 1}
    changed = await (await v2_client.patch(where, json={"shape": other})).json()
    assert changed == {**draft, "shape": other}

    resp = await v2_client.patch(where, json={"virtual_id": IDS.bird})
    assert (await resp.json())["shape"] == BIRDS_SHAPE
    resp = await v2_client.patch(where, json={"virtual_id": None})
    assert (await resp.json())["shape"] == other


async def test_a_draft_without_a_shape_of_its_own_keeps_that_of_its_light(
    v2_client: Client,
) -> None:
    strip = {"pixel_count": 30, "rows": 1}
    draft = await _start(v2_client, virtual_id=None, shape=strip)
    shapes = []
    changes: list[Json] = [
        {"shape": None},
        {"virtual_id": IDS.bird},
        {"virtual_id": None},
    ]
    for change in changes:
        resp = await v2_client.patch(f"{PATH}/{draft['id']}", json=change)
        shapes.append((await resp.json())["shape"])
    assert shapes == [strip, BIRDS_SHAPE, BIRDS_SHAPE]


async def test_a_draft_that_never_had_a_light_has_no_shape(v2_client: Client) -> None:
    assert (await _start(v2_client, virtual_id=None))["shape"] is None


@pytest.mark.parametrize(
    ("shape", "field"),
    [
        ({"pixel_count": 0, "rows": 1}, "pixel_count"),
        ({"pixel_count": 1_000_001, "rows": 1}, "pixel_count"),
        ({"pixel_count": 10, "rows": 0}, "rows"),
        ({"pixel_count": 10_000, "rows": 4097}, "rows"),
        ({"pixel_count": 10, "rows": 11}, "rows"),
    ],
)
async def test_a_shape_has_the_bounds_of_a_light(
    v2_client: Client, shape: dict[str, int], field: str
) -> None:
    body: Json = {"definition": _solid(), "shape": shape}
    problem = await expect_problem(
        await v2_client.post(PATH, json=body), 422, "validation"
    )
    assert [error["loc"] for error in problem["errors"]] == [["body", "shape", field]]


async def test_a_shape_that_takes_too_long_later_is_told(
    v2_client: Client, v2_ledfx: MagicMock
) -> None:
    draft = await _start(
        v2_client, virtual_id=None, shape={"pixel_count": 9, "rows": 3}
    )
    known = v2_ledfx.drafts.get_or_raise(draft["id"])
    v2_ledfx.drafts._stop_on_screen(known.id, known.effect)
    assert await _get(v2_client, draft) == {
        **draft,
        "problem": {
            "node": None,
            "loc": ["body", "shape"],
            "msg": "This effect takes too long to draw at this size",
            "message": {"key": "effect_too_slow_at_size", "params": {}},
        },
    }


async def test_a_field_that_is_left_out_stays(v2_client: Client) -> None:
    """Null is a value of its own: no name, and no light."""
    draft = await _start(v2_client, name="Mine")
    where = f"{PATH}/{draft['id']}"
    changes: list[Json] = [
        {"definition": _solid("#0000ff")},
        {"name": None},
        {"virtual_id": None},
        {"virtual_id": IDS.bird, "duration_s": 9},
    ]
    expected: Json = {**draft, "revision": 2, "running_revision": 2}
    for change in changes:
        resp = await v2_client.patch(where, json=change)
        assert resp.status == 200, await resp.text()
        expected |= change
        assert await resp.json() == expected


@pytest.mark.parametrize("field", ["definition", "duration_s", "sound"])
async def test_what_every_draft_has_can_not_be_null(
    v2_client: Client, field: str
) -> None:
    where = f"{PATH}/{(await _start(v2_client))['id']}"
    resp = await v2_client.patch(where, json={field: None})
    problem = await expect_problem(resp, 422, "validation")
    assert [error["loc"] for error in problem["errors"]] == [["body", field]]


async def test_a_definition_is_taken_whole(v2_client: Client) -> None:
    """Nothing of the one before is left in it."""
    dial = {"id": "tint", "node": "a", "param": "color"}
    draft = await _start(v2_client, definition={**_solid(), "dials": [dial]})
    where = f"{PATH}/{draft['id']}"
    resp = await v2_client.patch(where, json={"definition": _solid("#0000ff")})
    assert (await resp.json())["definition"] == _solid("#0000ff")
    without_output = {"version": 1, "nodes": _solid()["nodes"]}
    resp = await v2_client.patch(where, json={"definition": without_output})
    problem = await expect_problem(resp, 422, "validation")
    assert [e["loc"] for e in problem["errors"]] == [["body", "definition", "output"]]


async def test_a_light_that_can_not_show_it_changes_nothing(
    v2_client: Client,
) -> None:
    draft = await _start(v2_client)
    where = f"{PATH}/{draft['id']}"
    body = {"definition": _solid("#0000ff"), "name": "Mine"}
    for virtual_id, status, kind in (
        (NO_VIRTUAL, 404, "not-found"),
        (IDS.empty, 409, "conflict"),
    ):
        resp = await v2_client.patch(where, json={**body, "virtual_id": virtual_id})
        await expect_problem(resp, status, kind)
        assert await _get(v2_client, draft) == draft
