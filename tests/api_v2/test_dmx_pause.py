"""Pausing the DMX input through v2: all of it, a venue or a virtual."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import IntegrationEntry
from ledfx.integrations import IntegrationManager
from ledfx.integrations.dmx_input import DMXInput
from ledfx.venues import VenueManager
from tests.api_v2.virtuals_client import BIRD, Client, V, core_of, expect_problem, told
from tests.test_utilities.virtuals_core import enter_safe_mode, running_core

STAGE = "/api/v2/venues/stage"
BAR = "/api/v2/venues/bar"
DESK = "/api/v2/integrations/desk"
MUSIC = "/api/v2/integrations/music"
MATRIX = f"{V}/matrix"
WASH: dict[str, object] = {
    "name": "Wash",
    "type": "fixture",
    "channels": {"dimmer": 1, "r": 2, "g": 3, "b": 4},
    "virtual_id": "dj bird",
}
PAUSE = {"dmx_paused": True}
RESUME = {"dmx_paused": False}


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """The DMX input "desk" controls "dj bird", which is in the venue "stage".
    The venue "bar" is empty, and "music" is a Spotify integration."""
    for core in running_core(monkeypatch):
        core.venues = VenueManager(core)
        core.venues.create("Stage", rows=1, cols=2)
        core.venues.add_virtual("stage", VirtualIdStr("dj bird"))
        core.venues.create("Bar", rows=1, cols=1)
        core.config.integrations += [
            IntegrationEntry(id="desk", type="dmx_input", data={"mappings": [WASH]}),
            IntegrationEntry(id="music", type="spotify", config={"name": "Music"}),
        ]
        core.integrations = IntegrationManager(core)
        core.integrations.create_from_config(core.config.integrations)
        core.events.fire_event.reset_mock()
        yield core


def desk(client: Client) -> DMXInput:
    return core_of(client).integrations.get_of_type("desk", DMXInput)


async def shown(client: Client, path: str) -> dict[str, object]:
    resp = await client.get(path)
    assert resp.status == 200, await resp.text()
    body: dict[str, object] = await resp.json()
    return body


async def patch(client: Client, path: str, body: object) -> dict[str, object]:
    resp = await client.patch(path, json=body)
    assert resp.status == 200, await resp.text()
    answer: dict[str, object] = await resp.json()
    assert await shown(client, path) == answer
    return answer


def is_stored_as_paused(client: Client, path: str) -> object:
    """In config.json, where a v1 pause is stored too."""
    core = core_of(client)
    if path == DESK:
        return core.config.integrations[0].data["paused"]
    if path == STAGE:
        return core.config.venues["stage"].paused
    return core.virtuals.get("dj bird").entry.dmx_paused


@pytest.mark.parametrize(
    ("path", "resource"),
    [
        (DESK, ("integration", "desk")),
        (STAGE, ("venue", "stage")),
        (BIRD, ("virtual", "dj bird")),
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
    assert [v["id"] for v in virtuals if v["dmx_mapped"]] == ["dj bird"]


async def test_pausing_a_venue_clears_the_pad_that_is_on(v2_client: Client) -> None:
    await v2_client.put(f"{STAGE}/override", json={"pad_index": 1})
    assert (await patch(v2_client, STAGE, PAUSE))["active_pad"] is None
    assert (await shown(v2_client, BIRD))["color_override"] is None


async def test_a_virtual_that_joins_as_the_venue_is_paused_gets_no_colour(
    v2_client: Client,
) -> None:
    await v2_client.put(f"{STAGE}/override", json={"pad_index": 1})
    await patch(v2_client, STAGE, {**PAUSE, "virtual_ids": ["dj bird", "matrix"]})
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


BIRD_AND_STAGE = [("virtual", "dj bird", "changed"), ("venue", "stage", "changed")]


async def test_a_mapping_tells_of_the_lights_it_takes_and_leaves(
    v2_client: Client,
) -> None:
    fire_event = core_of(v2_client).events.fire_event
    integration = desk(v2_client)
    integration.replace_mapping(0, {**WASH, "virtual_id": "matrix"})
    assert told(v2_client) == [
        ("virtual", "dj bird", "changed"),
        ("virtual", "matrix", "changed"),
        ("venue", "stage", "changed"),
    ]
    fire_event.reset_mock()
    integration.add_mapping({**WASH, "virtual_id": "matrix"})
    integration.delete_mapping(1)
    assert told(v2_client) == []  # another one still controls it
    integration.delete_mapping(0)
    assert told(v2_client) == [("virtual", "matrix", "changed")]


async def test_a_deleted_dmx_input_leaves_its_lights(v2_client: Client) -> None:
    assert (await v2_client.delete(DESK)).status == 204
    assert told(v2_client) == [("integration", "desk", "removed"), *BIRD_AND_STAGE]
    assert (await shown(v2_client, BIRD))["dmx_mapped"] is False


async def test_a_mapping_that_is_added_tells_of_its_light(v2_client: Client) -> None:
    desk(v2_client).add_mapping({**WASH, "virtual_id": "matrix"})
    assert told(v2_client) == [("virtual", "matrix", "changed")]


async def test_a_mapping_of_an_unknown_light_tells_of_nothing(
    v2_client: Client,
) -> None:
    integration = desk(v2_client)
    integration.add_mapping({**WASH, "virtual_id": "nosuch"})
    integration.add_mapping(
        {"type": "color", "channels": [1, 2, 3], "venue_id": "nowhere"}
    )
    integration.delete_mapping(2)
    integration.delete_mapping(1)
    assert told(v2_client) == []


async def test_a_dmx_input_that_is_stopping_controls_nothing(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A virtual that leaves its venue meanwhile is told of too."""
    integration = desk(v2_client)
    integration.replace_mapping(
        0, {"type": "color", "channels": [1, 2, 3], "venue_id": "stage"}
    )
    core = core_of(v2_client)

    async def stopping() -> None:
        core.venues.update("stage", virtual_ids=[])

    monkeypatch.setattr(integration, "_active", True)
    monkeypatch.setattr(integration, "deactivate_and_wait", stopping)
    core.events.fire_event.reset_mock()
    assert (await v2_client.delete(DESK)).status == 204
    assert ("virtual", "dj bird", "changed") in told(v2_client)


