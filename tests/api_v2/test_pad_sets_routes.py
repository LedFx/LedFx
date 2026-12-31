"""/api/v2/pad-sets over a real VenueManager and VirtualManager."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from aiohttp.test_utils import TestClient, TestServer

from ledfx.api.venues import VenuesEndpoint
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import Venue, VenueColorPads, VenuePad
from ledfx.events import Event, Resource, ResourceChangedEvent
from ledfx.ids import IdKind, is_id
from ledfx.venues import VenueManager, rainbow_pads
from tests.api_v2.virtuals_client import (
    BIRD,
    IDS,
    Client,
    V,
    core_of,
    expect_problem,
)
from tests.test_utilities.virtuals_core import (
    cfg,
    deliver_events,
    enter_safe_mode,
    running_core,
)
from tests.v1_golden.harness import build_app

A = "/api/v2/pad-sets"
STAGE_ID = "ven_stage00000"
BAR_ID = "ven_bar0000000"
NO_PAD_SET = "ven_gh0st00000"
STAGE = f"{A}/{STAGE_ID}"
ACTIVE_PAD = f"{STAGE}/active-pad"
GRADIENT = "linear-gradient(90deg, #00ff00 0%, #ff00ff 100%)"
RED = {"color": "#ff0000", "gradient": None}
CYAN = {"color": "#00feff", "gradient": None}


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """Two sets of pads: the stage with the virtual IDS.bird, the bar with IDS.mirror."""
    for core in running_core(monkeypatch, IDS):
        core.config.venues = {
            STAGE_ID: Venue(
                name="Stage",
                virtual_ids=[VirtualId(IDS.bird)],
                color_pads=rainbow_pads(1, 2),
            ),
            BAR_ID: Venue(
                name="The Bar",
                virtual_ids=[VirtualId(IDS.mirror)],
                color_pads=rainbow_pads(1, 1),
            ),
        }
        core.venues = VenueManager(core)
        yield core


async def get_pad_set(client: Client, path: str = STAGE) -> dict[str, object]:
    resp = await client.get(path)
    assert resp.status == 200, await resp.text()
    body: dict[str, object] = await resp.json()
    return body


async def color_override(client: Client, path: str = BIRD) -> object:
    return (await (await client.get(path)).json())["color_override"]


async def test_read(v2_client: Client) -> None:
    stage: dict[str, object] = {
        "id": STAGE_ID,
        "name": "Stage",
        "virtual_ids": [IDS.bird],
        "grid": {"rows": 1, "columns": 2, "pads": [RED, CYAN]},
        "active_pad_index": None,
        "pad_not_shown_on": [],
        "dmx_mapped": False,
        "dmx_paused": False,
    }
    assert await get_pad_set(v2_client) == stage
    listed = await (await v2_client.get(A)).json()
    assert [v["id"] for v in listed] == [STAGE_ID, BAR_ID]
    assert listed[0] == stage


async def test_create(v2_client: Client) -> None:
    resp = await v2_client.post(A, json={"name": "Main Hall"})
    assert resp.status == 201
    body = await resp.json()
    first_id = body["id"]
    assert is_id(IdKind.VENUE, body["id"])
    assert body["name"] == "Main Hall"
    assert (body["virtual_ids"], body["active_pad_index"]) == ([], None)
    assert len(body["grid"]["pads"]) == 16
    assert await get_pad_set(v2_client, resp.headers["Location"]) == body

    again = await v2_client.post(A, json={"name": "Side Hall", "rows": 2, "columns": 3})
    body = await again.json()
    assert is_id(IdKind.VENUE, body["id"]) and body["id"] != first_id
    assert len(body["grid"]["pads"]) == 6


@pytest.mark.parametrize("name", ["The Bar", " the bar "])
async def test_a_name_is_used_once(v2_client: Client, name: str) -> None:
    before = core_of(v2_client).config.model_dump()
    # The rest of the request is not done either.
    moves = {"name": name, "virtual_ids": [IDS.mirror], "move": True}
    for resp in (
        await v2_client.post(A, json=moves),
        await v2_client.patch(STAGE, json=moves),
    ):
        problem = await expect_problem(resp, 409, "conflict")
        assert problem["message"] == {
            "key": "pad_set_name_taken",
            "params": {"name": "The Bar"},
        }
        assert problem["in_use_by"] == {"kind": "pad_set", "id": BAR_ID}
    assert core_of(v2_client).config.model_dump() == before


async def test_pads_may_change_the_case_of_their_name(v2_client: Client) -> None:
    resp = await v2_client.patch(STAGE, json={"name": "STAGE"})
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["name"] == "STAGE"


async def test_two_stored_sets_with_one_name_can_be_mended(
    v2_client: Client,
) -> None:
    """v1 still makes them, and an older config can hold them."""
    core_of(v2_client).venues.update(BAR_ID, name="Stage")
    # Each can be changed, also by a client that sends the name back.
    for body in ({"dmx_paused": True}, {"name": "Stage", "dmx_paused": False}):
        resp = await v2_client.patch(STAGE, json=body)
        assert resp.status == 200, await resp.text()
    resp = await v2_client.patch(STAGE, json={"name": "Hall"})
    assert resp.status == 200, await resp.text()
    resp = await v2_client.patch(STAGE, json={"name": "Stage"})
    await expect_problem(resp, 409, "conflict")


@pytest.mark.parametrize(
    ("body", "loc"),
    [
        ({}, "name"),
        ({"name": ""}, "name"),
        ({"name": " "}, "name"),
        ({"name": "A", "rows": 0}, "rows"),
        ({"name": "A", "columns": 17}, "columns"),
        ({"name": "A", "rows": "2"}, "rows"),
        ({"name": "A", "id": "a"}, "id"),
        ({"name": "A", "move": "yes"}, "move"),
        ({"name": "A", "virtual_ids": ["a"] * 1025}, "virtual_ids"),
    ],
)
async def test_create_refuses_a_bad_body(
    v2_client: Client, body: dict[str, object], loc: str
) -> None:
    before = core_of(v2_client).config.model_dump()
    problem = await expect_problem(
        await v2_client.post(A, json=body), 422, "validation"
    )
    assert problem["errors"][0]["loc"] == ["body", loc]
    assert core_of(v2_client).config.model_dump() == before


async def test_patch_changes_only_what_is_sent(v2_client: Client) -> None:
    before = await get_pad_set(v2_client)
    resp = await v2_client.patch(STAGE, json={"name": "Hall"})
    assert resp.status == 200
    assert await resp.json() == {**before, "name": "Hall"}

    pads = [{"gradient": GRADIENT}, {"color": "blue", "gradient": None}]
    resp = await v2_client.patch(STAGE, json={"grid": {"pads": pads}})
    assert (await resp.json())["grid"] == {
        "rows": 1,
        "columns": 2,
        "pads": [
            {"color": None, "gradient": GRADIENT},
            {"color": "#0000ff", "gradient": None},
        ],
    }
    assert (await get_pad_set(v2_client))["name"] == "Hall"


async def test_two_clients_change_pads_without_undoing_each_other(
    v2_client: Client,
) -> None:
    """Neither has seen the other's change when it sends its own."""
    await v2_client.patch(STAGE, json={"grid": {"rows": 2}})
    before = await get_pad_set(v2_client)
    sent: list[list[dict[str, object]]] = [
        [{"pad_index": 3, "color": "blue"}, {"pad_index": 0, "gradient": GRADIENT}],
        [{"pad_index": 1, "color": "#000001"}],
    ]
    for changed_pads in sent:
        resp = await v2_client.patch(STAGE, json={"changed_pads": changed_pads})
        assert resp.status == 200, await resp.text()
        assert await resp.json() == await get_pad_set(v2_client)
    after = await get_pad_set(v2_client)
    third = rainbow_pads(2, 2).pads[2].color
    pads = [
        {"color": None, "gradient": GRADIENT},
        {"color": "#000001", "gradient": None},
        {"color": third, "gradient": None},
        {"color": "#0000ff", "gradient": None},
    ]
    assert after == {**before, "grid": {"rows": 2, "columns": 2, "pads": pads}}


