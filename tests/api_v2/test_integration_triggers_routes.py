"""/api/v2/integrations/{integration_id}/triggers over the real Spotify
integration, which stays switched off."""

from typing import TypedDict
from unittest.mock import MagicMock
from urllib.parse import quote

import pytest

from ledfx.configuration.models import LedFxConfig
from ledfx.integrations import IntegrationManager
from ledfx.integrations.spotify import Triggers
from ledfx.scenes import SceneManager
from tests.api_v2.virtuals_client import Client, core_of, expect_problem
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.song_moments import stored_triggers, with_song_moments
from tests.test_utilities.virtuals_core import enter_safe_mode

URL = "/api/v2/integrations/int_mvs1c00000/triggers"
CONFIG: dict[str, object] = {
    "scenes": {
        "scn_party00000": {"name": "Party", "virtuals": {}},
        "scn_ch11100000": {"name": "Chill", "virtuals": {}},
    },
    "integrations": [
        {
            "id": "int_mvs1c00000",
            "type": "spotify",
            "config": {"name": "Music"},
            "data": {
                "scn_party00000": {
                    "song1-0": ["song1", "Song One", 0],
                    "song1-1.5": ["song1", "Song One", 1.5],
                    "song1-x": ["song1", "Song One", "x"],
                    "damaged": ["song1"],
                }
            },
        },
        {"id": "int_desk000000", "type": "qlc", "config": {"name": "Desk"}},
        {"id": "int_01d0000000", "type": "gone", "config": {"name": "Old"}},
    ],
}
NEW = {
    "scene_id": "scn_ch11100000",
    "song_id": "song2",
    "song_name": "Song Two",
    "position_ms": 1000,
}


class TriggerJson(TypedDict):
    id: str
    scene_id: str
    song_id: str
    song_name: str
    position_ms: float | None


@pytest.fixture
def v2_ledfx() -> MagicMock:
    core = fake_ledfx(with_song_moments(CONFIG))
    core.scenes = SceneManager(core)
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)
    return core


def stored(client: Client) -> Triggers:
    return stored_triggers(core_of(client))


async def listed(client: Client) -> list[TriggerJson]:
    resp = await client.get(URL)
    assert resp.status == 200, await resp.text()
    triggers: list[TriggerJson] = await resp.json()
    return triggers


async def test_the_list(v2_client: Client) -> None:
    """A damaged trigger is left out; a moment that is no number is null."""
    first: TriggerJson = {
        "id": "song1-0",
        "scene_id": "scn_party00000",
        "song_id": "song1",
        "song_name": "Song One",
        "position_ms": 0,
    }
    assert await listed(v2_client) == [
        first,
        {**first, "id": "song1-1.5", "position_ms": 1.5},
        {**first, "id": "song1-x", "position_ms": None},
    ]


async def test_create(v2_client: Client) -> None:
    resp = await v2_client.post(URL, json=NEW)
    assert resp.status == 201, await resp.text()
    assert await resp.json() == {"id": "song2-1000", **NEW}
    assert (await listed(v2_client))[-1] == {"id": "song2-1000", **NEW}
    data = stored(v2_client)
    assert isinstance(data, dict)
    assert data["scn_ch11100000"] == {"song2-1000": ["song2", "Song Two", 1000]}


@pytest.mark.parametrize("scene_id", ["scn_party00000", "scn_ch11100000"])
async def test_a_moment_has_one_trigger(v2_client: Client, scene_id: str) -> None:
    before = await listed(v2_client)
    resp = await v2_client.post(
        URL,
        json={**NEW, "scene_id": scene_id, "song_id": "song1", "position_ms": 0},
    )
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["detail"] == "This moment of the song already activates a scene"
    assert problem["in_use_by"] == {"kind": "trigger", "id": "song1-0"}
    assert await listed(v2_client) == before


def store_as_v1(client: Client, triggers: dict[str, object]) -> None:
    """v1 checks none of this."""
    core = core_of(client)
    entry = core.config.integrations[0].model_copy(update={"data": triggers})
    stored = with_song_moments({"integrations": [entry.model_dump()]})
    config = LedFxConfig.model_validate(stored)
    core.config.song_moments = config.song_moments
    core.integrations.get("int_mvs1c00000").restore_from_data(
        config.integrations[0].data
    )


