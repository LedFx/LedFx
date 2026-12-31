"""/api/v2/integrations/{integration_id}/mappings and /dmx: the mappings of a
DMX input, and what it hears."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from pydantic import BaseModel

from ledfx.api.integration_dmx_input import DMXInputEndpoint
from ledfx.api.v2.core.problem import MAX_PROBLEM_ERRORS
from ledfx.api.v2.models.dmx_input import (
    ColorChannelsBody,
    ColorMappingBody,
    ColorMappingView,
    FixtureChannelsBody,
    FixtureMappingBody,
    FixtureMappingView,
    MappingChannelsUpdate,
    MappingUpdate,
    TriggerChannelsBody,
    TriggerMappingBody,
    TriggerMappingView,
)
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.jsonshape import as_dict, as_list
from ledfx.configuration.models import IntegrationEntry
from ledfx.integrations import IntegrationManager
from ledfx.integrations.dmx_input import (
    ColorSettings,
    DMXInput,
    FixtureChannels,
    FixtureSettings,
    TriggerSettings,
)
from ledfx.venues import VenueManager
from tests.api_v2.virtuals_client import IDS, Client, core_of, expect_problem, told
from tests.test_utilities.virtuals_core import add_venue, enter_safe_mode, running_core

URL = "/api/v2/integrations/int_desk000000/mappings"
WASH: dict[str, object] = {
    "name": "Wash",
    "type": "fixture",
    "channels": {"dimmer": 1, "r": 2, "g": 3, "b": 4},
    "virtual_id": IDS.bird,
}
BUTTON: dict[str, object] = {
    "name": "Button",
    "type": "trigger",
    "channels": {"button": 5},
    "pad_set_id": "ven_stage00000",
    "pad_index": 1,
}
# v1 stores the channels of these two types as a list, and calls pads a venue.
STORED_BUTTON: dict[str, object] = {
    "name": "Button",
    "type": "trigger",
    "channels": [5],
    "venue_id": "ven_stage00000",
    "pad_index": 1,
}
STORED_COLOR: dict[str, object] = {
    "type": "color",
    "channels": [7, 8, 9],
    "virtual_id": IDS.bird,
}
# As v1 stores it: LedFx can't use it, and the editor's own key stays.
BROKEN: dict[str, object] = {"type": "laser", "_type_field_cache": {}}
UNKNOWN = "dmx_0000000000"


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """The DMX input "desk" has a wash on "dj bird" and a mapping that v1 stored
    and LedFx can't use. The set "Stage" has two pads, and "Music" is a
    Spotify integration."""
    for core in running_core(monkeypatch, IDS):
        core.venues = VenueManager(core)
        add_venue(core, "ven_stage00000", "Stage", 1, 2)
        core.venues.add_virtual("ven_stage00000", VirtualId(IDS.bird))
        core.config.integrations += [
            IntegrationEntry(
                id="int_desk000000", type="dmx_input", data={"mappings": [WASH, BROKEN]}
            ),
            IntegrationEntry(
                id="int_mvs1c00000", type="spotify", config={"name": "Music"}
            ),
        ]
        core.integrations = IntegrationManager(core)
        core.integrations.create_from_config(core.config.integrations)
        core.events.fire_event.reset_mock()
        yield core


def desk(client: Client) -> DMXInput:
    return core_of(client).integrations.get_of_type("int_desk000000", DMXInput)


def stored(client: Client) -> list[dict[str, object]]:
    data = core_of(client).config.integrations[0].data
    assert isinstance(data, dict)
    mappings = data["mappings"]
    assert isinstance(mappings, list)
    return mappings


async def listed(client: Client) -> list[dict[str, object]]:
    resp = await client.get(URL)
    assert resp.status == 200, await resp.text()
    mappings: list[dict[str, object]] = await resp.json()
    return mappings


async def created(client: Client, body: object) -> dict[str, object]:
    resp = await client.post(URL, json=body)
    assert resp.status == 201, await resp.text()
    mapping: dict[str, object] = await resp.json()
    return mapping


async def test_the_list(v2_client: Client) -> None:
    wash, broken = await listed(v2_client)
    assert wash == {
        **WASH,
        "id": wash["id"],
        "active": True,
        "universe": 0,
        "pad_set_id": None,
        "strobe_probability": 1.0,
    }
    (error,) = as_list(broken.pop("errors"))
    assert broken == {"type": "unusable", "id": broken["id"], "stored": BROKEN}
    assert as_dict(error)["loc"] == ["stored"]
    assert as_dict(as_dict(error)["params"])["tag"] == "laser"
    in_use = [m["id"] for m in desk(v2_client).get_mappings()]
    assert in_use == [wash["id"], broken["id"]]


def load(client: Client, *mappings: dict[str, object]) -> None:
    """Start "desk" again, with these mappings in config.json."""
    core = core_of(client)
    core.config.integrations[0].data = {"mappings": list(mappings)}
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)


async def test_an_unusable_one_says_why_as_the_refusal_of_a_put_does(
    v2_client: Client,
) -> None:
    """The same fields and texts, so a client shows both the same way."""
    bad = {"universe": -1, "off_threshold": 300}
    load(v2_client, {**STORED_BUTTON, **bad}, WASH)
    shown = (await listed(v2_client))[0]
    errors = [as_dict(error) for error in as_list(shown["errors"])]

    url = f"{URL}/{shown['id']}"
    refusal = await expect_problem(
        await v2_client.put(url, json={**BUTTON, **bad}),
        422,
        "validation",
    )
    assert [error["loc"] for error in errors] == [
        ["stored", "universe"],
        ["stored", "off_threshold"],
    ]
    assert errors == [
        {**error, "loc": ["stored", *error["loc"][1:]]} for error in refusal["errors"]
    ]
    assert (await (await v2_client.get(url)).json()) == shown

    assert (await v2_client.put(url, json=BUTTON)).status == 200
    assert "errors" not in (await listed(v2_client))[0]


async def test_an_unusable_one_shows_no_more_errors_than_a_422(
    v2_client: Client,
) -> None:
    load(v2_client, {"type": "color", "channels": [600] * (MAX_PROBLEM_ERRORS + 1)})
    [shown] = await listed(v2_client)
    assert len(as_list(shown["errors"])) == MAX_PROBLEM_ERRORS


async def test_a_mapping_that_v1_stored_beyond_the_bounds_is_shown_as_stored(
    v2_client: Client,
) -> None:
    """v1 stores what a v2 body refuses, and LedFx uses it."""
    beyond_the_bounds: list[dict[str, object]] = [
        {**WASH, "name": "L" * 200},
        {**STORED_BUTTON, "pad_index": -1},
        {"type": "color", "channels": [3] * 600, "virtual_id": IDS.bird},
    ]
    for mapping in beyond_the_bounds:
        desk(v2_client).create_mapping(mapping)

    resp = await v2_client.get(URL)

    assert resp.status == 200, await resp.text()
    shown = (await resp.json())[2:]
    assert shown[0]["name"] == "L" * 200
    assert shown[1]["pad_index"] == -1
    # Only the first three count.
    assert shown[2]["channels"] == {"r": 3, "g": 3, "b": 3}
    one = await v2_client.get(f"{URL}/{shown[1]['id']}")
    assert (await one.json())["pad_index"] == -1


async def test_create(v2_client: Client) -> None:
    mapping = await created(v2_client, BUTTON)
    assert mapping["id"] != (await listed(v2_client))[0]["id"]
    assert (await listed(v2_client))[-1] == mapping
    assert stored(v2_client)[-1] == {
        **STORED_BUTTON,
        "id": mapping["id"],
        "active": True,
        "universe": 0,
        "on_threshold": 128,
        "off_threshold": 96,
    }
    assert ("integration", "int_desk000000", "changed") in told(v2_client)


@pytest.mark.parametrize(
    ("change", "loc"),
    [
        ({"type": "laser"}, ["body"]),
        ({"channels": {"button": 513}}, ["body", "channels", "button"]),
        ({"channels": {"button": 5, "r": 1}}, ["body", "channels", "r"]),
        ({"channels": [1]}, ["body", "channels"]),
        ({"pad_index": 256}, ["body", "pad_index"]),
        ({"on_threshold": 90}, ["body"]),
        ({"name": "x" * 129}, ["body", "name"]),
        ({"nosuch": 1}, ["body", "nosuch"]),
        ({"trigger": 1}, ["body", "trigger"]),
        ({"id": UNKNOWN}, ["body", "id"]),
        ({"pad_set_id": "nowhere"}, ["body", "pad_set_id"]),
        ({"pad_index": 2}, ["body", "pad_index"]),
        ({"pad_set_id": None}, ["body", "pad_index"]),
    ],
)
async def test_create_refuses_a_bad_body(
    v2_client: Client, change: dict[str, object], loc: list[str | int]
) -> None:
    before = await listed(v2_client)
    resp = await v2_client.post(URL, json={**BUTTON, **change})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == loc
    assert await listed(v2_client) == before


@pytest.mark.parametrize(
    ("settings", "models"),
    [
        (TriggerSettings, (TriggerMappingBody, TriggerMappingView)),
        (ColorSettings, (ColorMappingBody, ColorMappingView)),
        (FixtureSettings, (FixtureMappingBody, FixtureMappingView)),
        (FixtureChannels, (FixtureChannelsBody,)),
    ],
)
def test_v2_has_every_setting_that_ledfx_reads(
    settings: type[BaseModel], models: tuple[type[BaseModel], ...]
) -> None:
    """They are written out, for channels of their own: a new setting goes in
    each."""
    names = {
        "pad_set_id" if name == "venue_id" else name for name in settings.model_fields
    }
    for model in models:
        assert set(model.model_fields) == names


def test_patch_takes_every_setting_of_every_type_but_the_type() -> None:
    bodies = (TriggerMappingBody, ColorMappingBody, FixtureMappingBody)
    channels = (TriggerChannelsBody, ColorChannelsBody, FixtureChannelsBody)
    settings = {name for body in bodies for name in body.model_fields}
    assert set(MappingUpdate.model_fields) == settings - {"type"}
    assert set(MappingChannelsUpdate.model_fields) == {
        name for body in channels for name in body.model_fields
    }


async def test_a_msg_names_no_class_of_ledfx(v2_client: Client) -> None:
    resp = await v2_client.post(URL, json={**BUTTON, "channels": None})
    problem = await expect_problem(resp, 422, "validation")
    assert TriggerChannelsBody.__name__ not in str(problem)


@pytest.mark.parametrize(
    ("body", "missing"),
    [
        ({"type": "trigger"}, [["channels"]]),
        (
            {"type": "color", "channels": {"r": 7}},
            [["channels", "g"], ["channels", "b"]],
        ),
        (
            {"type": "fixture", "channels": {"dimmer": 5}},
            [["channels", "r"], ["channels", "g"], ["channels", "b"]],
        ),
    ],
)
async def test_every_channel_has_to_be_named(
    v2_client: Client, body: dict[str, object], missing: list[list[str]]
) -> None:
    """A default would be another light's channel."""
    resp = await v2_client.post(URL, json={**body, "virtual_id": IDS.bird})
    problem = await expect_problem(resp, 422, "validation")
    found = [e["loc"][1:] for e in problem["errors"] if e["type"] == "missing"]
    assert found == missing


