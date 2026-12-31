"""/api/v2/virtuals over a real VirtualManager: strict input, safe mode,
ids and rollback."""

import logging
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import EffectEntry, Scene, replace_model
from ledfx.ids import IdKind, is_id
from ledfx.scenes import SceneManager
from ledfx.venues import VenueManager
from ledfx.virtuals import Virtual
from tests.api_v2.virtuals_client import (
    BIRD,
    IDS,
    NO_DEVICE,
    NO_VIRTUAL,
    Client,
    V,
    core_of,
    expect_problem,
)
from tests.test_utilities.logged import logged
from tests.test_utilities.virtuals_core import (
    FakeDevice,
    add_venue,
    add_virtual,
    another_light,
    cfg,
    enter_safe_mode,
    running_core,
)

# A virtual whose name was cut in the middle of an emoji.
CUT = VirtualId("vrt_ha1f000000")


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch, IDS)


async def test_list_virtuals(v2_client: Client) -> None:
    resp = await v2_client.get(V)
    assert resp.status == 200
    body = await resp.json()
    assert [v["id"] for v in body] == [IDS.bird, IDS.mirror, IDS.empty, IDS.matrix]
    assert body[0]["segments"] == [
        {"device_id": IDS.strip, "start": 0, "end": 49, "invert": False}
    ]
    assert body[3]["device_id"] == IDS.matrix_device


@pytest.mark.parametrize(
    ("config", "loc"),
    [
        ({"frequency_min": 900, "frequency_max": 100}, "frequency_min"),
        ({"rows": 1, "rotate": 2}, "rotate"),
    ],
)
async def test_create_refuses_config_it_would_repair(
    v2_client: Client, config: dict[str, int], loc: str
) -> None:
    core = core_of(v2_client)
    before = core.config.model_dump()
    resp = await v2_client.post(V, json={"config": {"name": "A", **config}})
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "config", loc]
    assert core.config.model_dump() == before


async def test_create_makes_a_new_id(v2_client: Client) -> None:
    """And a Location the client can follow."""
    resp = await v2_client.post(V, json={"config": {"name": "Küche"}})
    assert resp.status == 201
    body = await resp.json()
    assert is_id(IdKind.VIRTUAL, body["id"])
    assert body["name"] == "Küche"
    assert resp.headers["Location"] == f"{V}/{body['id']}"
    followed = await v2_client.get(resp.headers["Location"])
    assert (await followed.json())["id"] == body["id"]
    core = core_of(v2_client)
    assert core.config.virtuals[-1].id == body["id"]
    core.config_store.request_save.assert_called()


async def test_create_with_segments(v2_client: Client) -> None:
    """One request makes the whole virtual; a gap may be part of it."""
    segments = [
        {"device_id": IDS.strip, "start": 0, "end": 9, "invert": True},
        {"device_id": "gap", "start": 0, "end": 4, "invert": False},
    ]
    resp = await v2_client.post(
        V, json={"config": {"name": "Shelf"}, "segments": segments}
    )
    assert resp.status == 201, await resp.text()
    created = await resp.json()
    assert created["segments"] == segments
    assert created["pixel_count"] == 15
    assert await (await v2_client.get(resp.headers["Location"])).json() == created


@pytest.mark.parametrize(("mapping", "pixel_count"), [("span", 25), ("copy", 10)])
async def test_led_count_leaves_out_the_gaps(
    v2_client: Client, mapping: str, pixel_count: int
) -> None:
    """pixel_count is what the effect draws: gaps too, and for "copy" only the
    longest segment. led_count is what the segments light."""
    segments = [
        _segment(IDS.strip, 0, 9),
        _segment("gap", 0, 4),
        _segment(IDS.strip, 20, 29),
    ]
    resp = await v2_client.post(
        V,
        json={"config": {"name": "Shelf", "mapping": mapping}, "segments": segments},
    )
    assert resp.status == 201, await resp.text()
    created = await resp.json()
    assert (created["pixel_count"], created["led_count"]) == (pixel_count, 20)


@pytest.mark.parametrize(
    "ranges",
    [
        [(0, 9), (5, 14)],
        [(5, 14), (0, 9)],
        [(0, 14), (2, 3), (2, 3)],
        [(0, 9), (10, 14)],
    ],
    ids=["overlapping", "in another order", "inside another", "next to each other"],
)
async def test_led_count_counts_a_shared_pixel_once(
    v2_client: Client, ranges: list[tuple[int, int]]
) -> None:
    """Two segments may light the same LEDs; those LEDs are there only once."""
    segments = [_segment(IDS.strip, start, end) for start, end in ranges]
    resp = await v2_client.post(
        V, json={"config": {"name": "Shelf"}, "segments": segments}
    )
    assert resp.status == 201, await resp.text()
    assert (await resp.json())["led_count"] == 15


