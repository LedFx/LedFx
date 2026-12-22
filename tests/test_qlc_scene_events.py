"""QLC+ events that wait for a scene. The frontend offers the scenes by name
(GET's event_filters) and sends the name back; the event carries the id."""

import asyncio
import logging
from collections.abc import Mapping, Sequence
from unittest.mock import AsyncMock, MagicMock

import pytest

from ledfx.api.integration_qlc import QLCEndpoint
from ledfx.events import Events
from ledfx.integrations import IntegrationManager
from ledfx.integrations.qlc import QLC
from ledfx.playlists import PlaylistManager
from ledfx.scenes import SceneManager
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.stored_listeners import without_ids
from tests.test_utilities.v1_requests import call_v1

BLACKOUT = {"1": 255}


SCENES = {"movie-night": {"name": "Movie Night"}, "party": {"name": "Party"}}


async def qlc_core(
    events: Sequence[object], scenes: Mapping[str, dict[str, str]] = SCENES
) -> tuple[MagicMock, QLC]:
    """A core with these scenes ("Movie Night" and "Party"), and a QLC+
    integration that keeps these events and is connected to a fake QLC+."""
    core = fake_ledfx(
        {
            "scenes": scenes,
            "integrations": [
                {
                    "id": "qlc",
                    "type": "qlc",
                    "config": {"name": "QLC+"},
                    "data": events,
                }
            ],
        }
    )
    core.loop = asyncio.get_running_loop()
    core.events = Events(core)
    core.scenes = SceneManager(core)
    core.playlists = PlaylistManager(core)
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)
    qlc = core.integrations.get("qlc")
    assert isinstance(qlc, QLC)
    qlc._client = MagicMock(
        send=AsyncMock(),
        read_console=AsyncMock(return_value=[]),
    )
    return core, qlc


def scene_event(scene: str) -> dict[str, object]:
    return {"event_type": "scene_activated", "event_filter": {"scene_id": scene}}


async def request(core: MagicMock, method: str, body: Mapping[str, object]) -> str:
    """Send a request to the QLC+ endpoint; the status in its answer."""
    _, reply = await call_v1(QLCEndpoint(core), method, body, integration_id="qlc")
    return reply["status"]


async def sent_when_activated(core: MagicMock, qlc: QLC, scene_id: str) -> list[str]:
    """What QLC+ is sent when the scene is activated."""
    client = qlc._client
    assert isinstance(client, MagicMock)
    client.send.reset_mock()
    core.scenes.activate(scene_id)
    for _ in range(5):  # the event, then the payload it sends
        await asyncio.sleep(0)
    return [call.args[0] for call in client.send.await_args_list]


async def test_an_event_made_with_an_offered_scene_is_sent() -> None:
    core, qlc = await qlc_core([])
    _, info = await call_v1(QLCEndpoint(core), "GET", {}, integration_id="qlc")
    offered = info["event_types"]["scene_activated"]["event_filters"]["scene_id"]
    assert offered == ["Movie Night", "Party"]

    body = {**scene_event(offered[0]), "qlc_payload": BLACKOUT}
    assert await request(core, "POST", body) == "success"

    assert await sent_when_activated(core, qlc, "movie-night") == ["1|255"]
    assert await sent_when_activated(core, qlc, "party") == []
    (entry,) = core.config.integrations
    assert without_ids(entry.data) == [
        ["scene_activated", {"scene_id": "movie-night"}, True, BLACKOUT]
    ]


async def test_a_stored_event_naming_a_scene_by_its_name_is_sent() -> None:
    """Every event the frontend made before this names the scene so."""
    core, qlc = await qlc_core(
        [["scene_activated", {"scene_id": "Party"}, True, BLACKOUT]]
    )
    assert await sent_when_activated(core, qlc, "party") == ["1|255"]


async def test_a_stored_event_survives_its_scene_being_renamed() -> None:
    """The next save of config.json, which the rename asks for, holds the
    scene's id in place of its old name."""
    core, _qlc = await qlc_core(
        [["scene_activated", {"scene_id": "Party"}, True, BLACKOUT]]
    )
    core.scenes.rename("party", "Disco")
    (entry,) = core.config.integrations
    assert without_ids(entry.data) == [
        ["scene_activated", {"scene_id": "party"}, True, BLACKOUT]
    ]


