"""/api/v2/integrations/{integration_id}/listeners, /event-types and /widgets
over the real QLC+ integration, with a stand-in for its connection."""

import copy
from collections.abc import Callable
from typing import NotRequired, TypedDict
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import JsonValue

from ledfx.api.integration_qlc import QLCEndpoint
from ledfx.events import EffectClearedEvent, Events, SceneActivatedEvent
from ledfx.ids import IdKind, is_id
from ledfx.integrations import IntegrationManager
from ledfx.integrations.qlc import QLC
from ledfx.scenes import SceneManager
from tests.api_v2.virtuals_client import IDS, Client, core_of, expect_problem
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import enter_safe_mode

DESK = "/api/v2/integrations/int_desk000000"
URL = f"{DESK}/listeners"
NAN = float("nan")
CONFIG: dict[str, object] = {
    "scenes": {"scn_party00000": {"name": "Party", "virtuals": {}}},
    "integrations": [
        {
            "id": "int_desk000000",
            "type": "qlc",
            "config": {"name": "Desk"},
            "data": [
                ["effect_set", {"effect_type": "rainbow"}, True, {"1": 255}],
                # As v1 stores what its caller sends.
                ["effect_cleared", None, False, {"2": "on", "x": 300, "4": NAN}],
            ],
        },
        {"id": "int_mvs1c00000", "type": "spotify", "config": {"name": "Music"}},
        {"id": "int_01d0000000", "type": "gone", "config": {"name": "Old"}},
    ],
}
PARTY = {
    "event_type": "scene_activated",
    "filters": [{"name": "scene_id", "value": "scn_party00000"}],
    "values": [{"widget_id": "3", "value": 128}],
}


OFFERED = PARTY["filters"]


class ListenerJson(TypedDict):
    id: str
    event_type: str
    filters: list[dict[str, str]]
    values: list[dict[str, object]]
    active: bool


class FilterJson(TypedDict):
    name: str
    choices: list[dict[str, str]]


class EventTypeJson(TypedDict):
    type: str
    name: NotRequired[str]
    filters: list[FilterJson]


def run_at_once(run: Callable[..., None], *args: object) -> None:
    """For the loop: an event then reaches its listeners before it returns."""
    run(*args)


@pytest.fixture
def v2_ledfx() -> MagicMock:
    core = fake_ledfx(CONFIG)
    core.events = Events(core)
    core.loop.call_soon_threadsafe.side_effect = run_at_once
    core.scenes = SceneManager(core)
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)
    return core


def qlc_of(client: Client) -> QLC:
    integration = core_of(client).integrations.get("int_desk000000")
    assert isinstance(integration, QLC)
    return integration


def stored(client: Client) -> object:
    return core_of(client).config.integrations[0].data


def restart(client: Client) -> None:
    core = core_of(client)
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)


async def listed(client: Client) -> list[ListenerJson]:
    resp = await client.get(URL)
    assert resp.status == 200, await resp.text()
    listeners: list[ListenerJson] = await resp.json()
    return listeners


async def url_of(client: Client, event_type: str) -> str:
    for listener in await listed(client):
        if listener["event_type"] == event_type:
            return f"{URL}/{listener['id']}"
    raise AssertionError(f"no listener to {event_type}")


async def created(client: Client, body: object) -> ListenerJson:
    resp = await client.post(URL, json=body)
    assert resp.status == 201, await resp.text()
    listener: ListenerJson = await resp.json()
    return listener


# Listeners


async def test_the_list(v2_client: Client) -> None:
    """v1 stored a number for each widget, or anything else: what QLC+ reads in
    it is shown."""
    rainbow, cleared = await listed(v2_client)
    assert rainbow == {
        "id": rainbow["id"],
        "event_type": "effect_set",
        "filters": [{"name": "effect_type", "value": "rainbow"}],
        "values": [{"widget_id": "1", "value": 255, "action": None}],
        "active": True,
    }
    assert cleared == {
        "id": cleared["id"],
        "event_type": "effect_cleared",
        "filters": [],
        "values": [
            {"widget_id": "2", "value": 0, "action": None},
            {"widget_id": "x", "value": 44, "action": None},
            {"widget_id": "4", "value": 0, "action": None},
        ],
        "active": False,
    }
    assert rainbow["id"] != cleared["id"]