async def test_every_type_names_its_channels(v2_client: Client) -> None:
    """What POST takes is what it answers with; v1 reads its own form."""
    color = {**STORED_COLOR, "channels": {"r": 7, "g": 8, "b": 9}}
    for body in (WASH, BUTTON, color):
        mapping = await created(v2_client, body)
        assert (mapping["type"], mapping["channels"]) == (
            body["type"],
            body["channels"],
        )
    assert [as_stored["channels"] for as_stored in stored(v2_client)[-3:]] == [
        WASH["channels"],
        [5],
        [7, 8, 9],
    ]


async def test_a_fixture_that_v1_stored_with_a_list_of_channels(
    v2_client: Client,
) -> None:
    load(v2_client, {**WASH, "channels": [1, 2, 3, 4]})
    [wash] = await listed(v2_client)
    assert wash["channels"] == WASH["channels"]
    resp = await v2_client.patch(f"{URL}/{wash['id']}", json={"channels": {"r": 9}})
    assert resp.status == 200, await resp.text()
    assert stored(v2_client)[0]["channels"] == {"dimmer": 1, "r": 9, "g": 3, "b": 4}


async def test_patch_switches_it_off_alone(v2_client: Client) -> None:
    """Everything else stays as v1 stored it, also what only its editor reads,
    and what v2 would refuse."""
    from_v1: dict[str, object] = {
        **STORED_BUTTON,
        "name": "L" * 200,
        "pad_index": 9,
        "venue_id": "ven_g0ne000000",
        "channels": [5, 6],
        "_type_field_cache": {"color": 1},
    }
    load(v2_client, from_v1)
    [before] = await listed(v2_client)
    resp = await v2_client.patch(f"{URL}/{before['id']}", json={"active": False})
    assert resp.status == 200, await resp.text()
    assert await resp.json() == {**before, "active": False}
    assert stored(v2_client) == [{**from_v1, "id": before["id"], "active": False}]
    assert ("integration", "int_desk000000", "changed") in told(v2_client)