@pytest.mark.parametrize("name_first", [True, False])
async def test_a_stored_event_by_id_wins_over_one_by_name(name_first: bool) -> None:
    """The one by id has worked all along, the one by name never has."""
    by_id = ["scene_activated", {"scene_id": "party"}, True, BLACKOUT]
    by_name = ["scene_activated", {"scene_id": "Party"}, False, {"9": 1}]
    core, qlc = await qlc_core([by_name, by_id] if name_first else [by_id, by_name])

    assert await sent_when_activated(core, qlc, "party") == ["1|255"]
    (entry,) = core.config.integrations
    assert without_ids(entry.data) == qlc.data == [by_id]


async def test_a_stored_id_wins_over_a_scene_with_that_name() -> None:
    """The scene "movie-night" is called "party" here, which is the id of
    the other scene."""
    stored = [["scene_activated", {"scene_id": "party"}, True, BLACKOUT]]
    core, qlc = await qlc_core(
        stored, {"movie-night": {"name": "party"}, "party": {"name": "Old Party"}}
    )
    assert qlc.data == stored
    assert await sent_when_activated(core, qlc, "party") == ["1|255"]


async def test_the_other_settings_of_a_filter_are_kept() -> None:
    event_filter = {"scene_id": "Party", "room": "hall"}
    by_id = {"scene_id": "party", "room": "hall"}
    core, qlc = await qlc_core([["scene_activated", event_filter, True, BLACKOUT]])
    assert qlc.data == [["scene_activated", by_id, True, BLACKOUT]]

    body = {"event_type": "scene_activated", "event_filter": event_filter}
    assert await request(core, "POST", {**body, "qlc_payload": {"9": 1}}) == "success"
    assert qlc.data == [["scene_activated", by_id, True, {"9": 1}]]


async def test_damaged_stored_events_are_kept_as_they_are() -> None:
    """Starting LedFx loses nothing from config.json."""
    stored = [
        ["scene_activated", {"scene_id": "Party"}, True, BLACKOUT],
        ["scene_activated", {"scene_id": "Movie Night"}],
        ["effect_set", None, True, BLACKOUT],
    ]
    core, _qlc = await qlc_core(stored)
    (entry,) = core.config.integrations
    by_id = ["scene_activated", {"scene_id": "party"}, True, BLACKOUT]
    assert without_ids(entry.data) == [by_id, *stored[1:]]


@pytest.mark.parametrize(
    "damaged",
    [
        ["scene_activated", {"scene_id": "party"}],
        5,
        ["scene_activated", "party", True, BLACKOUT],
        ["scene_activated", {"scene_id": "party"}, True, None],
        [7, {"scene_id": "party"}, True, BLACKOUT],
    ],
    ids=[
        "incomplete",
        "not-a-list",
        "filter-not-an-object",
        "payload-not-an-object",
        "type-not-a-text",
    ],
)
async def test_a_damaged_event_does_not_stop_the_others(
    damaged: object, caplog: pytest.LogCaptureFixture
) -> None:
    """The events after it load too, so storing a new one keeps them."""
    party = ["scene_activated", {"scene_id": "party"}, True, BLACKOUT]
    every_scene = ["scene_activated", None, True, {"9": 1}]
    core, qlc = await qlc_core([party, damaged, every_scene])
    assert qlc.data == [party, every_scene]
    (left_out,) = [r for r in caplog.records if str(damaged) in r.getMessage()]
    assert left_out.levelno == logging.WARNING
    assert await sent_when_activated(core, qlc, "party") == ["1|255", "9|1"]

    body = {**scene_event("Movie Night"), "qlc_payload": {"2": 3}}
    assert await request(core, "POST", body) == "success"
    (entry,) = core.config.integrations
    movie_night = ["scene_activated", {"scene_id": "movie-night"}, True, {"2": 3}]
    assert without_ids(entry.data) == [party, every_scene, movie_night]