async def test_a_moment_that_v1_stored_as_a_float_is_the_same(
    v2_client: Client,
) -> None:
    store_as_v1(
        v2_client, {"scn_party00000": {"song2-1000.0": ["song2", "Song Two", 1000.0]}}
    )
    problem = await expect_problem(await v2_client.post(URL, json=NEW), 409, "conflict")
    assert problem["in_use_by"] == {"kind": "trigger", "id": "song2-1000.0"}


async def test_a_song_that_v1_stored_as_numbers_is_listed_as_text(
    v2_client: Client,
) -> None:
    store_as_v1(v2_client, {"scn_party00000": {"5-1000": [5, 7, 1000]}})
    [trigger] = await listed(v2_client)
    assert (trigger["song_id"], trigger["song_name"]) == ("5", "7")


async def test_a_song_id_that_v1_stored_as_a_number_is_the_same_song(
    v2_client: Client,
) -> None:
    store_as_v1(v2_client, {"scn_party00000": {"5-1000": [5, "Song Five", 1000]}})
    resp = await v2_client.post(URL, json={**NEW, "song_id": "5"})
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["in_use_by"] == {"kind": "trigger", "id": "5-1000"}


async def test_a_song_name_that_v1_stored_as_a_number_can_move_to_another_scene(
    v2_client: Client,
) -> None:
    store_as_v1(v2_client, {"scn_party00000": {"5-1000": [5, 7, 1000]}})
    resp = await v2_client.patch(f"{URL}/5-1000", json={"scene_id": "scn_ch11100000"})
    assert resp.status == 200, await resp.text()
    changed: TriggerJson = await resp.json()
    assert (changed["scene_id"], changed["song_name"]) == ("scn_ch11100000", "7")


@pytest.mark.parametrize("position", [float("nan"), float("inf"), 10**400])
async def test_a_position_that_json_cannot_hold_is_null(
    v2_client: Client, position: float
) -> None:
    store_as_v1(
        v2_client, {"scn_party00000": {"song1-x": ["song1", "Song One", position]}}
    )
    assert [trigger["position_ms"] for trigger in await listed(v2_client)] == [None]


async def test_a_damaged_scene_hides_no_other(v2_client: Client) -> None:
    kept = {"song1-0": ["song1", "Song One", 0]}
    store_as_v1(
        v2_client, {"scn_party00000": [], "ghost": None, "scn_ch11100000": kept}
    )
    assert [trigger["id"] for trigger in await listed(v2_client)] == ["song1-0"]
    resp = await v2_client.post(URL, json={**NEW, "scene_id": "scn_party00000"})
    assert resp.status == 201, await resp.text()


@pytest.mark.parametrize(
    ("change", "loc"),
    [
        ({"scene_id": "scn_n0svch0000"}, ["body", "scene_id"]),
        ({"song_id": ""}, ["body", "song_id"]),
        ({"position_ms": -1}, ["body", "position_ms"]),
        ({"position_ms": 1.5}, ["body", "position_ms"]),
        ({"position_ms": "1"}, ["body", "position_ms"]),
        ({"nosuch": 1}, ["body", "nosuch"]),
    ],
)
async def test_create_refuses_a_bad_body(
    v2_client: Client, change: dict[str, object], loc: list[str]
) -> None:
    before = await listed(v2_client)
    resp = await v2_client.post(URL, json={**NEW, **change})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == loc
    assert await listed(v2_client) == before


async def test_patch_moves_it_to_another_scene(v2_client: Client) -> None:
    resp = await v2_client.patch(f"{URL}/song1-0", json={"scene_id": "scn_ch11100000"})
    assert resp.status == 200, await resp.text()
    changed: TriggerJson = await resp.json()
    assert (changed["scene_id"], changed["song_name"]) == ("scn_ch11100000", "Song One")
    data = stored(v2_client)
    assert isinstance(data, dict)
    assert data["scn_ch11100000"] == {"song1-0": ["song1", "Song One", 0]}
    assert "song1-0" not in data["scn_party00000"]


async def test_patch_changes_the_name_alone(v2_client: Client) -> None:
    resp = await v2_client.patch(f"{URL}/song1-1.5", json={"song_name": "One"})
    assert resp.status == 200, await resp.text()
    changed: TriggerJson = await resp.json()
    assert (changed["scene_id"], changed["song_name"]) == ("scn_party00000", "One")
    assert changed["position_ms"] == 1.5