async def test_led_count_counts_each_device_apart(v2_client: Client) -> None:
    """Pixel 0 of one device is not pixel 0 of another."""
    segments = [_segment(IDS.strip, 0, 4), _segment(IDS.matrix_device, 0, 4)]
    resp = await v2_client.post(
        V, json={"config": {"name": "Shelf"}, "segments": segments}
    )
    assert resp.status == 201, await resp.text()
    assert (await resp.json())["led_count"] == 10


async def test_create_without_segments_has_none(v2_client: Client) -> None:
    body = await (await v2_client.post(V, json={"config": {"name": "Shelf"}})).json()
    assert (body["segments"], body["pixel_count"]) == ([], 0)


async def test_a_name_in_use_is_a_409(v2_client: Client) -> None:
    """Names are unique, ignoring case: on create and on rename."""
    core = core_of(v2_client)
    before = core.config.model_dump()
    resp = await v2_client.post(V, json={"config": {"name": "MIRROR"}})
    body = await expect_problem(resp, 409, "conflict")
    assert body["message"] == {"key": "light_name_taken", "params": {"name": "Mirror"}}
    resp = await v2_client.patch(
        f"{V}/{IDS.mirror}", json={"config": {"name": "empty"}}
    )
    body = await expect_problem(resp, 409, "conflict")
    assert body["message"] == {"key": "light_name_taken", "params": {"name": "Empty"}}
    assert core.config.model_dump() == before


async def test_a_blank_name_is_a_422(v2_client: Client) -> None:
    """On create and on rename."""
    core = core_of(v2_client)
    before = core.config.model_dump()
    resp = await v2_client.post(V, json={"config": {"name": " "}})
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "config", "name"]
    resp = await v2_client.patch(f"{V}/{IDS.mirror}", json={"config": {"name": ""}})
    await expect_problem(resp, 422, "validation")
    assert core.config.model_dump() == before


async def test_a_stored_id_of_another_form_is_shown_and_left_alone(
    v2_client: Client,
) -> None:
    """In an edited config.json. The virtual's other settings can be changed."""
    core = core_of(v2_client)
    core.devices._objects["my strip"] = FakeDevice(core, "my strip", 10)
    hand_made = "vrt_handmade00"
    add_virtual(core, hand_made, "Hand made", [["my strip", 0, 9, False]])
    resp = await v2_client.patch(
        f"{V}/{hand_made}", json={"config": {"name": "Renamed"}}
    )
    assert resp.status == 200, await resp.text()
    body = await resp.json()
    assert (body["name"], body["segments"][0]["device_id"]) == ("Renamed", "my strip")


@pytest.mark.parametrize(
    "virtual_id", ["dj%20bird", "dev_djb1rd0000", "vrt_DJB1RD0000"]
)
async def test_an_id_of_another_form_is_refused(
    v2_client: Client, virtual_id: str
) -> None:
    for method in ("GET", "PATCH", "DELETE"):
        resp = await v2_client.request(method, f"{V}/{virtual_id}", json={})
        body = await expect_problem(resp, 422, "validation")
        assert body["errors"][0]["loc"] == ["path", "virtual_id"]


async def test_an_unknown_id_is_a_404_problem(v2_client: Client) -> None:
    for method in ("GET", "PATCH", "DELETE"):
        resp = await v2_client.request(method, f"{V}/{NO_VIRTUAL}", json={})
        body = await expect_problem(resp, 404, "not-found")
        assert body["message"] == {
            "key": "light_not_found",
            "params": {"id": NO_VIRTUAL},
        }


async def test_create_refuses_unknown_and_bad_fields(v2_client: Client) -> None:
    resp = await v2_client.post(V, json={"config": {"name": "A"}, "id": "a"})
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "id"]
    resp = await v2_client.post(V, json={"config": {"name": "A", "rows": "2"}})
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "config", "rows"]


async def test_patch_changes_only_what_is_sent(v2_client: Client) -> None:
    resp = await v2_client.patch(BIRD, json={"config": {"max_brightness": 0.5}})
    assert resp.status == 200
    body = await resp.json()
    assert body["config"]["max_brightness"] == 0.5
    assert body["config"]["name"] == "dj bird"
    entry = core_of(v2_client).virtuals.get_or_raise(VirtualId(IDS.bird)).entry
    assert entry.config.max_brightness == 0.5


async def test_complex_segments_is_not_in_v2(v2_client: Client) -> None:
    """LedFx chooses that way itself. v1 still shows the setting, so a change
    through v2 keeps what is stored."""
    virtuals = core_of(v2_client).virtuals
    bird = virtuals.get_or_raise(VirtualId(IDS.bird))
    virtuals.set_config(
        bird.id, bird.config.model_copy(update={"complex_segments": True})
    )

    resp = await v2_client.patch(BIRD, json={"config": {"max_brightness": 0.5}})
    assert resp.status == 200
    assert "complex_segments" not in (await resp.json())["config"]
    assert bird.entry is not None
    assert bird.entry.config.complex_segments is True

    config = {"complex_segments": False}
    resp = await v2_client.patch(BIRD, json={"config": config})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "config", "complex_segments"]