async def test_pads_changed_in_one_request_are_told_as_one_change(
    v2_client: Client,
) -> None:
    told: list[Event] = []
    deliver_events(core_of(v2_client))
    core_of(v2_client).events.add_listener(told.append, Event.RESOURCE_CHANGED)
    change = [{"pad_index": 0, "color": "blue"}, {"pad_index": 1, "color": "green"}]
    resp = await v2_client.patch(STAGE, json={"changed_pads": change})
    assert resp.status == 200, await resp.text()
    assert [vars(event) for event in told] == [
        vars(ResourceChangedEvent(Resource.PAD_SET, STAGE_ID))
    ]


async def test_a_changed_pad_that_is_on_counts_from_its_next_press(
    v2_client: Client,
) -> None:
    await v2_client.put(ACTIVE_PAD, json={"pad_index": 0})
    change = {"name": "Hall", "changed_pads": [{"pad_index": 0, "color": "#0000ff"}]}
    resp = await v2_client.patch(STAGE, json=change)
    body = await resp.json()
    assert (body["name"], body["active_pad_index"]) == ("Hall", 0)
    assert await color_override(v2_client) == RED["color"]
    await v2_client.put(ACTIVE_PAD, json={"pad_index": 0})
    assert await color_override(v2_client) == "#0000ff"