async def test_create(v2_client: Client) -> None:
    listener = await created(v2_client, PARTY)
    shown = [{"widget_id": "3", "value": 128, "action": None}]
    assert listener == {"id": listener["id"], **PARTY, "values": shown, "active": True}
    assert (await listed(v2_client))[-1] == listener
    data = stored(v2_client)
    assert isinstance(data, list)
    assert data[-1] == [
        "scene_activated",
        {"scene_id": "scn_party00000"},
        True,
        {"3": 128},
        listener["id"],
    ]


ACTIONS: list[dict[str, object]] = [
    {"widget_id": "3", "value": None, "action": "press"},
    {"widget_id": "4", "value": None, "action": "release"},
    {"widget_id": "5", "value": 0, "action": None},
    {"widget_id": "6", "value": None, "action": "on"},
    {"widget_id": "7", "value": None, "action": "off"},
]


async def test_an_answer_has_the_values_and_actions_that_were_sent(
    v2_client: Client,
) -> None:
    without_nulls = [
        {name: value for name, value in item.items() if value is not None}
        for item in ACTIONS
    ]
    listener = await created(v2_client, {**PARTY, "values": without_nulls})
    assert listener["values"] == ACTIONS
    restart(v2_client)
    assert (await listed(v2_client))[-1] == listener


async def test_v1_and_qlc_get_an_action_as_its_number(v2_client: Client) -> None:
    await created(v2_client, {**PARTY, "values": ACTIONS})
    shown_by_v1 = qlc_of(v2_client).data[-1]
    numbers = {"3": 255, "4": 0, "5": 0, "6": 255, "7": 0}
    party = {"scene_id": "scn_party00000"}
    assert shown_by_v1 == ["scene_activated", party, True, numbers]

    connection = give_connection(v2_client)
    connection.send = AsyncMock()
    qlc = qlc_of(v2_client)
    await qlc._send_payload(qlc.events()[-1].payload)
    assert [sent.args[0] for sent in connection.send.await_args_list] == [
        "3|255",
        "4|0",
        "5|0",
        "6|255",
        "7|0",
    ]


async def test_a_switch_in_v1_keeps_the_id_and_the_actions(v2_client: Client) -> None:
    listener = await created(v2_client, {**PARTY, "values": ACTIONS})
    request = MagicMock()
    party = {"scene_id": "scn_party00000"}
    body = {"event_type": "scene_activated", "event_filter": party}
    request.json = AsyncMock(return_value=body)
    await QLCEndpoint(core_of(v2_client)).put("int_desk000000", request)
    assert (await listed(v2_client))[-1] == {**listener, "active": False}


async def test_what_is_shown_can_be_sent_back(v2_client: Client) -> None:
    """Also what v1 stored and v2 would not take, which stays as it is."""
    by_name: dict[str, object] = {"effect_name": "An effect that is gone"}
    payload: dict[str, object] = {"3": 255, "4": "on", "5": 300}
    qlc_of(v2_client).save_event("effect_set", by_name, True, payload)
    await created(v2_client, {**PARTY, "values": ACTIONS})
    core = core_of(v2_client)
    core.config_store.request_save.reset_mock()
    before = copy.deepcopy(stored(v2_client))
    for shown in (await listed(v2_client))[-2:]:
        body = {
            name: value
            for name, value in shown.items()
            # v2 has no filter by an effect's name.
            if name != "id" and (name != "filters" or shown["filters"][0] in OFFERED)
        }
        resp = await v2_client.patch(f"{URL}/{shown['id']}", json=body)
        assert resp.status == 200, await resp.text()
        assert await resp.json() == shown
    assert stored(v2_client) == before
    core.config_store.request_save.assert_not_called()


async def test_ids_stay_after_a_restart(v2_client: Client) -> None:
    await created(v2_client, PARTY)
    before = await listed(v2_client)
    restart(v2_client)
    assert await listed(v2_client) == before


async def test_two_listeners_with_one_id_get_their_own(v2_client: Client) -> None:
    """Someone copied a listener in config.json."""
    copied = await created(v2_client, PARTY)
    data = stored(v2_client)
    assert isinstance(data, list)
    data.append(["scene_activated", {}, True, {}, copied["id"]])
    data.append(["scene_activated", {"scene_id": "x"}, True, {}, "not an id"])
    restart(v2_client)
    ids = [listener["id"] for listener in await listed(v2_client)]
    assert ids[2] == copied["id"]
    assert len(set(ids)) == 5
    assert all(is_id(IdKind.QLC_LISTENER, listener_id) for listener_id in ids)


