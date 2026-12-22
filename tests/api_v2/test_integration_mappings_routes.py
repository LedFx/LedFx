"""/api/v2/integrations/{integration_id}/mappings and /dmx: the mappings of a
DMX input, and what it hears."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.api.integration_dmx_input import DMXInputEndpoint
from ledfx.api.v2.core.problem import MAX_PROBLEM_ERRORS
from ledfx.api.v2.models.dmx_input import FixtureMappingBody
from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.jsonshape import as_dict, as_list
from ledfx.configuration.models import IntegrationEntry
from ledfx.integrations import IntegrationManager
from ledfx.integrations.dmx_input import DMXInput, FixtureSettings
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
    "channels": [5],
    "venue_id": "ven_stage00000",
    "pad_index": 1,
}
# As v1 stores it: LedFx can't use it, and the editor's own key stays.
BROKEN: dict[str, object] = {"type": "laser", "_type_field_cache": {}}
UNKNOWN = "dmx_0000000000"


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """The DMX input "desk" has a wash on "dj bird" and a mapping that v1 stored
    and LedFx can't use. The venue "Stage" has two pads, and "Music" is a
    Spotify integration."""
    for core in running_core(monkeypatch, IDS):
        core.venues = VenueManager(core)
        add_venue(core, "ven_stage00000", "Stage", 1, 2)
        core.venues.add_virtual("ven_stage00000", VirtualIdStr(IDS.bird))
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
        "venue_id": None,
        "strobe_probability": 1.0,
    }
    (error,) = as_list(broken.pop("errors"))
    assert broken == {"id": broken["id"], "stored": BROKEN, "usable": False}
    assert as_dict(error)["loc"] == ["stored"]
    assert "'laser'" in str(as_dict(error)["msg"])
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
    bad = {**BUTTON, "channels": [600], "off_threshold": 300}
    load(v2_client, bad, WASH)
    shown = (await listed(v2_client))[0]
    errors = [as_dict(error) for error in as_list(shown["errors"])]

    url = f"{URL}/{shown['id']}"
    refusal = await expect_problem(
        await v2_client.put(url, json=bad), 422, "validation"
    )
    assert [error["loc"] for error in errors] == [
        ["stored", "trigger", "channels", 0],
        ["stored", "trigger", "off_threshold"],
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
        {**BUTTON, "pad_index": -1},
        {"type": "color", "channels": [1] * 600, "virtual_id": IDS.bird},
    ]
    for mapping in beyond_the_bounds:
        desk(v2_client).add_mapping(mapping)

    resp = await v2_client.get(URL)

    assert resp.status == 200, await resp.text()
    shown = (await resp.json())[2:]
    assert shown[0]["name"] == "L" * 200
    assert shown[1]["pad_index"] == -1
    assert len(shown[2]["channels"]) == 600
    one = await v2_client.get(f"{URL}/{shown[1]['id']}")
    assert (await one.json())["pad_index"] == -1


async def test_create(v2_client: Client) -> None:
    mapping = await created(v2_client, BUTTON)
    assert mapping["id"] != (await listed(v2_client))[0]["id"]
    assert (await listed(v2_client))[-1] == mapping
    assert stored(v2_client)[-1] == {
        **BUTTON,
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
        ({"channels": [513]}, ["body", "trigger", "channels", 0]),
        ({"channels": []}, ["body", "trigger", "channels"]),
        ({"channels": [1] * 513}, ["body", "trigger", "channels"]),
        ({"pad_index": 256}, ["body", "trigger", "pad_index"]),
        ({"on_threshold": 90}, ["body", "trigger"]),
        ({"name": "x" * 129}, ["body", "trigger", "name"]),
        ({"nosuch": 1}, ["body", "trigger", "nosuch"]),
        ({"id": UNKNOWN}, ["body", "trigger", "id"]),
        ({"venue_id": "nowhere"}, ["body", "venue_id"]),
        ({"pad_index": 2}, ["body", "pad_index"]),
        ({"venue_id": None}, ["body", "pad_index"]),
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


def test_a_fixture_body_has_the_settings_of_a_fixture() -> None:
    """It is written out, to close its channels: a new setting goes in both."""
    assert set(FixtureMappingBody.model_fields) == set(FixtureSettings.model_fields)


async def test_a_fixture_has_only_its_four_channels(v2_client: Client) -> None:
    channels = {"dimmer": 1, "r": 2, "g": 3, "b": 4, "w": 5}
    resp = await v2_client.post(URL, json={**WASH, "channels": channels})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "fixture", "channels", "w"]


async def test_a_light_must_be_there(v2_client: Client) -> None:
    resp = await v2_client.post(URL, json={**WASH, "virtual_id": "nosuch"})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "virtual_id"]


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
