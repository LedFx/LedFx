"""/api/v2/venues over a real VenueManager and VirtualManager."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from aiohttp.test_utils import TestClient, TestServer

from ledfx.api.venues import VenuesEndpoint
from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import Venue, VenueColorPads, VenuePad
from ledfx.venues import VenueManager
from tests.api_v2.virtuals_client import BIRD, Client, V, core_of, expect_problem
from tests.test_utilities.virtuals_core import enter_safe_mode, running_core
from tests.v1_golden.harness import build_app

A = "/api/v2/venues"
STAGE = f"{A}/stage"
OVERRIDE = f"{STAGE}/override"
GRADIENT = "linear-gradient(90deg, #00ff00 0%, #ff00ff 100%)"
RED = {"color": "#ff0000", "gradient": None}
CYAN = {"color": "#00feff", "gradient": None}


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """Two venues: "stage" with the virtual "dj bird", and "bar" with "mirror"."""
    for core in running_core(monkeypatch):
        core.venues = VenueManager(core)
        core.venues.create("Stage", rows=1, cols=2)
        core.venues.add_virtual("stage", VirtualIdStr("dj bird"))
        core.venues.create("The Bar", rows=1, cols=1)
        core.venues.add_virtual("the-bar", VirtualIdStr("mirror"))
        yield core


async def venue(client: Client, path: str = STAGE) -> dict[str, object]:
    resp = await client.get(path)
    assert resp.status == 200, await resp.text()
    body: dict[str, object] = await resp.json()
    return body


async def color_override(client: Client, path: str = BIRD) -> object:
    return (await (await client.get(path)).json())["color_override"]


async def test_read(v2_client: Client) -> None:
    stage = {
        "id": "stage",
        "name": "Stage",
        "virtual_ids": ["dj bird"],
        "color_pads": {"rows": 1, "cols": 2, "pads": [RED, CYAN]},
        "active_pad": None,
        "dmx_mapped": False,
        "dmx_paused": False,
    }
    assert await venue(v2_client) == stage
    listed = await (await v2_client.get(A)).json()
    assert [v["id"] for v in listed] == ["stage", "the-bar"]
    assert listed[0] == stage


async def test_create(v2_client: Client) -> None:
    resp = await v2_client.post(A, json={"name": "Main Hall"})
    assert resp.status == 201
    body = await resp.json()
    assert (body["id"], body["name"]) == ("main-hall", "Main Hall")
    assert (body["virtual_ids"], body["active_pad"]) == ([], None)
    assert len(body["color_pads"]["pads"]) == 16
    assert await venue(v2_client, resp.headers["Location"]) == body

    again = await v2_client.post(A, json={"name": "Main Hall", "rows": 2, "cols": 3})
    body = await again.json()
    assert body["id"] == "main-hall-1"
    assert len(body["color_pads"]["pads"]) == 6


@pytest.mark.parametrize(
    ("body", "loc"),
    [
        ({}, "name"),
        ({"name": ""}, "name"),
        ({"name": " "}, "name"),
        ({"name": "A", "rows": 0}, "rows"),
        ({"name": "A", "cols": 17}, "cols"),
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
    before = await venue(v2_client)
    resp = await v2_client.patch(STAGE, json={"name": "Hall"})
    assert resp.status == 200
    assert await resp.json() == {**before, "name": "Hall"}

    pads = [{"gradient": GRADIENT}, {"color": "blue", "gradient": None}]
    resp = await v2_client.patch(STAGE, json={"color_pads": {"pads": pads}})
    assert (await resp.json())["color_pads"] == {
        "rows": 1,
        "cols": 2,
        "pads": [
            {"color": None, "gradient": GRADIENT},
            {"color": "#0000ff", "gradient": None},
        ],
    }
    assert (await venue(v2_client))["name"] == "Hall"


async def test_the_pads_read_can_be_sent_back(v2_client: Client) -> None:
    """Also the ones stored with both a colour and a gradient, or neither."""
    core = core_of(v2_client)
    pads = [VenuePad(color="red", gradient=GRADIENT), VenuePad(), VenuePad(color="red")]
    core.config.venues["stage"] = Venue(
        name="Stage", color_pads=VenueColorPads(rows=3, cols=1, pads=pads)
    )
    shown = (await venue(v2_client))["color_pads"]
    assert shown == {
        "rows": 3,
        "cols": 1,
        "pads": [
            {"color": None, "gradient": GRADIENT},
            {"color": "#ffffff", "gradient": None},
            {"color": "red", "gradient": None},
        ],
    }
    resp = await v2_client.patch(STAGE, json={"color_pads": shown})
    assert resp.status == 200, await resp.text()


async def test_what_a_patch_leaves_alone_can_break_a_bound(v2_client: Client) -> None:
    core = core_of(v2_client)
    long_name = "a" * 200
    core.venues.update("stage", name=long_name)
    resp = await v2_client.patch(STAGE, json={"virtual_ids": []})
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["name"] == long_name


@pytest.mark.parametrize(
    ("body", "loc"),
    [
        ({"name": ""}, ["name"]),
        ({"nosuch": 1}, ["nosuch"]),
        ({"color_pads": {"rows": 17}}, ["color_pads", "rows"]),
        # New rows alone leave the old number of pads.
        ({"color_pads": {"rows": 2}}, ["color_pads", "pads"]),
        ({"color_pads": {"pads": [RED]}}, ["color_pads", "pads"]),
        ({"color_pads": {"pads": [RED, {}]}}, ["color_pads", "pads", 1]),
        (
            {"color_pads": {"pads": [{"color": "red", "gradient": GRADIENT}, RED]}},
            ["color_pads", "pads", 0],
        ),
        (
            {"color_pads": {"pads": [{"color": "nosuch"}, RED]}},
            ["color_pads", "pads", 0, "color"],
        ),
        (
            {"color_pads": {"pads": [{"gradient": "linear-gradient(90deg,)"}, RED]}},
            ["color_pads", "pads", 0, "gradient"],
        ),
        (
            {
                "color_pads": {
                    "pads": [
                        {"gradient": "linear-gradient(90deg, red -1e309%, blue 100%)"},
                        RED,
                    ]
                }
            },
            ["color_pads", "pads", 0, "gradient"],
        ),
        (
            {"color_pads": {"pads": [{"gradient": "red"}, RED]}},
            ["color_pads", "pads", 0, "gradient"],
        ),
    ],
)
async def test_a_refused_patch_changes_nothing(
    v2_client: Client, body: dict[str, object], loc: list[str | int]
) -> None:
    before = core_of(v2_client).config.model_dump()
    resp = await v2_client.patch(STAGE, json={"virtual_ids": ["empty"], **body})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", *loc]
    assert core_of(v2_client).config.model_dump() == before


async def test_the_virtuals_are_replaced_as_one_list(v2_client: Client) -> None:
    await v2_client.put(OVERRIDE, json={"pad_index": 0})
    # Counts from the next press.
    blue = {"color": "#0000ff"}
    await v2_client.patch(STAGE, json={"color_pads": {"pads": [blue, blue]}})
    resp = await v2_client.patch(STAGE, json={"virtual_ids": ["matrix", "empty"]})
    assert (await resp.json())["virtual_ids"] == ["matrix", "empty"]
    assert await color_override(v2_client) is None
    assert await color_override(v2_client, f"{V}/matrix") == "#ff0000"
    await v2_client.put(OVERRIDE, json={"pad_index": 0})
    assert await color_override(v2_client, f"{V}/matrix") == "#0000ff"


async def test_a_virtual_is_in_one_venue(v2_client: Client) -> None:
    before = await venue(v2_client)
    resp = await v2_client.patch(
        STAGE, json={"name": "Hall", "virtual_ids": ["empty", "mirror"]}
    )
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["detail"] == "Virtual 'mirror' is already in the venue 'The Bar'"
    assert problem["in_use_by"] == {"kind": "venue", "id": "the-bar"}
    resp = await v2_client.patch(STAGE, json={"virtual_ids": ["empty", "ghost"]})
    problem = await expect_problem(resp, 404, "not-found")
    assert problem["detail"] == "Virtual 'ghost' not found"
    assert await venue(v2_client) == before


async def test_a_patch_can_move_a_virtual_from_another_venue(
    v2_client: Client,
) -> None:
    body = {"virtual_ids": ["dj bird", "mirror"], "move": True}
    resp = await v2_client.patch(STAGE, json=body)
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["virtual_ids"] == ["dj bird", "mirror"]
    assert (await venue(v2_client, f"{A}/the-bar"))["virtual_ids"] == []

    # Without move, or with it off, it stays where it is.
    for stays in (
        {"virtual_ids": ["mirror"]},
        {"virtual_ids": ["mirror"], "move": False},
    ):
        resp = await v2_client.patch(f"{A}/the-bar", json=stays)
        await expect_problem(resp, 409, "conflict")
    assert (await venue(v2_client))["virtual_ids"] == ["dj bird", "mirror"]


async def test_a_move_works_beside_a_stored_value_that_breaks_a_bound(
    v2_client: Client,
) -> None:
    core_of(v2_client).venues.update("stage", name="a" * 200)
    resp = await v2_client.patch(STAGE, json={"virtual_ids": ["mirror"], "move": True})
    assert resp.status == 200, await resp.text()
    assert (await venue(v2_client, f"{A}/the-bar"))["virtual_ids"] == []


async def test_create_with_virtuals(v2_client: Client) -> None:
    body = {"name": "Hall", "virtual_ids": ["matrix", "mirror"]}
    problem = await expect_problem(await v2_client.post(A, json=body), 409, "conflict")
    assert problem["in_use_by"] == {"kind": "venue", "id": "the-bar"}
    ghost = {**body, "virtual_ids": ["matrix", "ghost"]}
    await expect_problem(await v2_client.post(A, json=ghost), 404, "not-found")
    listed = await (await v2_client.get(A)).json()
    assert [v["id"] for v in listed] == ["stage", "the-bar"]

    resp = await v2_client.post(A, json={**body, "move": True})
    assert resp.status == 201, await resp.text()
    assert (await resp.json())["virtual_ids"] == ["matrix", "mirror"]
    assert (await venue(v2_client, f"{A}/the-bar"))["virtual_ids"] == []


async def test_press_and_clear(v2_client: Client) -> None:
    resp = await v2_client.put(OVERRIDE, json={"pad_index": 1})
    assert resp.status == 200
    assert (await resp.json())["active_pad"] == 1
    assert (await venue(v2_client))["active_pad"] == 1
    assert (await venue(v2_client, f"{A}/the-bar"))["active_pad"] is None
    assert await color_override(v2_client) == "#00feff"
    assert await color_override(v2_client, f"{V}/mirror") is None

    for _ in range(2):
        assert (await v2_client.delete(OVERRIDE)).status == 204
        assert (await venue(v2_client))["active_pad"] is None
        assert await color_override(v2_client) is None


@pytest.mark.parametrize("pad_index", [2, -1, 256, "1", None])
async def test_a_pad_that_is_not_there(v2_client: Client, pad_index: object) -> None:
    resp = await v2_client.put(OVERRIDE, json={"pad_index": pad_index})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "pad_index"]
    assert await color_override(v2_client) is None


async def test_delete(v2_client: Client) -> None:
    await v2_client.put(OVERRIDE, json={"pad_index": 0})
    assert (await v2_client.delete(STAGE)).status == 204
    assert await color_override(v2_client) is None
    await expect_problem(await v2_client.get(STAGE), 404, "not-found")


async def test_a_deleted_virtual_leaves_its_venue(v2_client: Client) -> None:
    assert (await v2_client.delete(BIRD)).status == 204
    assert (await venue(v2_client))["virtual_ids"] == []


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "", None),
        ("PATCH", "", {"name": "A"}),
        ("DELETE", "", None),
        ("PUT", "/override", {"pad_index": 0}),
        ("DELETE", "/override", None),
    ],
)
async def test_an_unknown_venue_is_a_404(
    v2_client: Client, method: str, path: str, body: dict[str, object] | None
) -> None:
    resp = await v2_client.request(method, f"{A}/nope{path}", json=body)
    problem = await expect_problem(resp, 404, "not-found")
    assert problem["detail"] == "Venue 'nope' not found"


async def test_safe_mode_refuses_changes_but_not_the_override(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    before = core.config.model_dump()
    enter_safe_mode(core)
    for method, path, body in (
        ("POST", A, {"name": "A"}),
        ("PATCH", STAGE, {"name": ""}),
        ("PATCH", f"{A}/nope", {"name": "A"}),
        ("DELETE", STAGE, None),
    ):
        resp = await v2_client.request(method, path, json=body)
        await expect_problem(resp, 409, "safe-mode")
    assert core.config.model_dump() == before

    assert (await v2_client.put(OVERRIDE, json={"pad_index": 0})).status == 200
    assert await color_override(v2_client) == "#ff0000"
    assert (await v2_client.delete(OVERRIDE)).status == 204


async def test_v1_and_v2_show_the_same_venues(v2_client: Client) -> None:
    core = core_of(v2_client)
    async with TestClient(TestServer(build_app(core, (VenuesEndpoint,)))) as v1:
        in_v1 = (await (await v1.get("/api/venues")).json())["venues"]
    in_v2 = await (await v2_client.get(A)).json()
    assert [(v["id"], v["name"], v["virtual_ids"]) for v in in_v1] == [
        (v["id"], v["name"], v["virtual_ids"]) for v in in_v2
    ]