async def test_patch_takes_the_whole_form(v2_client: Client) -> None:
    """As a client sends it that doesn't work out what changed."""
    form = await (await v2_client.get("/api/v2/schemas/config/virtuals")).json()
    config = {
        name: setting["default"]
        for name, setting in form["schema"]["properties"].items()
        if name != "name"
    }
    resp = await v2_client.patch(BIRD, json={"config": config})
    assert resp.status == 200, await resp.text()


async def test_patch_segments_and_active(v2_client: Client) -> None:
    segments = [{"device_id": IDS.strip, "start": 0, "end": 24, "invert": True}]
    resp = await v2_client.patch(BIRD, json={"segments": segments, "active": False})
    assert resp.status == 200
    body = await resp.json()
    assert body["segments"] == segments
    assert body["active"] is False


def _segment(device_id: str, start: int, end: int) -> dict[str, object]:
    return {"device_id": device_id, "start": start, "end": end}


@pytest.mark.parametrize(
    ("method", "path", "rest"),
    [("PATCH", BIRD, {}), ("POST", V, {"config": {"name": "Shelf"}})],
    ids=["patch", "create"],
)
@pytest.mark.parametrize(
    ("segments", "loc"),
    [
        ([_segment(IDS.strip, 0, 99)], ["body", "segments", 0, "end"]),
        (
            [_segment(IDS.strip, 0, 9), _segment(IDS.strip, 50, 60)],
            ["body", "segments", 1, "start"],
        ),
        ([_segment(IDS.strip, 30, 10)], ["body", "segments", 0, "start"]),
        ([_segment(NO_DEVICE, 0, 9)], ["body", "segments", 0, "device_id"]),
    ],
    ids=["end-past-device", "start-past-device", "start-after-end", "unknown-device"],
)
async def test_segments_it_would_repair_are_refused(
    v2_client: Client,
    segments: list[dict[str, object]],
    loc: list[str | int],
    method: str,
    path: str,
    rest: dict[str, object],
) -> None:
    """A 200 never carries values the client did not send: 422, nothing stored."""
    core = core_of(v2_client)
    before = core.config.model_dump()
    listed = await (await v2_client.get(V)).json()
    resp = await v2_client.request(method, path, json={**rest, "segments": segments})
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == loc
    assert core.config.model_dump() == before
    assert await (await v2_client.get(V)).json() == listed
    core.config_store.request_save.assert_not_called()


async def test_a_part_names_its_device(v2_client: Client) -> None:
    part_of = {"device_id": IDS.matrix_device, "part": "segment-0"}
    add_virtual(
        core_of(v2_client),
        "vrt_ha1f000000",
        "Half",
        [[IDS.matrix_device, 0, 31, False]],
        part_of=part_of,
    )
    body = await (await v2_client.get(f"{V}/vrt_ha1f000000")).json()
    assert body["part_of"] == part_of
    body = await (await v2_client.get(BIRD)).json()
    assert body["part_of"] is None


async def test_a_light_that_a_blender_shows_is_a_light(v2_client: Client) -> None:
    """The integration for Home Assistant 1.0.0 reads blender_helper of each."""
    core = core_of(v2_client)
    core.devices.get(IDS.strip).type = "dummy"
    mask = {"mask": another_light(IDS.mirror)}
    core.virtuals.set_effect(IDS.matrix, "blender", cfg({}), parts=mask)
    listed = await (await v2_client.get(V)).json()
    assert {virtual["blender_helper"] for virtual in listed} == {False}
    mirror = await (await v2_client.get(f"{V}/{IDS.mirror}")).json()
    assert mirror["blender_helper"] is False


async def test_patch_takes_a_gap_and_refuses_one_past_the_limit(
    v2_client: Client,
) -> None:
    segments = [_segment(IDS.strip, 0, 4), _segment("gap", 5, 9)]
    resp = await v2_client.patch(BIRD, json={"segments": segments})
    assert resp.status == 200
    body = await resp.json()
    assert body["segments"][1] == {
        "device_id": "gap",
        "start": 5,
        "end": 9,
        "invert": False,
    }
    assert body["pixel_count"] == 10

    # As many pixels as #2045 reports, a million to each.
    segments = [_segment("gap", 0, 1_000_000) for _part in range(20)]
    resp = await v2_client.patch(BIRD, json={"segments": segments})
    assert resp.status == 422
    (error,) = (await resp.json())["errors"]
    assert error["loc"] == ["body", "segments", 0, "end"]


async def test_patch_accepts_a_gap_segment_beyond_any_range(v2_client: Client) -> None:
    resp = await v2_client.patch(BIRD, json={"segments": [_segment("gap", 0, 500)]})
    assert resp.status == 200
    expected = [{"device_id": "gap", "start": 0, "end": 500, "invert": False}]
    assert (await resp.json())["segments"] == expected
    virtual = core_of(v2_client).virtuals.get_or_raise(VirtualId(IDS.bird))
    assert virtual.segments == [["gap", 0, 500, False]]
    assert virtual.entry is not None
    assert virtual.entry.segments == [["gap", 0, 500, False]]