async def test_a_value_without_a_widget_does_not_stop_the_others(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The frontend's dialog stores a slider's value under "undefined", beside
    the ids of the widgets it is right about."""
    from_the_frontend = {"1": 255, "undefined": 42, "9": 1}
    core, qlc = await qlc_core([])
    body = {**scene_event("Party"), "qlc_payload": from_the_frontend}
    assert await request(core, "POST", body) == "success"
    assert await sent_when_activated(core, qlc, "party") == ["1|255", "9|1"]
    assert "undefined" in caplog.text

    (stored,) = core.config.integrations
    core, qlc = await qlc_core(stored.data)
    assert await sent_when_activated(core, qlc, "party") == ["1|255", "9|1"]


@pytest.mark.parametrize("payload", [5, "1", [1, 255]])
async def test_a_payload_that_is_not_an_object_is_refused(payload: object) -> None:
    """A start would leave it out as damaged."""
    core, qlc = await qlc_core([])
    body = {**scene_event("Party"), "qlc_payload": payload}
    assert await request(core, "POST", body) == "failed"
    assert qlc.data == []


@pytest.mark.parametrize(
    "damaged",
    [
        ["scene_activated", {"scene_id": "party"}],
        ["scene_activated", {"scene_id": "party"}, True, "bad"],
    ],
    ids=["incomplete", "payload-not-an-object"],
)
async def test_a_damaged_event_does_not_replace_one_by_name(
    damaged: list[object],
) -> None:
    """It has the scene's id but no payload, so it never worked."""
    core, _qlc = await qlc_core(
        [["scene_activated", {"scene_id": "Party"}, True, BLACKOUT], damaged]
    )
    (entry,) = core.config.integrations
    by_id = ["scene_activated", {"scene_id": "party"}, True, BLACKOUT]
    assert without_ids(entry.data) == [by_id, damaged]


async def test_an_event_posted_before_its_scene_exists_works_after_a_restart() -> None:
    core, _qlc = await qlc_core([])
    body = {**scene_event("Disco"), "qlc_payload": BLACKOUT}
    assert await request(core, "POST", body) == "success"
    (entry,) = core.config.integrations
    stored = entry.data
    assert isinstance(stored, list)

    core, qlc = await qlc_core(stored, {"disco": {"name": "Disco"}})
    assert await sent_when_activated(core, qlc, "disco") == ["1|255"]


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_a_request_means_the_event_with_the_filter_it_sends(method: str) -> None:
    """Then a scene's id, then a scene's name. A repeated DELETE leaves the
    event of the scene that has the id for a name."""
    by_id = ["scene_activated", {"scene_id": "party"}, True, {"9": 1}]
    by_name = ["scene_activated", {"scene_id": "movie-night"}, True, BLACKOUT]
    core, qlc = await qlc_core(
        [by_id, by_name],
        {"movie-night": {"name": "party"}, "party": {"name": "Old Party"}},
    )
    assert await request(core, method, scene_event("party")) == "success"
    assert await sent_when_activated(core, qlc, "party") == []
    assert await sent_when_activated(core, qlc, "movie-night") == ["1|255"]

    if method == "DELETE":
        assert await request(core, method, scene_event("party")) == "failed"
        assert qlc.data == [by_name]


async def test_an_event_of_an_unknown_scene_can_be_deleted_by_its_filter() -> None:
    """Even once another scene has that name."""
    core, qlc = await qlc_core(
        [["scene_activated", {"scene_id": "Disco"}, True, BLACKOUT]]
    )
    core.scenes.rename("party", "Disco")
    assert await request(core, "DELETE", scene_event("Disco")) == "success"
    assert qlc.data == []


@pytest.mark.parametrize("scene", ["Party", "party"])
async def test_an_event_is_switched_off_and_deleted_by_name_or_id(scene: str) -> None:
    core, qlc = await qlc_core(
        [["scene_activated", {"scene_id": "party"}, True, BLACKOUT]]
    )
    assert await request(core, "PUT", scene_event(scene)) == "success"
    assert await sent_when_activated(core, qlc, "party") == []

    assert await request(core, "DELETE", scene_event(scene)) == "success"
    assert qlc.data == []


async def test_a_scene_whose_name_is_another_scenes_id() -> None:
    """The scene "party" was renamed, and a new one took the name "party". The
    name that is offered means the new one; a stored id means the old one."""
    core, qlc = await qlc_core(
        [["scene_activated", {"scene_id": "party"}, True, {"9": 1}]]
    )
    core.scenes.rename("party", "Old Party")
    core.scenes.rename("movie-night", "party")

    body = {**scene_event("party"), "qlc_payload": BLACKOUT}
    assert await request(core, "POST", body) == "success"

    assert await sent_when_activated(core, qlc, "movie-night") == ["1|255"]
    assert await sent_when_activated(core, qlc, "party") == ["9|1"]


async def test_deleting_the_scene_deletes_an_event_made_by_its_name() -> None:
    core, qlc = await qlc_core([])
    body = {**scene_event("Party"), "qlc_payload": BLACKOUT}
    assert await request(core, "POST", body) == "success"

    await core.scenes.destroy("party")

    assert qlc.data == []