@pytest.mark.parametrize("scene", [{}, {"scene_id": "scn_g0ne000000"}])
async def test_patch_changes_the_name_also_when_the_scene_is_gone(
    v2_client: Client, scene: dict[str, str]
) -> None:
    store_as_v1(v2_client, {"scn_g0ne000000": {"song2-0": ["song2", "Song Two", 0]}})
    body = {**scene, "song_name": "Two"}
    resp = await v2_client.patch(f"{URL}/song2-0", json=body)
    assert resp.status == 200, await resp.text()
    data = stored(v2_client)
    assert data == {"scn_g0ne000000": {"song2-0": ["song2", "Two", 0]}}


@pytest.mark.parametrize(
    ("body", "loc"),
    [
        ({"scene_id": "scn_n0svch0000"}, ["body", "scene_id"]),
        ({"scene_id": None}, ["body", "scene_id"]),
        ({"position_ms": 5}, ["body", "position_ms"]),
    ],
)
async def test_a_refused_patch_changes_nothing(
    v2_client: Client, body: object, loc: list[str]
) -> None:
    before = await listed(v2_client)
    resp = await v2_client.patch(f"{URL}/song1-0", json=body)
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == loc
    assert await listed(v2_client) == before


async def test_a_name_that_v1_stored_as_a_number_stays_one(v2_client: Client) -> None:
    store_as_v1(v2_client, {"scn_party00000": {"song2-0": ["song2", 5, 0]}})
    resp = await v2_client.patch(f"{URL}/song2-0", json={})
    assert (await resp.json())["song_name"] == "5"
    core_of(v2_client).config_store.request_save.assert_not_called()


@pytest.mark.parametrize(
    "body", [{}, {"scene_id": "scn_party00000", "song_name": "Song One"}]
)
async def test_what_is_there_already_saves_nothing(
    v2_client: Client, body: dict[str, str]
) -> None:
    resp = await v2_client.patch(f"{URL}/song1-0", json=body)
    assert resp.status == 200, await resp.text()
    core_of(v2_client).config_store.request_save.assert_not_called()


async def test_delete(v2_client: Client) -> None:
    resp = await v2_client.delete(f"{URL}/song1-0")
    assert resp.status == 204
    assert [item["id"] for item in await listed(v2_client)] == ["song1-1.5", "song1-x"]
    data = stored(v2_client)
    assert isinstance(data, dict)
    assert "song1-0" not in data["scn_party00000"]


async def test_a_song_id_may_need_encoding(v2_client: Client) -> None:
    resp = await v2_client.post(URL, json={**NEW, "song_id": "a/b ü"})
    trigger_id = (await resp.json())["id"]
    resp = await v2_client.delete(f"{URL}/{quote(trigger_id, safe='')}")
    assert resp.status == 204


ROUTES = [
    ("GET", "", None),
    ("POST", "", NEW),
    ("PATCH", "/song1-0", {"song_name": "One"}),
    ("DELETE", "/song1-0", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
@pytest.mark.parametrize(
    ("integration_id", "status", "suffix"),
    [
        ("int_n0svch0000", 404, "not-found"),
        ("int_desk000000", 404, "not-found"),
        ("int_01d0000000", 409, "conflict"),
    ],
)
async def test_only_a_loaded_spotify_integration_has_triggers(
    v2_client: Client,
    method: str,
    path: str,
    body: object,
    integration_id: str,
    status: int,
    suffix: str,
) -> None:
    url = f"/api/v2/integrations/{integration_id}/triggers{path}"
    resp = await v2_client.request(method, url, json=body)
    await expect_problem(resp, status, suffix)


@pytest.mark.parametrize(
    ("method", "body"), [("PATCH", {"song_name": "One"}), ("DELETE", None)]
)
async def test_an_unknown_trigger_is_a_404(
    v2_client: Client, method: str, body: object
) -> None:
    resp = await v2_client.request(method, f"{URL}/nosuch-0", json=body)
    problem = await expect_problem(resp, 404, "not-found")
    assert problem["detail"] == "Trigger 'nosuch-0' not found"


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        *ROUTES[1:],
        ("POST", "", {**NEW, "scene_id": "scn_n0svch0000"}),
        ("PATCH", "/nosuch-0", {}),
        ("DELETE", "/nosuch-0", None),
    ],
)
async def test_safe_mode_refuses_every_change(
    v2_client: Client, method: str, path: str, body: object
) -> None:
    before = await listed(v2_client)
    enter_safe_mode(core_of(v2_client))
    resp = await v2_client.request(method, f"{URL}{path}", json=body)
    await expect_problem(resp, 409, "safe-mode")
    assert await listed(v2_client) == before