async def test_no_changed_pads_change_nothing(v2_client: Client) -> None:
    before = await get_pad_set(v2_client)
    resp = await v2_client.patch(STAGE, json={"changed_pads": []})
    assert resp.status == 200, await resp.text()
    assert await resp.json() == before


async def test_pads_change_beside_a_stored_value_that_breaks_a_bound(
    v2_client: Client,
) -> None:
    core_of(v2_client).venues.update(STAGE_ID, name="a" * 200)
    change = {"changed_pads": [{"pad_index": 1, "color": "red"}]}
    resp = await v2_client.patch(STAGE, json=change)
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["grid"]["pads"] == [RED, RED]


async def test_a_new_size_keeps_the_pads_that_still_fit(v2_client: Client) -> None:
    async def pads_after(size: dict[str, int]) -> tuple[list[object], object]:
        resp = await v2_client.patch(STAGE, json={"grid": size})
        assert resp.status == 200, await resp.text()
        body = await resp.json()
        pads = [pad["color"] or pad["gradient"] for pad in body["grid"]["pads"]]
        return pads, body["active_pad_index"]

    await v2_client.patch(
        STAGE,
        json={
            "grid": {
                "rows": 2,
                "pads": [
                    {"color": "#000001"},
                    {"color": "#000002"},
                    {"color": "#000003"},
                    {"gradient": GRADIENT},
                ],
            }
        },
    )
    await v2_client.put(ACTIVE_PAD, json={"pad_index": 2})  # the second row's first
    new = [pad.color for pad in rainbow_pads(2, 3).pads]

    wider = ["#000001", "#000002", new[2], "#000003", GRADIENT, new[5]]
    assert await pads_after({"columns": 3}) == (wider, 3)
    assert await color_override(v2_client) == "#000003"

    assert await pads_after({"columns": 1}) == (["#000001", "#000003"], 1)

    # The pad that is on goes, and takes its color off the lights.
    assert await pads_after({"rows": 1}) == (["#000001"], None)
    assert await color_override(v2_client) is None


async def test_the_pads_read_can_be_sent_back(v2_client: Client) -> None:
    """Also the ones stored with both a color and a gradient, or neither."""
    core = core_of(v2_client)
    pads = [VenuePad(color="red", gradient=GRADIENT), VenuePad(), VenuePad(color="red")]
    core.config.venues[STAGE_ID] = Venue(
        name="Stage", color_pads=VenueColorPads(rows=3, cols=1, pads=pads)
    )
    shown = (await get_pad_set(v2_client))["grid"]
    assert shown == {
        "rows": 3,
        "columns": 1,
        "pads": [
            {"color": None, "gradient": GRADIENT},
            {"color": "#ffffff", "gradient": None},
            {"color": "red", "gradient": None},
        ],
    }
    resp = await v2_client.patch(STAGE, json={"grid": shown})
    assert resp.status == 200, await resp.text()


