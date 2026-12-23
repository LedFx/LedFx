"""Pausing the DMX input through v2: all of it, a set of pads or a virtual."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import IntegrationEntry
from ledfx.events import Resource
from ledfx.integrations import IntegrationManager
from ledfx.integrations.dmx_input import DMXInput
from ledfx.venues import VenueManager
from tests.api_v2.virtuals_client import (
    BIRD,
    IDS,
    Client,
    V,
    core_of,
    expect_problem,
    told,
)
from tests.test_utilities.dmx_mappings import id_at
from tests.test_utilities.virtuals_core import add_venue, enter_safe_mode, running_core

STAGE = "/api/v2/pad-sets/ven_stage00000"
BAR = "/api/v2/pad-sets/ven_bar0000000"
DESK = "/api/v2/integrations/int_desk000000"
MUSIC = "/api/v2/integrations/int_mvs1c00000"
MATRIX = f"{V}/{IDS.matrix}"
WASH: dict[str, object] = {
    "name": "Wash",
    "type": "fixture",
    "channels": {"dimmer": 1, "r": 2, "g": 3, "b": 4},
    "virtual_id": IDS.bird,
}
PAUSE = {"dmx_paused": True}
RESUME = {"dmx_paused": False}


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """The DMX input "desk" controls "dj bird", which is in the venue "stage".
    The venue "Bar" is empty, and "Music" is a Spotify integration."""
    for core in running_core(monkeypatch, IDS):
        core.venues = VenueManager(core)
        add_venue(core, "ven_stage00000", "Stage", 1, 2)
        core.venues.add_virtual("ven_stage00000", VirtualIdStr(IDS.bird))
        add_venue(core, "ven_bar0000000", "Bar", 1, 1)
        core.config.integrations += [
            IntegrationEntry(
                id="int_desk000000", type="dmx_input", data={"mappings": [WASH]}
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


async def shown(client: Client, path: str) -> dict[str, object]:
    resp = await client.get(path)
    assert resp.status == 200, await resp.text()
    body: dict[str, object] = await resp.json()
    return body


async def patch(client: Client, path: str, body: object) -> dict[str, object]:
    resp = await client.patch(path, json=body)
    assert resp.status == 200, await resp.text()
    answer: dict[str, object] = await resp.json()
    answer.pop("switched_off", None)  # only a light's answer has it
    assert await shown(client, path) == answer
    return answer


def is_stored_as_paused(client: Client, path: str) -> object:
    """In config.json, where a v1 pause is stored too."""
    core = core_of(client)
    if path == DESK:
        return core.config.integrations[0].data["paused"]
    if path == STAGE:
        return core.config.venues["ven_stage00000"].paused
    return core.virtuals.get(IDS.bird).entry.dmx_paused


@pytest.mark.parametrize(
    ("path", "resource"),
    [
        (DESK, ("integration", "int_desk000000")),
        (STAGE, ("pad_set", "ven_stage00000")),
        (BIRD, ("virtual", IDS.bird)),
    ],
)
async def test_a_pause_is_shown_stored_and_told_once(
    v2_client: Client, path: str, resource: tuple[str, str]
) -> None:
    assert (await shown(v2_client, path))["dmx_paused"] is False
    for body, paused in ((PAUSE, True), (RESUME, False)):
        for _ in range(2):  # the second one changes nothing
            assert (await patch(v2_client, path, body))["dmx_paused"] is paused
        assert is_stored_as_paused(v2_client, path) is paused
        assert told(v2_client) == [(*resource, "changed")]
        core_of(v2_client).events.fire_event.reset_mock()


async def test_what_the_dmx_input_controls(v2_client: Client) -> None:
    for path, mapped in ((BIRD, True), (MATRIX, False), (STAGE, True), (BAR, False)):
        assert (await shown(v2_client, path))["dmx_mapped"] is mapped
    virtuals = await (await v2_client.get(V)).json()
    assert [v["id"] for v in virtuals if v["dmx_mapped"]] == [IDS.bird]


async def test_pausing_a_venue_clears_the_pad_that_is_on(v2_client: Client) -> None:
    await v2_client.put(f"{STAGE}/active-pad", json={"pad_index": 1})
    assert (await patch(v2_client, STAGE, PAUSE))["active_pad_index"] is None
    assert (await shown(v2_client, BIRD))["color_override"] is None


async def test_a_virtual_that_joins_as_the_venue_is_paused_gets_no_colour(
    v2_client: Client,
) -> None:
    await v2_client.put(f"{STAGE}/active-pad", json={"pad_index": 1})
    await patch(v2_client, STAGE, {**PAUSE, "virtual_ids": [IDS.bird, IDS.matrix]})
    for path in (BIRD, MATRIX):
        assert (await shown(v2_client, path))["color_override"] is None


async def test_a_pause_with_other_changes(v2_client: Client) -> None:
    mappings = desk(v2_client).get_mappings()
    changed = await patch(v2_client, DESK, {**PAUSE, "config": {"name": "Lights"}})
    assert (changed["name"], changed["dmx_paused"]) == ("Lights", True)
    assert desk(v2_client).get_mappings() == mappings
    changed = await patch(v2_client, BIRD, {**PAUSE, "active": False})
    assert (changed["active"], changed["dmx_paused"]) == (False, True)
    changed = await patch(v2_client, STAGE, {**PAUSE, "name": "Main"})
    assert (changed["name"], changed["dmx_paused"]) == ("Main", True)


@pytest.mark.parametrize(
    ("path", "refused"),
    [
        (DESK, {"config": {"port": 0}}),
        (DESK, {"config": {"name": "Music"}}),
        (STAGE, {"virtual_ids": ["ghost"]}),
        (BIRD, {"config": {"frequency_min": 900, "frequency_max": 100}}),
        (BIRD, {"dmx_paused": None}),
    ],
)
async def test_a_refused_change_pauses_nothing(
    v2_client: Client, path: str, refused: dict[str, object]
) -> None:
    resp = await v2_client.patch(path, json={**PAUSE, **refused})
    assert 400 <= resp.status < 500, await resp.text()
    assert (await shown(v2_client, path))["dmx_paused"] is False


@pytest.mark.parametrize("body", [PAUSE, RESUME])
async def test_only_a_dmx_input_can_be_paused(
    v2_client: Client, body: dict[str, object]
) -> None:
    before = await shown(v2_client, MUSIC)
    assert before["dmx_paused"] is None
    resp = await v2_client.patch(MUSIC, json={**body, "config": {"name": "Other"}})
    problem = await expect_problem(resp, 422, "validation")
    assert [error["loc"] for error in problem["errors"]] == [["body", "dmx_paused"]]
    assert await shown(v2_client, MUSIC) == before


@pytest.mark.parametrize("path", [DESK, STAGE, BIRD])
async def test_safe_mode_refuses_a_pause(v2_client: Client, path: str) -> None:
    enter_safe_mode(core_of(v2_client))
    await expect_problem(await v2_client.patch(path, json=PAUSE), 409, "safe-mode")
    assert (await shown(v2_client, path))["dmx_paused"] is False


# Who is told that dmx_mapped changed


BIRD_AND_STAGE = [
    ("virtual", IDS.bird, "changed"),
    ("pad_set", "ven_stage00000", "changed"),
]


def told_of_lights(client: Client) -> list[tuple[object, ...]]:
    """What was told apart from the DMX input's own change, which each change of
    a mapping is."""
    return [notice for notice in told(client) if notice[0] != Resource.INTEGRATION]


async def test_a_mapping_tells_of_the_lights_it_takes_and_leaves(
    v2_client: Client,
) -> None:
    fire_event = core_of(v2_client).events.fire_event
    integration = desk(v2_client)
    integration.update_mapping(
        id_at(integration, 0), {**WASH, "virtual_id": IDS.matrix}
    )
    assert told_of_lights(v2_client) == [
        ("virtual", IDS.bird, "changed"),
        ("virtual", IDS.matrix, "changed"),
        ("pad_set", "ven_stage00000", "changed"),
    ]
    fire_event.reset_mock()
    integration.create_mapping({**WASH, "virtual_id": IDS.matrix})
    integration.remove_mapping(id_at(integration, 1))
    assert told_of_lights(v2_client) == []  # another one still controls it
    integration.remove_mapping(id_at(integration, 0))
    assert told_of_lights(v2_client) == [("virtual", IDS.matrix, "changed")]


async def test_a_deleted_dmx_input_leaves_its_lights(v2_client: Client) -> None:
    assert (await v2_client.delete(DESK)).status == 204
    assert told(v2_client) == [
        ("integration", "int_desk000000", "removed"),
        *BIRD_AND_STAGE,
    ]
    assert (await shown(v2_client, BIRD))["dmx_mapped"] is False


async def test_a_mapping_that_is_added_tells_of_its_light(v2_client: Client) -> None:
    desk(v2_client).create_mapping({**WASH, "virtual_id": IDS.matrix})
    assert told_of_lights(v2_client) == [("virtual", IDS.matrix, "changed")]


async def test_a_mapping_of_an_unknown_light_tells_of_nothing(
    v2_client: Client,
) -> None:
    integration = desk(v2_client)
    integration.create_mapping({**WASH, "virtual_id": "nosuch"})
    integration.create_mapping(
        {"type": "color", "channels": [1, 2, 3], "venue_id": "nowhere"}
    )
    integration.remove_mapping(id_at(integration, 2))
    integration.remove_mapping(id_at(integration, 1))
    assert told_of_lights(v2_client) == []


async def test_a_dmx_input_that_is_stopping_controls_nothing(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A virtual that leaves its venue meanwhile is told of too."""
    integration = desk(v2_client)
    integration.update_mapping(
        id_at(integration, 0),
        {"type": "color", "channels": [1, 2, 3], "venue_id": "ven_stage00000"},
    )
    core = core_of(v2_client)

    async def stopping() -> None:
        core.venues.update("ven_stage00000", virtual_ids=[])

    monkeypatch.setattr(integration, "_active", True)
    monkeypatch.setattr(integration, "deactivate_and_wait", stopping)
    core.events.fire_event.reset_mock()
    assert (await v2_client.delete(DESK)).status == 204
    assert ("virtual", IDS.bird, "changed") in told(v2_client)