async def test_patch_changes_what_is_sent(v2_client: Client) -> None:
    load(v2_client, STORED_COLOR)
    [before] = await listed(v2_client)
    url = f"{URL}/{before['id']}"
    changes = {"name": "Hall", "universe": 3, "channels": {"g": 20}}
    resp = await v2_client.patch(url, json=changes)
    assert resp.status == 200, await resp.text()
    shown = await resp.json()
    assert shown == {**before, **changes, "channels": {"r": 7, "g": 20, "b": 9}}
    assert stored(v2_client) == [
        {
            **STORED_COLOR,
            "id": before["id"],
            "name": "Hall",
            "universe": 3,
            "channels": [7, 20, 9],
        }
    ]


async def test_patch_moves_it_from_a_virtual_to_pads(v2_client: Client) -> None:
    wash = (await listed(v2_client))[0]
    lights = {"virtual_id": None, "pad_set_id": "ven_stage00000"}
    resp = await v2_client.patch(f"{URL}/{wash['id']}", json=lights)
    assert resp.status == 200, await resp.text()
    assert await resp.json() == {**wash, **lights}
    [as_stored, _] = stored(v2_client)
    assert as_stored["venue_id"] == "ven_stage00000"
    assert not {"virtual_id", "pad_set_id"} & as_stored.keys()