async def test_safe_mode_answers_before_a_404_or_a_422(v2_client: Client) -> None:
    enter_safe_mode(core_of(v2_client))
    for path, body in (
        (f"{V}/{NO_VIRTUAL}", {"active": False}),
        (BIRD, {"segments": [_segment(NO_DEVICE, 0, 9)]}),
    ):
        resp = await v2_client.patch(path, json=body)
        await expect_problem(resp, 409, "safe-mode")
    body = {"config": {"name": "New"}, "segments": [_segment("ghost", 0, 9)]}
    resp = await v2_client.post(V, json=body)
    await expect_problem(resp, 409, "safe-mode")


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("PUT", f"{V}/{NO_VIRTUAL}/effect", {"type": "rainbow"}),
        ("PUT", f"{BIRD}/effect", {"type": "nope"}),
        ("PUT", f"{BIRD}/effect", {"type": "rainbow", "config": {"speed": "fast"}}),
        ("PATCH", f"{V}/{NO_VIRTUAL}/effect", {"config": {"speed": 1}}),
        ("PATCH", f"{BIRD}/effect", {"config": {"speed": 1}}),
        ("PATCH", f"{BIRD}/effect", {"config": {"speed": "fast"}}),
        ("POST", f"{V}/set-effect", {"type": "nope"}),
        ("POST", f"{V}/set-effect", {"type": "rainbow", "virtual_ids": [NO_VIRTUAL]}),
        ("POST", f"{V}/set-effect", {"type": "rainbow", "config": {"speed": "fast"}}),
    ],
    ids=[
        "put-unknown-virtual",
        "put-unknown-type",
        "put-bad-config",
        "patch-unknown-virtual",
        "patch-nothing-running",
        "patch-bad-config",
        "set-effect-unknown-type",
        "set-effect-unknown-id",
        "set-effect-bad-config",
    ],
)
async def test_every_saving_route_answers_safe_mode_first(
    v2_client: Client, method: str, path: str, body: dict[str, object]
) -> None:
    core = core_of(v2_client)
    enter_safe_mode(core)
    before = core.config.model_dump()
    resp = await v2_client.request(method, path, json=body)
    await expect_problem(resp, 409, "safe-mode")
    assert core.config.model_dump() == before


async def test_a_refused_patch_keeps_a_config_v1_stored(v2_client: Client) -> None:
    virtual = core_of(v2_client).virtuals.get_or_raise(VirtualId(IDS.empty))
    virtual._config = replace_model(virtual.config, rows=1, rotate=2)
    assert virtual.entry is not None
    virtual.entry.config = virtual._config
    resp = await v2_client.patch(
        f"{V}/{IDS.empty}", json={"config": {"rotate": 0}, "active": True}
    )
    await expect_problem(resp, 409, "conflict")
    assert virtual.config.rotate == 2
    assert virtual.entry.config.rotate == 2


@pytest.mark.parametrize(
    ("config", "loc"),
    [
        ({"frequency_min": 900, "frequency_max": 100}, "frequency_min"),
        ({"frequency_min": 500, "frequency_max": 500}, "frequency_min"),
        ({"rotate": 2}, "rotate"),
    ],
    ids=["min-above-max", "min-equals-max", "rotate-on-one-row"],
)
async def test_patch_refuses_config_it_would_repair(
    v2_client: Client, config: dict[str, int], loc: str
) -> None:
    core = core_of(v2_client)
    before = core.config.model_dump()
    resp = await v2_client.patch(BIRD, json={"config": config})
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "config", loc]
    assert core.config.model_dump() == before
    core.config_store.request_save.assert_not_called()


@pytest.mark.parametrize(
    ("in_request", "against_stored"),
    [
        ({"frequency_min": 500, "frequency_max": 500}, {"frequency_max": 20}),
        ({"rows": 1, "rotate": 2}, {"rotate": 2}),
    ],
    ids=["frequency", "rotate"],
)
async def test_a_rule_has_one_error_shape(
    v2_client: Client, in_request: dict[str, int], against_stored: dict[str, int]
) -> None:
    """A rule broken within the request or against a stored value (dj bird
    stores frequency_min 20 and one row) gives the same error."""
    found = []
    for config in (in_request, against_stored):
        resp = await v2_client.patch(BIRD, json={"config": config})
        found.append((await expect_problem(resp, 422, "validation"))["errors"][0])
    assert found[0] == found[1]


async def test_fewer_rows_under_a_stored_rotate_blames_rows(
    v2_client: Client,
) -> None:
    virtual = core_of(v2_client).virtuals.get_or_raise(VirtualId(IDS.bird))
    virtual._config = replace_model(virtual.config, rows=2, rotate=2)
    resp = await v2_client.patch(BIRD, json={"config": {"rows": 1}})
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "config", "rows"]