async def test_what_a_patch_leaves_alone_can_break_a_bound(v2_client: Client) -> None:
    core = core_of(v2_client)
    long_name = "a" * 200
    core.venues.update(STAGE_ID, name=long_name)
    resp = await v2_client.patch(STAGE, json={"virtual_ids": []})
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["name"] == long_name


@pytest.mark.parametrize(
    ("body", "loc"),
    [
        ({"name": ""}, ["name"]),
        ({"nosuch": 1}, ["nosuch"]),
        ({"grid": {"rows": 17}}, ["grid", "rows"]),
        ({"grid": {"rows": 2, "pads": [RED, CYAN]}}, ["grid", "pads"]),
        ({"grid": {"pads": [RED]}}, ["grid", "pads"]),
        ({"grid": {"pads": [RED, {}]}}, ["grid", "pads", 1]),
        (
            {"grid": {"pads": [{"color": "red", "gradient": GRADIENT}, RED]}},
            ["grid", "pads", 0],
        ),
        (
            {"grid": {"pads": [{"color": "nosuch"}, RED]}},
            ["grid", "pads", 0, "color"],
        ),
        (
            {"grid": {"pads": [{"gradient": "linear-gradient(90deg,)"}, RED]}},
            ["grid", "pads", 0, "gradient"],
        ),
        (
            {
                "grid": {
                    "pads": [
                        {"gradient": "linear-gradient(90deg, red -1e309%, blue 100%)"},
                        RED,
                    ]
                }
            },
            ["grid", "pads", 0, "gradient"],
        ),
        (
            {"grid": {"pads": [{"gradient": "red"}, RED]}},
            ["grid", "pads", 0, "gradient"],
        ),
        (
            {"changed_pads": [{"pad_index": 0, **CYAN}, {"pad_index": 2, **RED}]},
            ["changed_pads", 1, "pad_index"],
        ),
        (
            {"changed_pads": [{"pad_index": -1, **RED}]},
            ["changed_pads", 0, "pad_index"],
        ),
        ({"changed_pads": [RED]}, ["changed_pads", 0, "pad_index"]),
        ({"changed_pads": [{"pad_index": 0}]}, ["changed_pads", 0]),
        (
            {"changed_pads": [{"pad_index": 0, "color": "nosuch"}]},
            ["changed_pads", 0, "color"],
        ),
        (
            {"changed_pads": [{"pad_index": 0, **CYAN}, {"pad_index": 0, **RED}]},
            ["changed_pads", 1, "pad_index"],
        ),
        (
            {"grid": {}, "changed_pads": [{"pad_index": 0, **CYAN}]},
            ["changed_pads"],
        ),
        (
            {"grid": {"rows": 2}, "changed_pads": [{"pad_index": 0, **CYAN}]},
            ["changed_pads"],
        ),
    ],
)
async def test_a_refused_patch_changes_nothing(
    v2_client: Client, body: dict[str, object], loc: list[str | int]
) -> None:
    before = core_of(v2_client).config.model_dump()
    resp = await v2_client.patch(STAGE, json={"virtual_ids": [IDS.empty], **body})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", *loc]
    assert core_of(v2_client).config.model_dump() == before


async def test_the_virtuals_are_replaced_as_one_list(v2_client: Client) -> None:
    await v2_client.put(ACTIVE_PAD, json={"pad_index": 0})
    # Counts from the next press.
    blue = {"color": "#0000ff"}
    await v2_client.patch(STAGE, json={"grid": {"pads": [blue, blue]}})
    resp = await v2_client.patch(STAGE, json={"virtual_ids": [IDS.matrix, IDS.empty]})
    assert (await resp.json())["virtual_ids"] == [IDS.matrix, IDS.empty]
    assert await color_override(v2_client) is None
    assert await color_override(v2_client, f"{V}/{IDS.matrix}") == "#ff0000"
    await v2_client.put(ACTIVE_PAD, json={"pad_index": 0})
    assert await color_override(v2_client, f"{V}/{IDS.matrix}") == "#0000ff"