async def test_a_mapping_is_stored_with_its_keys_in_their_order(
    v2_client: Client,
) -> None:
    """So a change in v2 moves nothing in config.json, nor in what v1 shows."""
    await created(v2_client, BUTTON)
    names = list(stored(v2_client)[-1])
    at = names.index("channels")
    assert names[at : at + 3] == ["channels", "venue_id", "pad_index"]


async def test_a_desk_presses_the_pad_that_a_mapping_names(v2_client: Client) -> None:
    await created(v2_client, BUTTON)
    integration = desk(v2_client)
    for value in (0, 255):
        integration._on_dmx("10.0.0.2", 0, bytes([0, 0, 0, 0, value]))
        integration._process()
    resp = await v2_client.get("/api/v2/pad-sets/ven_stage00000")
    assert (await resp.json())["active_pad_index"] == 1


async def test_patch_lets_go_of_the_lights(v2_client: Client) -> None:
    wash = (await listed(v2_client))[0]
    integration = desk(v2_client)
    for dmx in (bytes(4), bytes([255, 255, 0, 0])):
        integration._on_dmx("10.0.0.2", 0, dmx)
        integration._process()
    bird = core_of(v2_client).virtuals.get(IDS.bird)
    assert bird._dmx_wash is not None
    await v2_client.patch(f"{URL}/{wash['id']}", json={"active": False})
    assert bird._dmx_wash is None


async def test_what_is_there_already_saves_nothing(v2_client: Client) -> None:
    """Also pads that are gone."""
    load(v2_client, {**STORED_BUTTON, "venue_id": "ven_g0ne000000"})
    [button] = await listed(v2_client)
    save = core_of(v2_client).config_store.request_save
    save.reset_mock()
    as_shown = {k: v for k, v in button.items() if k not in ("id", "type")}
    nothing: dict[str, object] = {}
    for body in (nothing, as_shown):
        resp = await v2_client.patch(f"{URL}/{button['id']}", json=body)
        assert resp.status == 200, await resp.text()
        assert await resp.json() == button
    save.assert_not_called()


@pytest.mark.parametrize(
    ("change", "loc"),
    [
        ({"type": "color"}, ["body", "type"]),
        ({"active": None}, ["body", "active"]),
        ({"virtual_id": IDS.bird}, ["body", "virtual_id"]),
        ({"channels": {"r": 3}}, ["body", "channels", "r"]),
        ({"channels": {"button": 513}}, ["body", "channels", "button"]),
        ({"channels": [3]}, ["body", "channels"]),
        ({"pad_index": 2}, ["body", "pad_index"]),
        ({"pad_set_id": None}, ["body", "pad_index"]),
        ({"pad_set_id": "nowhere"}, ["body", "pad_set_id"]),
        ({"on_threshold": 300}, ["body", "on_threshold"]),
        ({"off_threshold": 200}, ["body"]),
    ],
)
async def test_a_refused_patch_changes_nothing(
    v2_client: Client, change: dict[str, object], loc: list[str]
) -> None:
    button = await created(v2_client, BUTTON)
    before = await listed(v2_client)
    resp = await v2_client.patch(f"{URL}/{button['id']}", json=change)
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == loc
    assert await listed(v2_client) == before