async def test_a_virtual_that_joins_a_controlled_venue_is_told_of(
    v2_client: Client,
) -> None:
    desk(v2_client).update_mapping(
        id_at(desk(v2_client), 0),
        {"type": "color", "channels": [1, 2, 3], "venue_id": "ven_stage00000"},
    )
    core_of(v2_client).events.fire_event.reset_mock()
    await patch(v2_client, STAGE, {"virtual_ids": [IDS.bird, IDS.matrix]})
    assert ("virtual", IDS.matrix, "changed") in told(v2_client)
    assert (await shown(v2_client, MATRIX))["dmx_mapped"] is True
    core_of(v2_client).events.fire_event.reset_mock()
    assert (await v2_client.delete(STAGE)).status == 204
    assert {(r, i) for r, i, _ in told(v2_client)} == {
        ("pad_set", "ven_stage00000"),
        ("virtual", IDS.bird),
        ("virtual", IDS.matrix),
    }
    assert ("pad_set", "ven_stage00000", "changed") not in told(v2_client)


async def test_a_virtual_that_a_new_venue_takes_from_a_controlled_one_is_told_of(
    v2_client: Client,
) -> None:
    desk(v2_client).update_mapping(
        id_at(desk(v2_client), 0),
        {"type": "color", "channels": [1, 2, 3], "venue_id": "ven_stage00000"},
    )
    core_of(v2_client).events.fire_event.reset_mock()
    body = {"name": "Hall", "virtual_ids": [IDS.bird], "move": True}
    resp = await v2_client.post("/api/v2/pad-sets", json=body)
    assert resp.status == 201, await resp.text()
    assert ("virtual", IDS.bird, "changed") in told(v2_client)
    assert (await shown(v2_client, BIRD))["dmx_mapped"] is False