@pytest.mark.parametrize("field", ["pixel_count", "max_brightness"])
async def test_null_for_a_setting_is_422_and_changes_nothing(
    v2_client: Client, field: str
) -> None:
    """pixel_count is not a virtual setting; max_brightness
    is not nullable. Either way the stored config stays as it was."""
    core = core_of(v2_client)
    before = core.config.model_dump()
    resp = await v2_client.patch(BIRD, json={"config": {field: None}})
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "config", field]
    assert core.config.model_dump() == before
    core.config_store.request_save.assert_not_called()


async def test_a_stored_setting_beyond_the_bounds_does_not_block_a_patch(
    v2_client: Client,
) -> None:
    virtual = core_of(v2_client).virtuals.get_or_raise(VirtualId(IDS.bird))
    virtual._config = replace_model(virtual.config, grouping=5000)  # v2 max 4096
    resp = await v2_client.patch(BIRD, json={"config": {"name": "Bird"}})
    assert resp.status == 200, await resp.text()
    body = await resp.json()
    assert (body["config"]["name"], body["config"]["grouping"]) == ("Bird", 5000)
    assert virtual.config.grouping == 5000
    assert (await (await v2_client.get(BIRD)).json())["config"]["grouping"] == 5000


async def test_a_stored_setting_beyond_the_bounds_beside_half_an_emoji(
    v2_client: Client,
) -> None:
    name = "灯 \ud83d"
    virtual = add_virtual(core_of(v2_client), CUT, name, [])
    virtual._config = replace_model(virtual.config, grouping=5000)  # v2 max 4096
    resp = await v2_client.patch(f"{V}/{CUT}", json={"config": {"rows": 2}})
    assert resp.status == 200, await resp.text()
    config = (await resp.json())["config"]
    assert (config["name"], config["grouping"], config["rows"]) == (name, 5000, 2)
    assert (virtual.config.name, virtual.config.grouping) == (name, 5000)


@pytest.mark.filterwarnings("ignore:Pydantic serializer warnings")
async def test_a_stored_setting_of_the_wrong_type_is_still_a_409(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    virtual = core.virtuals.get_or_raise(VirtualId(IDS.bird))
    stored = {**virtual.config.model_dump(), "grouping": "x"}
    virtual._config = virtual.config.model_construct(**stored)
    resp = await v2_client.patch(BIRD, json={"config": {"name": "Bird"}})
    body = await expect_problem(resp, 409, "conflict")
    assert body["message"] == {
        "key": "stored_setting_not_valid",
        "params": {"setting": "config.grouping"},
    }
    core.config_store.request_save.assert_not_called()


async def test_a_patch_checks_the_bounds_of_the_fields_it_sets(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    virtual = core.virtuals.get_or_raise(VirtualId(IDS.bird))
    virtual._config = replace_model(virtual.config, grouping=5000)
    before = core.config.model_dump()
    resp = await v2_client.patch(BIRD, json={"config": {"grouping": 6000}})
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "config", "grouping"]
    assert core.config.model_dump() == before
    resp = await v2_client.patch(BIRD, json={"config": {"grouping": 2}})
    assert resp.status == 200


async def test_a_stored_rotate_on_one_row_does_not_block_a_patch(
    v2_client: Client,
) -> None:
    """v1 create can store rows 1 with rotate 2; v2 only refuses a PATCH that
    changes rotate or rows into that state."""
    virtual = core_of(v2_client).virtuals.get_or_raise(VirtualId(IDS.empty))
    virtual._config = replace_model(virtual.config, rows=1, rotate=2)
    assert virtual.entry is not None
    virtual.entry.config = virtual._config
    resp = await v2_client.patch(f"{V}/{IDS.empty}", json={"config": {"name": "E"}})
    assert resp.status == 200, await resp.text()
    assert (virtual.config.rows, virtual.config.rotate) == (1, 2)
    resp = await v2_client.patch(f"{V}/{IDS.empty}", json={"config": {"rotate": 3}})
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "config", "rotate"]
    resp = await v2_client.patch(f"{V}/{IDS.empty}", json={"config": {"rotate": 0}})
    assert resp.status == 200


async def test_a_patch_of_one_frequency_checks_it_against_the_stored_other(
    v2_client: Client,
) -> None:
    resp = await v2_client.patch(BIRD, json={"config": {"frequency_min": 500}})
    assert resp.status == 200
    resp = await v2_client.patch(BIRD, json={"config": {"frequency_max": 400}})
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "config", "frequency_min"]