async def test_a_virtual_that_joins_a_controlled_venue_is_told_of(
    v2_client: Client,
) -> None:
    desk(v2_client).replace_mapping(
        0, {"type": "color", "channels": [1, 2, 3], "venue_id": "stage"}
    )
    core_of(v2_client).events.fire_event.reset_mock()
    await patch(v2_client, STAGE, {"virtual_ids": ["dj bird", "matrix"]})
    assert ("virtual", "matrix", "changed") in told(v2_client)
    assert (await shown(v2_client, MATRIX))["dmx_mapped"] is True
    core_of(v2_client).events.fire_event.reset_mock()
    assert (await v2_client.delete(STAGE)).status == 204
    assert {(r, i) for r, i, _ in told(v2_client)} == {
        ("venue", "stage"),
        ("virtual", "dj bird"),
        ("virtual", "matrix"),
    }
    assert ("venue", "stage", "changed") not in told(v2_client)


async def test_a_virtual_that_a_new_venue_takes_from_a_controlled_one_is_told_of(
    v2_client: Client,
) -> None:
    desk(v2_client).replace_mapping(
        0, {"type": "color", "channels": [1, 2, 3], "venue_id": "stage"}
    )
    core_of(v2_client).events.fire_event.reset_mock()
    body = {"name": "Hall", "virtual_ids": ["dj bird"], "move": True}
    resp = await v2_client.post("/api/v2/venues", json=body)
    assert resp.status == 201, await resp.text()
    assert ("virtual", "dj bird", "changed") in told(v2_client)
    assert (await shown(v2_client, BIRD))["dmx_mapped"] is False