async def test_it_listens_only_while_active(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = MagicMock()
    monkeypatch.setattr(QLC, "_send_payload", sent)
    monkeypatch.setattr("ledfx.integrations.qlc.start_on_loop", MagicMock())
    events = core_of(v2_client).events
    listener = await created(v2_client, PARTY)

    events.fire_event(EffectClearedEvent(IDS.strip))
    sent.assert_not_called()
    events.fire_event(SceneActivatedEvent("scn_party00000"))
    sent.assert_called_once_with({"3": 128})

    url = f"{URL}/{listener['id']}"
    resp = await v2_client.patch(url, json={"active": False})
    assert (await resp.json())["active"] is False
    events.fire_event(SceneActivatedEvent("scn_party00000"))
    sent.assert_called_once()


@pytest.mark.parametrize(
    "body",
    [
        {
            "event_type": "effect_set",
            "filters": [{"name": "effect_type", "value": "rainbow"}],
            "values": [],
        },
        # Stored with null for its filter.
        {"event_type": "effect_cleared", "values": []},
    ],
)
async def test_an_event_has_one_listener(
    v2_client: Client, body: dict[str, object]
) -> None:
    before = await listed(v2_client)
    resp = await v2_client.post(URL, json=body)
    problem = await expect_problem(resp, 409, "conflict")
    (holder,) = [item for item in before if item["event_type"] == body["event_type"]]
    assert problem["in_use_by"] == {"kind": "listener", "id": holder["id"]}
    assert await listed(v2_client) == before


async def test_without_a_filter_it_is_another_listener(v2_client: Client) -> None:
    listener = await created(v2_client, {"event_type": "effect_set", "values": []})
    assert listener["id"] not in {item["id"] for item in (await listed(v2_client))[:2]}


@pytest.mark.parametrize(
    ("change", "loc"),
    [
        ({"event_type": "nosuch"}, ["body", "event_type"]),
        ({"filters": [{"name": "nosuch", "value": "x"}]}, ["filters", 0, "name"]),
        (
            {"filters": [{"name": "effect_type", "value": "rainbow"}]},
            ["filters", 0, "name"],
        ),
        # By its id, not its name.
        (
            {"filters": [{"name": "scene_id", "value": "Party"}]},
            ["filters", 0, "value"],
        ),
        # Nor an effect by its name.
        (
            {
                "event_type": "effect_set",
                "filters": [{"name": "effect_type", "value": "Rainbow"}],
            },
            ["filters", 0, "value"],
        ),
        (
            {
                "event_type": "effect_set",
                "filters": [{"name": "effect_name", "value": "Rainbow"}],
            },
            ["filters", 0, "name"],
        ),
        ({"values": [{"widget_id": "x", "value": 1}]}, ["values", 0, "widget_id"]),
        # It is widget 1, whose action would go unchecked.
        ({"values": [{"widget_id": "01", "value": 1}]}, ["values", 0, "widget_id"]),
        ({"values": [{"widget_id": "3", "value": 256}]}, ["values", 0, "value"]),
        ({"values": [{"widget_id": "3", "value": 1}] * 2}, ["body", "values"]),
        ({"values": [{"widget_id": "3"}]}, ["values", 0]),
        ({"values": [{"widget_id": "3", "action": "go"}]}, ["values", 0, "action"]),
        # Not even when they mean the same.
        (
            {"values": [{"widget_id": "3", "action": "press", "value": 255}]},
            ["values", 0],
        ),
        ({"values": None}, ["body", "values"]),
    ],
)
async def test_create_refuses_a_bad_body(
    v2_client: Client, change: dict[str, object], loc: list[str | int]
) -> None:
    before = await listed(v2_client)
    resp = await v2_client.post(URL, json={**PARTY, **change})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == (loc if loc[0] == "body" else ["body", *loc])
    assert await listed(v2_client) == before


async def test_patch_replaces_the_values(v2_client: Client) -> None:
    url = await url_of(v2_client, "effect_set")
    values = [{"widget_id": "7", "value": 9, "action": None}]
    resp = await v2_client.patch(url, json={"values": values})
    assert resp.status == 200, await resp.text()
    changed: ListenerJson = await resp.json()
    assert (changed["values"], changed["active"]) == (values, True)
    data = stored(v2_client)
    assert isinstance(data, list)
    rainbow = {"effect_type": "rainbow"}
    assert data[0] == ["effect_set", rainbow, True, {"7": 9}, changed["id"]]


async def test_patch_replaces_the_values_beside_a_filter_that_v2_does_not_offer(
    v2_client: Client,
) -> None:
    by_name: dict[str, object] = {"effect_name": "An effect that is gone"}
    event = qlc_of(v2_client).save_event("effect_set", by_name, True, {"3": 1})
    values = [{"widget_id": "4", "value": None, "action": "press"}]
    resp = await v2_client.patch(f"{URL}/{event.id}", json={"values": values})
    assert resp.status == 200, await resp.text()
    changed = await resp.json()
    assert changed["values"] == values
    assert changed["filters"] == [
        {"name": "effect_name", "value": "An effect that is gone"}
    ]


async def test_patch_moves_it_to_another_event(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = MagicMock()
    monkeypatch.setattr(QLC, "_send_payload", sent)
    monkeypatch.setattr("ledfx.integrations.qlc.start_on_loop", MagicMock())
    listener = await created(v2_client, {"event_type": "effect_set", "values": []})
    url = f"{URL}/{listener['id']}"
    values = PARTY["values"]
    await v2_client.patch(url, json={"values": values})

    event = {"event_type": "scene_activated", "filters": PARTY["filters"]}
    resp = await v2_client.patch(url, json=event)

    assert resp.status == 200, await resp.text()
    moved: ListenerJson = await resp.json()
    assert moved["id"] == listener["id"]
    assert (moved["event_type"], moved["filters"]) == tuple(event.values())
    assert (await listed(v2_client))[-1] == moved
    core_of(v2_client).events.fire_event(SceneActivatedEvent("scn_party00000"))
    sent.assert_called_once_with({"3": 128})
    restart(v2_client)
    assert (await listed(v2_client))[-1] == moved


async def test_patch_takes_the_filter_alone(v2_client: Client) -> None:
    listener = await created(v2_client, PARTY)
    url = f"{URL}/{listener['id']}"
    resp = await v2_client.patch(url, json={"filters": []})
    assert resp.status == 200, await resp.text()
    assert await resp.json() == {**listener, "filters": []}


async def test_patch_to_an_event_with_a_listener_is_a_conflict(
    v2_client: Client,
) -> None:
    listener = await created(v2_client, PARTY)
    before = await listed(v2_client)
    body: dict[str, object] = {"event_type": "effect_cleared", "filters": []}
    resp = await v2_client.patch(f"{URL}/{listener['id']}", json=body)
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["in_use_by"] == {"kind": "listener", "id": before[1]["id"]}
    assert await listed(v2_client) == before


async def test_another_event_needs_its_own_filters(v2_client: Client) -> None:
    listener = await created(v2_client, PARTY)
    url = f"{URL}/{listener['id']}"
    resp = await v2_client.patch(url, json={"event_type": "effect_cleared"})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "filters", 0, "name"]
    assert (await listed(v2_client))[-1] == listener


async def test_values_that_v2_would_not_take_block_no_switch(
    v2_client: Client,
) -> None:
    url = await url_of(v2_client, "effect_cleared")
    resp = await v2_client.patch(url, json={"active": True})
    assert resp.status == 200, await resp.text()
    data = stored(v2_client)
    assert isinstance(data, list)
    odd = {"2": "on", "x": 300, "4": NAN}
    assert data[1][:4] == ["effect_cleared", None, True, odd]


@pytest.mark.parametrize(
    "body",
    [
        {"active": None},
        {"values": [{"widget_id": "3", "value": -1}]},
        {"values": [{"widget_id": "3", "value": 1}] * 2, "active": False},
        {"event_type": "nosuch"},
        {"event_type": None},
        {"filters": None},
        {"filters": [{"name": "effect_type", "value": "nosuch"}]},
    ],
)
async def test_a_refused_patch_changes_nothing(v2_client: Client, body: object) -> None:
    before = await listed(v2_client)
    url = await url_of(v2_client, "effect_set")
    await expect_problem(await v2_client.patch(url, json=body), 422, "validation")
    assert await listed(v2_client) == before


async def test_an_empty_patch_saves_nothing(v2_client: Client) -> None:
    url = await url_of(v2_client, "effect_set")
    resp = await v2_client.patch(url, json={})
    assert resp.status == 200, await resp.text()
    core_of(v2_client).config_store.request_save.assert_not_called()


async def test_delete(v2_client: Client) -> None:
    resp = await v2_client.delete(await url_of(v2_client, "effect_set"))
    assert resp.status == 204
    assert [item["event_type"] for item in await listed(v2_client)] == [
        "effect_cleared"
    ]
    data = stored(v2_client)
    assert isinstance(data, list)
    assert len(data) == 1


# What to choose from


async def test_event_types(v2_client: Client) -> None:
    resp = await v2_client.get(f"{DESK}/event-types")
    assert resp.status == 200, await resp.text()
    event_types: list[EventTypeJson] = await resp.json()
    choices = {
        event["type"]: {item["name"]: item["choices"] for item in event["filters"]}
        for event in event_types
    }
    assert {event["type"]: event.get("name") for event in event_types} == {
        "effect_set": "Effect starts",
        "effect_cleared": "Light loses its effect",
        "scene_activated": "Scene starts",
    }
    assert list(choices) == ["effect_set", "effect_cleared", "scene_activated"]
    effects = choices["effect_set"]["effect_type"]
    assert {"value": "rainbow", "label": "Rainbow"} in effects
    # No light can start this one, as it is only a part of another.
    assert "another_light" not in {effect["value"] for effect in effects}
    labels = [effect["label"] for effect in effects]
    assert labels == sorted(labels, key=str.casefold)
    assert choices["effect_cleared"] == {}
    assert choices["scene_activated"] == {
        "scene_id": [{"value": "scn_party00000", "label": "Party"}]
    }


CONSOLE: list[JsonValue] = [
    {"id": 1, "typeId": 1, "caption": "Black", "actionType": 2},
    {"id": 2, "typeId": 1, "caption": "Strobe", "actionType": 1},
    {"id": 3, "typeId": 2, "caption": "Dim"},
    {"id": 4, "typeId": 9, "caption": "Beat"},
]


def give_connection(client: Client, read_console: AsyncMock | None = None) -> MagicMock:
    connection = MagicMock(
        disconnect=AsyncMock(),
        read_console=read_console or AsyncMock(return_value=CONSOLE),
    )
    connection.is_connected.return_value = True
    qlc_of(client)._client = connection
    return connection


async def test_widgets(v2_client: Client) -> None:
    give_connection(v2_client)
    resp = await v2_client.get(f"{DESK}/widgets")
    assert resp.status == 200, await resp.text()
    assert await resp.json() == [
        {"id": "1", "type": "button", "name": "Black", "actions": ["press"]},
        {
            "id": "2",
            "type": "button",
            "name": "Strobe",
            "actions": ["press", "release"],
        },
        {"id": "3", "type": "slider", "name": "Dim", "actions": []},
        {"id": "4", "type": "audio_triggers", "name": "Beat", "actions": ["on", "off"]},
    ]


async def test_widgets_need_a_connection(v2_client: Client) -> None:
    resp = await v2_client.get(f"{DESK}/widgets")
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["detail"] == "The integration is not connected to QLC+"

    give_connection(v2_client).is_connected.return_value = False
    await expect_problem(await v2_client.get(f"{DESK}/widgets"), 409, "conflict")


async def test_widgets_of_a_qlc_that_does_not_answer(v2_client: Client) -> None:
    give_connection(v2_client, AsyncMock(side_effect=TimeoutError))
    await expect_problem(await v2_client.get(f"{DESK}/widgets"), 503, "unavailable")


# Actions that a widget does not have


@pytest.mark.parametrize(
    ("widget_id", "action", "detail"),
    [
        ("1", "release", "Widget 1 can't do release. It takes: press"),
        ("2", "on", "Widget 2 can't do on. It takes: press, release"),
        ("3", "press", "Widget 3 takes a value, not press"),
        ("4", "press", "Widget 4 can't do press. It takes: on, off"),
    ],
)
async def test_an_action_the_widget_does_not_have(
    v2_client: Client, widget_id: str, action: str, detail: str
) -> None:
    give_connection(v2_client)
    before = await listed(v2_client)
    values = [
        {"widget_id": "7", "value": 7},
        {"widget_id": widget_id, "action": action},
    ]
    url = await url_of(v2_client, "effect_set")
    for resp in (
        await v2_client.post(URL, json={**PARTY, "values": values}),
        await v2_client.patch(url, json={"values": values}),
    ):
        problem = await expect_problem(resp, 422, "validation")
        assert problem["errors"][0]["msg"] == detail
        assert problem["errors"][0]["loc"] == ["body", "values", 1, "action"]
    assert await listed(v2_client) == before


async def test_actions_the_widgets_have(v2_client: Client) -> None:
    give_connection(v2_client)
    values = [
        {"widget_id": "1", "action": "press"},
        {"widget_id": "2", "action": "release"},
        {"widget_id": "4", "action": "off"},
        {"widget_id": "99", "action": "press"},  # not there now
    ]
    listener = await created(v2_client, {**PARTY, "values": values})
    assert [item["action"] for item in listener["values"]] == [
        "press",
        "release",
        "off",
        "press",
    ]


@pytest.mark.parametrize("connected", [True, False])
async def test_nothing_is_refused_while_qlc_does_not_tell(
    v2_client: Client, connected: bool
) -> None:
    connection = give_connection(v2_client, AsyncMock(side_effect=TimeoutError))
    connection.is_connected.return_value = connected
    values = [{"widget_id": "1", "action": "release"}]
    await created(v2_client, {**PARTY, "values": values})


async def test_values_alone_are_not_asked_about(v2_client: Client) -> None:
    connection = give_connection(v2_client)
    values = [{"widget_id": "3", "value": 0, "action": None}]
    listener = await created(v2_client, {**PARTY, "values": values})
    assert listener["values"] == values
    connection.read_console.assert_not_called()


async def test_a_listener_that_goes_while_qlc_answers(v2_client: Client) -> None:
    async def delete_it_meanwhile() -> list[JsonValue]:
        qlc_of(v2_client).remove_event("effect_set", {"effect_type": "rainbow"})
        return CONSOLE

    url = await url_of(v2_client, "effect_set")
    give_connection(v2_client, AsyncMock(side_effect=delete_it_meanwhile))
    values = [{"widget_id": "1", "action": "press"}]
    resp = await v2_client.patch(url, json={"values": values})
    await expect_problem(resp, 404, "not-found")
    assert len(await listed(v2_client)) == 1


async def test_a_listener_added_while_qlc_answers(v2_client: Client) -> None:
    async def add_it_meanwhile() -> list[JsonValue]:
        qlc_of(v2_client).save_event(
            "scene_activated", {"scene_id": "scn_party00000"}, True, {"3": 1}
        )
        return CONSOLE

    give_connection(v2_client, AsyncMock(side_effect=add_it_meanwhile))
    values = [{"widget_id": "1", "action": "press"}]
    resp = await v2_client.post(URL, json={**PARTY, "values": values})
    await expect_problem(resp, 409, "conflict")
    assert (await listed(v2_client))[-1]["values"][0]["value"] == 1


# Every route

NO_LISTENER = "lst_0123456789"
ROUTES = [
    ("GET", "/event-types", None),
    ("GET", "/widgets", None),
    ("GET", "/listeners", None),
    ("POST", "/listeners", PARTY),
    ("PATCH", f"/listeners/{NO_LISTENER}", {"active": True}),
    ("DELETE", f"/listeners/{NO_LISTENER}", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
@pytest.mark.parametrize(
    ("integration_id", "status", "suffix"),
    [
        ("int_n0svch0000", 404, "not-found"),
        ("int_mvs1c00000", 404, "not-found"),
        ("int_01d0000000", 409, "conflict"),
    ],
)
async def test_only_a_loaded_qlc_integration_has_them(
    v2_client: Client,
    method: str,
    path: str,
    body: object,
    integration_id: str,
    status: int,
    suffix: str,
) -> None:
    url = f"/api/v2/integrations/{integration_id}{path}"
    resp = await v2_client.request(method, url, json=body)
    await expect_problem(resp, status, suffix)


@pytest.mark.parametrize(("method", "path", "body"), ROUTES[4:])
async def test_an_unknown_listener_is_a_404(
    v2_client: Client, method: str, path: str, body: object
) -> None:
    resp = await v2_client.request(method, f"{DESK}{path}", json=body)
    problem = await expect_problem(resp, 404, "not-found")
    assert problem["detail"] == f"Listener '{NO_LISTENER}' not found"


@pytest.mark.parametrize(("method", "path", "body"), ROUTES[3:])
async def test_safe_mode_refuses_every_change(
    v2_client: Client, method: str, path: str, body: object
) -> None:
    before = await listed(v2_client)
    enter_safe_mode(core_of(v2_client))
    resp = await v2_client.request(method, f"{DESK}{path}", json=body)
    await expect_problem(resp, 409, "safe-mode")
    assert await listed(v2_client) == before