async def test_patch_keeps_the_thresholds_apart_beside_what_v1_stored(
    v2_client: Client,
) -> None:
    """A stored pad below 0 stays, and the rule between the two still counts."""
    load(v2_client, {**STORED_BUTTON, "pad_index": -1})
    [before] = await listed(v2_client)
    url = f"{URL}/{before['id']}"
    resp = await v2_client.patch(url, json={"on_threshold": 10})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body"]
    assert await listed(v2_client) == [before]

    thresholds = {"on_threshold": 10, "off_threshold": 5}
    resp = await v2_client.patch(url, json=thresholds)
    assert resp.status == 200, await resp.text()
    assert await resp.json() == {**before, **thresholds}


async def test_an_unusable_one_can_not_be_patched(v2_client: Client) -> None:
    broken = (await listed(v2_client))[1]
    resp = await v2_client.patch(f"{URL}/{broken['id']}", json={"active": False})
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["message"]["key"] == "dmx_mapping_not_usable"


async def test_a_fixture_has_only_its_four_channels(v2_client: Client) -> None:
    channels = {"dimmer": 1, "r": 2, "g": 3, "b": 4, "w": 5}
    resp = await v2_client.post(URL, json={**WASH, "channels": channels})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "channels", "w"]


@pytest.mark.parametrize("stored", ["  Old ", "  ", "a\nb"])
async def test_a_stored_name_stays_when_something_else_changes(
    v2_client: Client, stored: str
) -> None:
    load(v2_client, {**STORED_BUTTON, "name": stored})
    [button] = await listed(v2_client)
    resp = await v2_client.patch(f"{URL}/{button['id']}", json={"active": False})
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["name"] == stored


@pytest.mark.parametrize(
    "mapping",
    [
        BUTTON,
        WASH,
        {"type": "color", "channels": {"r": 1, "g": 2, "b": 3}, "virtual_id": IDS.bird},
    ],
)
async def test_a_blank_name_is_none(
    v2_client: Client, mapping: dict[str, object]
) -> None:
    assert (await created(v2_client, {**mapping, "name": " Old "}))["name"] == "Old"
    assert (await created(v2_client, {**mapping, "name": "  "}))["name"] is None


async def test_a_light_must_be_there(v2_client: Client) -> None:
    resp = await v2_client.post(URL, json={**WASH, "virtual_id": "nosuch"})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "virtual_id"]
    assert problem["message"] == {"key": "light_id_unknown", "params": {"id": "nosuch"}}
    resp = await v2_client.post(URL, json={**WASH, "pad_set_id": "nosuch"})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["message"] == {
        "key": "pad_set_id_unknown",
        "params": {"id": "nosuch"},
    }


@pytest.mark.parametrize(
    ("gone", "change"),
    [
        ({"virtual_id": "vrt_g0ne000000"}, {"pad_set_id": "ven_stage00000"}),
        ({"venue_id": "ven_g0ne000000"}, {"virtual_id": IDS.bird}),
    ],
)
async def test_patch_checks_only_the_lights_that_it_changes(
    v2_client: Client, gone: dict[str, object], change: dict[str, object]
) -> None:
    load(v2_client, {**STORED_COLOR, "virtual_id": None, **gone})
    [color] = await listed(v2_client)
    resp = await v2_client.patch(f"{URL}/{color['id']}", json=change)
    assert resp.status == 200, await resp.text()
    assert await resp.json() == {**color, **change}


async def test_a_pad_of_a_set_that_is_gone_is_refused(v2_client: Client) -> None:
    load(v2_client, {**STORED_BUTTON, "venue_id": "ven_g0ne000000"})
    [button] = await listed(v2_client)
    resp = await v2_client.patch(f"{URL}/{button['id']}", json={"pad_index": 0})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "pad_index"]
    assert problem["message"] == {
        "key": "pad_set_id_unknown",
        "params": {"id": "ven_g0ne000000"},
    }