async def test_a_virtual_is_in_one_set(v2_client: Client) -> None:
    before = await get_pad_set(v2_client)
    resp = await v2_client.patch(
        STAGE, json={"name": "Hall", "virtual_ids": [IDS.empty, IDS.mirror]}
    )
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["message"] == {
        "key": "light_in_other_pad_set",
        "params": {"light": "Mirror", "pad_set": "The Bar"},
    }
    assert problem["in_use_by"] == {"kind": "pad_set", "id": BAR_ID}
    resp = await v2_client.patch(STAGE, json={"virtual_ids": [IDS.empty, "ghost"]})
    problem = await expect_problem(resp, 404, "not-found")
    assert problem["message"] == {"key": "light_not_found", "params": {"id": "ghost"}}
    assert await get_pad_set(v2_client) == before


async def test_a_patch_can_move_a_virtual_from_another_set(
    v2_client: Client,
) -> None:
    body = {"virtual_ids": [IDS.bird, IDS.mirror], "move": True}
    resp = await v2_client.patch(STAGE, json=body)
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["virtual_ids"] == [IDS.bird, IDS.mirror]
    assert (await get_pad_set(v2_client, f"{A}/{BAR_ID}"))["virtual_ids"] == []

    # Without move, or with it off, it stays where it is.
    for stays in (
        {"virtual_ids": [IDS.mirror]},
        {"virtual_ids": [IDS.mirror], "move": False},
    ):
        resp = await v2_client.patch(f"{A}/{BAR_ID}", json=stays)
        await expect_problem(resp, 409, "conflict")
    assert (await get_pad_set(v2_client))["virtual_ids"] == [IDS.bird, IDS.mirror]


async def test_a_move_works_beside_a_stored_value_that_breaks_a_bound(
    v2_client: Client,
) -> None:
    core_of(v2_client).venues.update(STAGE_ID, name="a" * 200)
    resp = await v2_client.patch(
        STAGE, json={"virtual_ids": [IDS.mirror], "move": True}
    )
    assert resp.status == 200, await resp.text()
    assert (await get_pad_set(v2_client, f"{A}/{BAR_ID}"))["virtual_ids"] == []


async def test_create_with_virtuals(v2_client: Client) -> None:
    body = {"name": "Hall", "virtual_ids": [IDS.matrix, IDS.mirror]}
    problem = await expect_problem(await v2_client.post(A, json=body), 409, "conflict")
    assert problem["in_use_by"] == {"kind": "pad_set", "id": BAR_ID}
    ghost = {**body, "virtual_ids": [IDS.matrix, "ghost"]}
    await expect_problem(await v2_client.post(A, json=ghost), 404, "not-found")
    listed = await (await v2_client.get(A)).json()
    assert [v["id"] for v in listed] == [STAGE_ID, BAR_ID]

    resp = await v2_client.post(A, json={**body, "move": True})
    assert resp.status == 201, await resp.text()
    assert (await resp.json())["virtual_ids"] == [IDS.matrix, IDS.mirror]
    assert (await get_pad_set(v2_client, f"{A}/{BAR_ID}"))["virtual_ids"] == []


async def test_press_and_clear(v2_client: Client) -> None:
    resp = await v2_client.put(ACTIVE_PAD, json={"pad_index": 1})
    assert resp.status == 200
    assert (await resp.json())["active_pad_index"] == 1
    assert (await get_pad_set(v2_client))["active_pad_index"] == 1
    assert (await get_pad_set(v2_client, f"{A}/{BAR_ID}"))["active_pad_index"] is None
    assert await color_override(v2_client) == "#00feff"
    assert await color_override(v2_client, f"{V}/{IDS.mirror}") is None

    for _ in range(2):
        assert (await v2_client.delete(ACTIVE_PAD)).status == 204
        assert (await get_pad_set(v2_client))["active_pad_index"] is None
        assert await color_override(v2_client) is None