async def test_a_stored_name_with_half_an_emoji(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is sent as JSON's own escape, as in config.json, and doesn't stop
    the list. A PATCH can give the virtual a better name."""
    name = "灯 \ud83d"
    add_virtual(core_of(v2_client), CUT, name, [])
    resp = await v2_client.get(V)
    assert resp.status == 200, await resp.text()
    assert (await resp.json())[-1]["config"]["name"] == name
    assert '"灯 \\ud83d"' in await resp.text()

    monkeypatch.setenv("LEDFX_API_VALIDATE_RESPONSES", "0")
    assert (await v2_client.get(f"{V}/{CUT}")).status == 200

    renamed = await v2_client.patch(f"{V}/{CUT}", json={"config": {"name": "灯 😀"}})
    assert renamed.status == 200, await renamed.text()
    assert (await renamed.json())["config"]["name"] == "灯 😀"


@pytest.mark.parametrize(
    "change",
    [{"active": False}, {"config": {"rows": 2}}, {"segments": []}, {}],
    ids=["active", "config", "segments", "nothing"],
)
async def test_a_name_with_half_an_emoji_stands_no_change_in_the_way(
    v2_client: Client, change: dict[str, object]
) -> None:
    name = "灯 \ud83d😀"
    segments: list[list[object]] = [[IDS.strip, 0, 9, False]]
    add_virtual(core_of(v2_client), CUT, name, segments)
    resp = await v2_client.patch(f"{V}/{CUT}", json=change)
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["config"]["name"] == name
    assert core_of(v2_client).virtuals.get_or_raise(CUT).config.name == name


async def test_delete(v2_client: Client) -> None:
    resp = await v2_client.delete(f"{V}/{IDS.mirror}")
    assert resp.status == 204
    assert (await v2_client.get(f"{V}/{IDS.mirror}")).status == 404
    assert IDS.mirror not in [e.id for e in core_of(v2_client).config.virtuals]


async def test_safe_mode_refuses_changes_but_serves_reads(v2_client: Client) -> None:
    core = core_of(v2_client)
    enter_safe_mode(core)
    before = core.config.model_dump()
    for method, path, body in (
        ("POST", V, {"config": {"name": "New"}}),
        ("PATCH", BIRD, {"config": {"name": "Renamed"}}),
        ("DELETE", BIRD, None),
    ):
        resp = await v2_client.request(method, path, json=body)
        await expect_problem(resp, 409, "safe-mode")
    assert core.config.model_dump() == before
    assert (await v2_client.get(V)).status == 200
    assert (await v2_client.get(BIRD)).status == 200


MIRROR = f"{V}/{IDS.mirror}"
MIRROR_PATCH = {
    "segments": [{"device_id": IDS.strip, "start": 0, "end": 4, "invert": True}],
    "config": {"max_brightness": 0.5, "mapping": "copy"},
    "active": True,
}


def _snapshot(core: MagicMock) -> tuple[object, ...]:
    virtual = core.virtuals.get_or_raise(VirtualId(IDS.mirror))
    return (
        virtual.config,
        list(virtual.segments),
        virtual.active,
        virtual.entry.model_dump(),
        core.config.model_dump(),
    )


async def test_a_refused_step_undoes_the_whole_patch(v2_client: Client) -> None:
    """A v2 PATCH is all or nothing: a 4xx means nothing changed. mirror has
    no effect to restore, so active: true is refused after the other steps."""
    core = core_of(v2_client)
    before = _snapshot(core)
    resp = await v2_client.patch(MIRROR, json=MIRROR_PATCH)
    await expect_problem(resp, 409, "conflict")
    assert _snapshot(core) == before
    core.config_store.request_save.assert_not_called()


async def test_activating_over_a_stale_stored_config_is_a_clean_409(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    virtual = core.virtuals.get_or_raise(VirtualId(IDS.bird))
    assert virtual.entry is not None
    virtual.entry.last_effect = "rainbow"
    virtual.entry.effects["rainbow"] = EffectEntry(
        type="rainbow", config={"speed": "x"}
    )
    before = _snapshot(core)
    resp = await v2_client.patch(BIRD, json={"active": True})
    body = await expect_problem(resp, 409, "conflict")
    assert body["message"] == {
        "key": "stored_setting_not_valid",
        "params": {"setting": "config.speed"},
    }
    assert _snapshot(core) == before
    core.config_store.request_save.assert_not_called()


async def test_a_step_that_commits_then_raises_is_undone(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """update_config sets the config, then _reactivate_effect can still fail."""

    def boom(self: Virtual, *args: object, **kwargs: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(Virtual, "_reactivate_effect", boom)
    core = core_of(v2_client)
    before = _snapshot(core)
    resp = await v2_client.patch(MIRROR, json={"config": {"mapping": "copy"}})
    assert resp.status == 500
    assert _snapshot(core) == before
    core.config_store.request_save.assert_not_called()


async def test_a_step_that_fails_once_is_restored(
    v2_client: Client,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Only the first _reactivate_effect fails, so the restore itself runs
    and succeeds."""
    calls: list[int] = []
    reactivate = Virtual._reactivate_effect

    def fail_once(self: Virtual) -> None:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        reactivate(self)

    monkeypatch.setattr(Virtual, "_reactivate_effect", fail_once)
    core = core_of(v2_client)
    before = _snapshot(core)
    resp = await v2_client.patch(MIRROR, json={"config": {"mapping": "copy"}})
    assert resp.status == 500
    assert len(calls) == 2
    assert logged(caplog, "ledfx.virtuals", logging.ERROR) == []
    assert _snapshot(core) == before
    core.config_store.request_save.assert_not_called()


async def test_delete_a_devices_virtual_removes_its_device_and_scene_entry(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    core.scenes = SceneManager(core)
    core.config.scenes["s"] = Scene.model_validate(
        {"name": "S", "virtuals": {IDS.matrix: {}, IDS.mirror: {}}}
    )
    assert (await v2_client.delete(f"{V}/{IDS.matrix}")).status == 204
    assert core.devices.get(IDS.matrix_device) is None
    assert list(core.config.scenes["s"].virtuals) == [IDS.mirror]


@pytest.mark.parametrize("missing_id", [NO_DEVICE, "old lamp"])
async def test_a_segment_on_a_missing_device_is_shown_and_kept(
    v2_client: Client, missing_id: str
) -> None:
    """A PATCH may send it back unchanged, or leave it out to remove it. A
    device that was gone before the ids changed is still named by its old id."""
    core = core_of(v2_client)
    stored: list[list[object]] = [
        [IDS.strip, 0, 4, False],
        [missing_id, 0, 9, True],
    ]
    add_virtual(core, NO_VIRTUAL, "Room", stored)
    room = f"{V}/{NO_VIRTUAL}"
    strip = {**_segment(IDS.strip, 0, 4), "invert": False}
    ghost = {**_segment(missing_id, 0, 9), "invert": True}
    body = await (await v2_client.get(room)).json()
    assert body["segments"] == [strip, ghost]
    assert (body["pixel_count"], body["led_count"]) == (15, 15)
    resp = await v2_client.patch(room, json={"segments": [ghost, strip]})
    assert (await resp.json())["segments"] == [ghost, strip]
    resp = await v2_client.patch(room, json={"segments": [{**ghost, "end": 8}]})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "segments", 0, "device_id"]
    resp = await v2_client.patch(room, json={"segments": [strip]})
    assert (await resp.json())["segments"] == [strip]


async def _duplicate(client: Client, path: str, name: str) -> dict[str, object]:
    resp = await client.post(f"{path}/duplicate", json={"name": name})
    assert resp.status == 201, await resp.text()
    copy: dict[str, object] = await resp.json()
    assert resp.headers["Location"] == f"{V}/{copy['id']}"
    assert await (await client.get(resp.headers["Location"])).json() == copy
    return copy


async def _all_shown(client: Client) -> dict[str, object]:
    return {v["id"]: v for v in await (await client.get(V)).json()}


async def test_a_duplicate_has_what_the_original_has_and_is_off(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    await v2_client.patch(BIRD, json={"config": {"rows": 5, "max_brightness": 0.5}})
    for effect in ("single_color", "rainbow"):
        await v2_client.put(f"{BIRD}/effect", json={"type": effect})
    await v2_client.patch(f"{BIRD}/effect", json={"config": {"speed": 3.0}})
    before = await _all_shown(v2_client)
    lit = {device.id: list(device.segments) for device in core.devices.values()}

    copy = await _duplicate(v2_client, BIRD, "Bird 2")

    bird_2 = f"{V}/{copy['id']}"
    original = before[IDS.bird]
    assert isinstance(original, dict)
    assert copy == {
        **original,
        "id": copy["id"],
        "name": "Bird 2",
        "config": {**original["config"], "name": "Bird 2"},
        "active": False,
    }
    assert original["active"] is True
    # The settings remembered for the other effect too.
    remembered = [
        await (await v2_client.get(f"{path}/effect-history")).json()
        for path in (BIRD, bird_2)
    ]
    assert remembered[0] == remembered[1]
    assert {effect["type"] for effect in remembered[1]} == {"single_color", "rainbow"}
    # Nothing else changed, and no LED: the devices draw the same virtuals.
    assert await _all_shown(v2_client) == {**before, copy["id"]: copy}
    assert {d.id: list(d.segments) for d in core.devices.values()} == lit

    # It runs when it is switched on.
    resp = await v2_client.patch(bird_2, json={"active": True})
    assert (await resp.json())["active"] is True


async def test_a_duplicate_shares_nothing_with_the_original(v2_client: Client) -> None:
    await v2_client.put(f"{BIRD}/effect", json={"type": "rainbow"})
    copy_id = str((await _duplicate(v2_client, BIRD, "Bird 2"))["id"])
    before = (await _all_shown(v2_client))[IDS.bird]
    # A color that is deleted is replaced inside these.
    stored = {entry.id: entry for entry in core_of(v2_client).config.virtuals}
    original, copy = stored[IDS.bird], stored[copy_id]
    assert original.effect == copy.effect and original.effect is not copy.effect
    assert original.effects["rainbow"] is not copy.effects["rainbow"]

    await v2_client.patch(f"{V}/{copy_id}/effect", json={"config": {"speed": 7.0}})
    await v2_client.patch(f"{V}/{copy_id}", json={"segments": [], "active": False})

    assert (await _all_shown(v2_client))[IDS.bird] == before
    assert original.segments == [[IDS.strip, 0, 49, False]]
    assert original.effects["rainbow"].config["speed"] != 7.0


async def test_a_duplicate_keeps_a_segment_on_a_missing_device(
    v2_client: Client,
) -> None:
    stored: list[list[object]] = [[IDS.strip, 0, 4, False], [NO_DEVICE, 0, 9, True]]
    add_virtual(core_of(v2_client), "vrt_r00m000000", "Room", stored)
    copy = await _duplicate(v2_client, f"{V}/vrt_r00m000000", "Room 2")
    assert copy["segments"] == [
        {**_segment(IDS.strip, 0, 4), "invert": False},
        {**_segment(NO_DEVICE, 0, 9), "invert": True},
    ]


async def test_a_duplicate_of_a_devices_virtual_is_the_users(
    v2_client: Client,
) -> None:
    """Deleting it leaves the device alone."""
    core = core_of(v2_client)
    core.venues = VenueManager(core)
    core.scenes = SceneManager(core)
    core.config.scenes["s"] = Scene.model_validate(
        {"name": "S", "virtuals": {IDS.matrix: {}}}
    )
    add_venue(core, "ven_stage00000", "Stage", 1, 1)
    core.venues.add_virtual("ven_stage00000", VirtualId(IDS.matrix))
    core.virtuals.set_dmx_paused(VirtualId(IDS.matrix), True)

    copy = await _duplicate(v2_client, f"{V}/{IDS.matrix}", "Matrix 2")

    assert (copy["device_id"], copy["part_of"]) == (None, None)
    assert (copy["auto_generated"], copy["dmx_paused"]) == (False, False)
    assert list(core.config.scenes["s"].virtuals) == [IDS.matrix]
    assert core.venues.get_or_raise("ven_stage00000").virtual_ids == [IDS.matrix]
    assert (await v2_client.delete(f"{V}/{copy['id']}")).status == 204
    assert core.devices.get(IDS.matrix_device) is not None


async def test_a_duplicate_has_the_effect_that_a_temporary_one_replaced(
    v2_client: Client,
) -> None:
    await v2_client.put(f"{BIRD}/effect", json={"type": "rainbow"})
    flash = {"type": "single_color", "restore_after_s": 60}
    await v2_client.put(f"{BIRD}/effect", json=flash)
    effect = (await _duplicate(v2_client, BIRD, "Bird 2"))["effect"]
    assert isinstance(effect, dict) and effect["type"] == "rainbow"


async def test_a_duplicate_keeps_an_effect_whose_type_is_gone(
    v2_client: Client,
) -> None:
    gone = {"type": "gone", "config": {"x": 1}}
    add_virtual(core_of(v2_client), "vrt_01d0000000", "Old", [], effect=gone)
    copy = await _duplicate(v2_client, f"{V}/vrt_01d0000000", "Old 2")
    assert copy["effect"] == {**gone, "available": False}


async def test_a_duplicate_made_while_all_is_paused_is_paused(
    v2_client: Client,
) -> None:
    virtuals = core_of(v2_client).virtuals
    virtuals.set_paused(True)
    copy = await _duplicate(v2_client, BIRD, "Bird 2")
    assert virtuals.get(copy["id"])._paused is True


@pytest.mark.parametrize(
    ("path", "name", "status", "suffix"),
    [
        (BIRD, "Mirror", 409, "conflict"),
        (BIRD, " DJ Bird ", 409, "conflict"),
        (BIRD, "  ", 422, "validation"),
        (BIRD, "a" * 129, 422, "validation"),
        (f"{V}/{NO_VIRTUAL}", "Mirror", 404, "not-found"),
    ],
)
async def test_a_refused_duplicate_makes_nothing(
    v2_client: Client, path: str, name: str, status: int, suffix: str
) -> None:
    core = core_of(v2_client)
    before = core.config.model_dump()
    resp = await v2_client.post(f"{path}/duplicate", json={"name": name})
    problem = await expect_problem(resp, status, suffix)
    if status == 422:
        assert problem["errors"][0]["loc"] == ["body", "name"]
    assert core.config.model_dump() == before
    assert core.virtuals.ids() == [IDS.bird, IDS.mirror, IDS.empty, IDS.matrix]


async def test_safe_mode_refuses_a_duplicate(v2_client: Client) -> None:
    core = core_of(v2_client)
    enter_safe_mode(core)
    resp = await v2_client.post(f"{V}/{NO_VIRTUAL}/duplicate", json={"name": "A"})
    await expect_problem(resp, 409, "safe-mode")
    assert core.virtuals.ids() == [IDS.bird, IDS.mirror, IDS.empty, IDS.matrix]


async def test_the_patch_schema_requires_whole_segments(v2_client: Client) -> None:
    spec = await (await v2_client.get("/api/v2/openapi.json")).json()
    patch = spec["paths"]["/api/v2/virtuals/{virtual_id}"]["patch"]
    body = patch["requestBody"]["content"]["application/json"]["schema"]
    schemas = spec["components"]["schemas"]
    while "$ref" in body:
        body = schemas[body["$ref"].rsplit("/", 1)[1]]
    items = body["properties"]["segments"]["items"]
    segment = schemas[items["$ref"].rsplit("/", 1)[1]]
    assert set(segment["required"]) >= {"device_id", "start", "end"}