async def test_replace_keeps_the_id_and_lets_go_of_the_lights(
    v2_client: Client,
) -> None:
    wash_id = (await listed(v2_client))[0]["id"]
    integration = desk(v2_client)
    for dmx in (bytes(4), bytes([255, 255, 0, 0])):
        integration._on_dmx("10.0.0.2", 0, dmx)
        integration._process()
    bird = core_of(v2_client).virtuals.get(IDS.bird)
    assert bird._dmx_wash is not None
    resp = await v2_client.put(f"{URL}/{wash_id}", json=BUTTON)
    assert resp.status == 200, await resp.text()
    replaced = await resp.json()
    assert replaced["id"] == wash_id
    assert replaced["type"] == "trigger"
    assert (await v2_client.get(f"{URL}/{wash_id}")).status == 200
    assert bird._dmx_wash is None


async def test_an_unusable_one_can_be_replaced_or_deleted(v2_client: Client) -> None:
    broken_id = (await listed(v2_client))[1]["id"]
    resp = await v2_client.put(f"{URL}/{broken_id}", json=BUTTON)
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["type"] == "trigger"
    resp = await v2_client.delete(f"{URL}/{broken_id}")
    assert resp.status == 204
    assert len(await listed(v2_client)) == 1


async def test_delete(v2_client: Client) -> None:
    wash_id = (await listed(v2_client))[0]["id"]
    assert (await v2_client.delete(f"{URL}/{wash_id}")).status == 204
    assert [m["id"] for m in await listed(v2_client)] != [wash_id]
    assert core_of(v2_client).virtuals.get(IDS.bird) is not None
    for resp in (
        await v2_client.get(f"{URL}/{wash_id}"),
        await v2_client.delete(f"{URL}/{wash_id}"),
        await v2_client.put(f"{URL}/{wash_id}", json=WASH),
        await v2_client.patch(f"{URL}/{wash_id}", json={"active": False}),
    ):
        await expect_problem(resp, 404, "not-found")


@pytest.mark.parametrize(
    "url",
    [
        "/api/v2/integrations/int_mvs1c00000/mappings",
        "/api/v2/integrations/int_n0svch0000/mappings",
        "/api/v2/integrations/int_mvs1c00000/dmx",
    ],
)
async def test_only_a_dmx_input_has_them(v2_client: Client, url: str) -> None:
    await expect_problem(await v2_client.get(url), 404, "not-found")


async def test_safe_mode_refuses_every_change(v2_client: Client) -> None:
    wash_id = (await listed(v2_client))[0]["id"]
    before = await listed(v2_client)
    enter_safe_mode(core_of(v2_client))
    for resp in (
        await v2_client.post(URL, json=BUTTON),
        await v2_client.put(f"{URL}/{wash_id}", json=BUTTON),
        await v2_client.patch(f"{URL}/{wash_id}", json={"active": False}),
        await v2_client.delete(f"{URL}/{wash_id}"),
    ):
        await expect_problem(resp, 409, "safe-mode")
    assert await listed(v2_client) == before


async def test_the_dmx_it_hears(v2_client: Client) -> None:
    resp = await v2_client.get("/api/v2/integrations/int_desk000000/dmx")
    assert await resp.json() == {"universes": []}
    integration = desk(v2_client)
    integration._on_dmx("10.0.0.2", 3, bytes([1, 2, 3]))
    integration._on_dmx("10.0.0.2", 0, bytes([4]))
    resp = await v2_client.get("/api/v2/integrations/int_desk000000/dmx")
    assert await resp.json() == {
        "universes": [
            {"universe": 0, "values": [4]},
            {"universe": 3, "values": [1, 2, 3]},
        ]
    }


async def test_v1_and_v2_name_the_same_mappings(v2_client: Client) -> None:
    """v1 goes by the place in the list, and shows the id."""
    core = core_of(v2_client)
    v1 = DMXInputEndpoint(core)
    mapping = await created(v2_client, BUTTON)
    shown_in_v1 = (await v1.get("int_desk000000")).text
    assert shown_in_v1 is not None
    assert str(mapping["id"]) in shown_in_v1
    desk(v2_client).update_mapping(str(mapping["id"]), WASH)
    assert (await listed(v2_client))[-1]["id"] == mapping["id"]


async def test_the_ids_stay_when_the_settings_change(v2_client: Client) -> None:
    """The desk's mappings were added to config.json without ids."""
    before = await (await v2_client.get(URL)).json()
    resp = await v2_client.patch(
        "/api/v2/integrations/int_desk000000", json={"config": {"name": "Lights"}}
    )
    assert resp.status == 200, await resp.text()
    assert await (await v2_client.get(URL)).json() == before
