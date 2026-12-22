"""QLC+ events that wait for an effect. LedFx stores the effect's type, and v1
sends and gets its name."""

import asyncio
import json
from unittest.mock import MagicMock

import pytest

from ledfx.api.integration_qlc import QLCEndpoint
from ledfx.api.integrations import IntegrationsEndpoint
from ledfx.effects.rainbow import RainbowEffect
from ledfx.events import EffectSetEvent
from ledfx.integrations.qlc import QLC
from tests.test_qlc_scene_events import BLACKOUT, qlc_core, request
from tests.test_utilities.stored_listeners import without_ids
from tests.test_utilities.v1_requests import call_v1

BY_NAME = {"effect_name": "Rainbow"}
BY_TYPE = {"effect_type": "rainbow"}
RAINBOW_SET = {"event_type": "effect_set", "event_filter": BY_NAME}


async def sent_when_set(core: MagicMock, qlc: QLC, effect_type: str) -> list[str]:
    """What QLC+ is sent when a light gets an effect of this type."""
    client = qlc._client
    assert isinstance(client, MagicMock)
    client.send.reset_mock()
    name = RainbowEffect.NAME if effect_type == "rainbow" else "Other"
    core.events.fire_event(
        EffectSetEvent(name, "effect", "strip", effect_type, True, False)
    )
    for _ in range(5):  # the event, then the payload it sends
        await asyncio.sleep(0)
    return [call.args[0] for call in client.send.await_args_list]


async def shown_in_v1(core: MagicMock) -> object:
    """The listeners in v1's answers, which are the same in both."""
    _, qlc = await call_v1(QLCEndpoint(core), "GET", {}, integration_id="qlc")
    # Without a body, as a browser asks.
    request = MagicMock(body_exists=False)
    response = await IntegrationsEndpoint(core).get(request)
    assert isinstance(response.text, str)
    assert '"qlc"' in response.text
    assert core.integrations.get("qlc").data == qlc["qlc_listeners"]
    return qlc["qlc_listeners"]


async def test_v1_sends_the_name_and_ledfx_stores_the_type() -> None:
    core, qlc = await qlc_core([])
    assert await request(core, "POST", {**RAINBOW_SET, "qlc_payload": BLACKOUT}) == (
        "success"
    )
    (entry,) = core.config.integrations
    assert without_ids(entry.data) == [["effect_set", BY_TYPE, True, BLACKOUT]]
    assert await shown_in_v1(core) == [["effect_set", BY_NAME, True, BLACKOUT]]
    assert await sent_when_set(core, qlc, "rainbow") == ["1|255"]
    assert await sent_when_set(core, qlc, "bar") == []


async def test_a_listener_survives_its_effect_being_renamed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core, qlc = await qlc_core([["effect_set", BY_TYPE, True, BLACKOUT]])
    monkeypatch.setattr(RainbowEffect, "NAME", "Colours")
    assert await sent_when_set(core, qlc, "rainbow") == ["1|255"]
    renamed = {"effect_name": "Colours"}
    assert await shown_in_v1(core) == [["effect_set", renamed, True, BLACKOUT]]


async def test_v1_switches_and_deletes_a_listener_by_the_name() -> None:
    core, qlc = await qlc_core([["effect_set", BY_TYPE, True, BLACKOUT]])
    assert await request(core, "PUT", RAINBOW_SET) == "success"
    assert without_ids(qlc.stored_data) == [["effect_set", BY_TYPE, False, BLACKOUT]]
    assert await request(core, "DELETE", RAINBOW_SET) == "success"
    assert without_ids(qlc.stored_data) == []


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_v1_is_told_the_name_it_sent(method: str) -> None:
    core, _qlc = await qlc_core([])
    _, answer = await call_v1(
        QLCEndpoint(core), method, RAINBOW_SET, integration_id="qlc"
    )
    assert answer["payload"]["reason"] == (
        "Could not find event with type effect_set and filter {'effect_name': 'Rainbow'}"
    )


@pytest.mark.parametrize(
    "event_filter",
    [{"effect_name": "My Own"}, {"effect_type": "my_own"}, {**BY_NAME, **BY_TYPE}],
)
async def test_a_filter_it_cannot_translate_stays(
    event_filter: dict[str, object],
) -> None:
    """A type or name that this LedFx doesn't have, or both at once."""
    core, qlc = await qlc_core([])
    body = {"event_type": "effect_set", "event_filter": event_filter}
    assert await request(core, "POST", {**body, "qlc_payload": BLACKOUT}) == "success"
    event = ["effect_set", event_filter, True, BLACKOUT]
    assert without_ids(qlc.stored_data) == [event]
    assert await shown_in_v1(core) == [event]


async def test_v1_changes_the_same_one_of_two_listeners_to_an_effect() -> None:
    """The config step keeps both, when one has the name and one the type. v1 shows
    both by the name, and a request by the name means the one that has it."""
    by_name = ["effect_set", BY_NAME, True, {"1": 1}]
    by_type = ["effect_set", BY_TYPE, True, {"2": 2}]
    core, qlc = await qlc_core([by_name, by_type])
    body = {**RAINBOW_SET, "qlc_payload": {"3": 3}}
    assert await request(core, "POST", body) == "success"
    assert without_ids(qlc.stored_data) == [
        ["effect_set", BY_NAME, True, {"3": 3}],
        by_type,
    ]


async def test_v1_shows_a_filter_whose_type_is_no_text() -> None:
    event = ["effect_set", {"effect_type": ["rainbow"]}, True, BLACKOUT]
    core, _qlc = await qlc_core([event])
    assert await shown_in_v1(core) == [event]


async def test_the_other_settings_of_a_filter_stay_in_their_order() -> None:
    event_filter = {"virtual_id": "strip", **BY_NAME, "active": True}
    core, qlc = await qlc_core([])
    body = {"event_type": "effect_set", "event_filter": event_filter}
    assert await request(core, "POST", {**body, "qlc_payload": BLACKOUT}) == "success"
    assert without_ids(qlc.stored_data) == [
        [
            "effect_set",
            {"virtual_id": "strip", **BY_TYPE, "active": True},
            True,
            BLACKOUT,
        ]
    ]
    # As text, which tells the order too.
    assert json.dumps(qlc.data) == json.dumps(
        [["effect_set", event_filter, True, BLACKOUT]]
    )