async def test_a_pad_names_the_lights_that_do_not_show_it(v2_client: Client) -> None:
    core = core_of(v2_client)
    bird, matrix = VirtualId(IDS.bird), VirtualId(IDS.matrix)
    core.virtuals.set_effect(bird, "single_color", cfg({}))
    core.virtuals.set_active(bird, False)
    core.venues.update(STAGE_ID, virtual_ids=[bird, matrix])
    assert (await get_pad_set(v2_client))["pad_not_shown_on"] == []

    pressed = await (await v2_client.put(ACTIVE_PAD, json={"pad_index": 0})).json()
    off = [{"virtual_id": IDS.bird, "reason": "switched_off"}]
    assert pressed["pad_not_shown_on"] == off
    assert await get_pad_set(v2_client) == pressed

    # The other has no effect, and shows the pad: everything else says so as before.
    light = await (await v2_client.get(f"{V}/{IDS.matrix}")).json()
    assert light["color_override"] == "#ff0000"
    assert (light["active"], light["effect"]) == (False, None)

    core.virtuals.set_active(bird, True)
    assert (await get_pad_set(v2_client))["pad_not_shown_on"] == []


@pytest.mark.parametrize("pad_index", [2, -1, 256, "1", None])
async def test_a_pad_that_is_not_there(v2_client: Client, pad_index: object) -> None:
    resp = await v2_client.put(ACTIVE_PAD, json={"pad_index": pad_index})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "pad_index"]
    assert await color_override(v2_client) is None


async def test_a_refused_pad_says_how_many_there_are(v2_client: Client) -> None:
    resp = await v2_client.put(ACTIVE_PAD, json={"pad_index": 2})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["message"] == {
        "key": "pad_not_found",
        "params": {"name": "Stage", "count": 2},
    }
    one_pad = {"rows": 1, "columns": 1, "pads": [{"color": "red"}]}
    resp = await v2_client.patch(STAGE, json={"grid": one_pad})
    assert resp.status == 200, await resp.text()
    resp = await v2_client.put(ACTIVE_PAD, json={"pad_index": 1})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["message"]["params"]["count"] == 1


async def test_delete(v2_client: Client) -> None:
    await v2_client.put(ACTIVE_PAD, json={"pad_index": 0})
    assert (await v2_client.delete(STAGE)).status == 204
    assert await color_override(v2_client) is None
    await expect_problem(await v2_client.get(STAGE), 404, "not-found")


async def test_a_deleted_virtual_leaves_its_pads(v2_client: Client) -> None:
    assert (await v2_client.delete(BIRD)).status == 204
    assert (await get_pad_set(v2_client))["virtual_ids"] == []


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "", None),
        ("PATCH", "", {"name": "A"}),
        ("DELETE", "", None),
        ("PUT", "/active-pad", {"pad_index": 0}),
        ("DELETE", "/active-pad", None),
    ],
)
async def test_unknown_pads_are_a_404(
    v2_client: Client, method: str, path: str, body: dict[str, object] | None
) -> None:
    resp = await v2_client.request(method, f"{A}/{NO_PAD_SET}{path}", json=body)
    problem = await expect_problem(resp, 404, "not-found")
    assert problem["message"] == {
        "key": "pad_set_not_found",
        "params": {"id": NO_PAD_SET},
    }


async def test_safe_mode_refuses_changes_but_no_press(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    before = core.config.model_dump()
    enter_safe_mode(core)
    for method, path, body in (
        ("POST", A, {"name": "A"}),
        ("POST", A, {"name": "Stage"}),  # a taken name
        ("PATCH", STAGE, {"name": ""}),
        ("PATCH", f"{A}/{NO_PAD_SET}", {"name": "A"}),
        ("DELETE", STAGE, None),
    ):
        resp = await v2_client.request(method, path, json=body)
        await expect_problem(resp, 409, "safe-mode")
    assert core.config.model_dump() == before

    assert (await v2_client.put(ACTIVE_PAD, json={"pad_index": 0})).status == 200
    assert await color_override(v2_client) == "#ff0000"
    assert (await v2_client.delete(ACTIVE_PAD)).status == 204


async def test_v1_and_v2_show_the_same_pads(v2_client: Client) -> None:
    core = core_of(v2_client)
    async with TestClient(TestServer(build_app(core, (VenuesEndpoint,)))) as v1:
        in_v1 = (await (await v1.get("/api/venues")).json())["venues"]
    in_v2 = await (await v2_client.get(A)).json()
    assert [(v["id"], v["name"], v["virtual_ids"]) for v in in_v1] == [
        (v["id"], v["name"], v["virtual_ids"]) for v in in_v2
    ]
