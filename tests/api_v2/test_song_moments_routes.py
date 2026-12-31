"""/api/v2/song-moments over the real scenes and moments."""

from typing import TypedDict
from unittest.mock import MagicMock

import pytest

from ledfx.scenes import SceneManager
from tests.api_v2.virtuals_client import Client, core_of, expect_problem
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import enter_safe_mode

URL = "/api/v2/song-moments"
PARTY, CHILL, UNKNOWN_SCENE = "scn_party00000", "scn_ch11100000", "scn_n0svch0000"
OLD_ID, UNKNOWN = "mom_0000000001", "mom_n0svch0000"


class MomentJson(TypedDict):
    id: str
    scene_id: str
    title: str
    artist: str
    song_id: str | None
    duration_ms: int | None
    position_ms: float


OLD: MomentJson = {
    "id": OLD_ID,
    "scene_id": PARTY,
    "title": "Song One",
    "artist": "",
    "song_id": "song1",
    "duration_ms": None,
    "position_ms": 1.5,
}
NEW: dict[str, object] = {
    "scene_id": CHILL,
    "title": "Song Two",
    "artist": "Band",
    "duration_ms": 200_000,
    "position_ms": 1000,
}


@pytest.fixture
def v2_ledfx() -> MagicMock:
    core = fake_ledfx(
        {
            "scenes": {
                PARTY: {"name": "Party", "virtuals": {}},
                CHILL: {"name": "Chill", "virtuals": {}},
            },
            "song_moments": [OLD],
        }
    )
    core.scenes = SceneManager(core)
    return core


async def listed(client: Client) -> list[MomentJson]:
    resp = await client.get(URL)
    assert resp.status == 200, await resp.text()
    moments: list[MomentJson] = await resp.json()
    return moments


async def created(client: Client, **changes: object) -> MomentJson:
    resp = await client.post(URL, json={**NEW, **changes})
    assert resp.status == 201, await resp.text()
    moment: MomentJson = await resp.json()
    return moment


async def test_a_moment_that_v1_made_shows_what_is_known(v2_client: Client) -> None:
    assert await listed(v2_client) == [OLD]


@pytest.mark.parametrize("song_id", [None, "4uLU6hMCjMI75M1A2tKUQC"])
async def test_create(v2_client: Client, song_id: str | None) -> None:
    moment = await created(v2_client, song_id=song_id)
    assert moment == {**NEW, "id": moment["id"], "song_id": song_id}
    assert moment["id"].startswith("mom_")
    assert await listed(v2_client) == [OLD, moment]
    assert core_of(v2_client).config.song_moments[-1].id == moment["id"]


@pytest.mark.parametrize("scene_id", [PARTY, CHILL])
@pytest.mark.parametrize(
    "same",
    [
        {"song_id": "song2"},
        {"song_id": "song2", "title": "Song Two - Remastered"},
        {"song_id": None},
        {"song_id": None, "title": "song two (Remastered)", "duration_ms": 201_000},
    ],
)
async def test_a_moment_has_one_scene(
    v2_client: Client, scene_id: str, same: dict[str, object]
) -> None:
    moment = await created(v2_client, song_id="song2")
    resp = await v2_client.post(URL, json={**NEW, **same, "scene_id": scene_id})
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["message"] == {
        "key": "song_moment_taken",
        "params": {"scene": "Chill"},
    }
    assert problem["in_use_by"] == {"kind": "song_moment", "id": moment["id"]}
    assert len(await listed(v2_client)) == 2


@pytest.mark.parametrize(
    "other",
    [
        {"position_ms": 1001},
        {"song_id": "another"},
        {"song_id": None, "artist": "Others"},
        {"song_id": None, "title": "Song Two (Live)"},
        {"song_id": None, "duration_ms": 240_000},
    ],
)
async def test_another_moment_or_song_is_a_new_one(
    v2_client: Client, other: dict[str, object]
) -> None:
    await created(v2_client, song_id="song2")
    await created(v2_client, **{"song_id": "song2", **other})
    assert len(await listed(v2_client)) == 3


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"scene_id": UNKNOWN_SCENE}, "scene_id"),
        ({"scene_id": "Chill"}, "scene_id"),
        ({"title": ""}, "title"),
        ({"artist": ""}, "artist"),
        ({"artist": None}, "artist"),
        ({"duration_ms": 0}, "duration_ms"),
        ({"duration_ms": None}, "duration_ms"),
        ({"position_ms": -1}, "position_ms"),
        ({"position_ms": None}, "position_ms"),
        ({"song_id": ""}, "song_id"),
        ({"nosuch": 1}, "nosuch"),
    ],
)
async def test_a_wrong_field_is_a_422(
    v2_client: Client, changes: dict[str, object], field: str
) -> None:
    resp = await v2_client.post(URL, json={**NEW, **changes})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", field]
    assert await listed(v2_client) == [OLD]


async def test_another_scene(v2_client: Client) -> None:
    resp = await v2_client.patch(f"{URL}/{OLD_ID}", json={"scene_id": CHILL})
    assert resp.status == 200, await resp.text()
    assert await resp.json() == {**OLD, "scene_id": CHILL}
    assert await listed(v2_client) == [{**OLD, "scene_id": CHILL}]


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "", NEW),
        ("PATCH", f"/{OLD_ID}", {"scene_id": CHILL}),
        ("DELETE", f"/{OLD_ID}", None),
    ],
)
async def test_a_change_is_saved(
    v2_client: Client, method: str, path: str, body: object
) -> None:
    resp = await v2_client.request(method, f"{URL}{path}", json=body)
    assert resp.ok, await resp.text()
    core_of(v2_client).config_store.request_save.assert_called_once_with()


@pytest.mark.parametrize("body", [{}, {"scene_id": PARTY}])
async def test_the_scene_that_it_has_saves_nothing(
    v2_client: Client, body: dict[str, str]
) -> None:
    core = core_of(v2_client)
    del core.config.scenes[PARTY]  # as before 2.3.6: a moment without its scene
    resp = await v2_client.patch(f"{URL}/{OLD_ID}", json=body)
    assert resp.status == 200, await resp.text()
    core.config_store.request_save.assert_not_called()


@pytest.mark.parametrize("body", [{"scene_id": UNKNOWN_SCENE}, {"position_ms": 5}])
async def test_only_a_scene_that_there_is_can_be_changed_to(
    v2_client: Client, body: dict[str, object]
) -> None:
    resp = await v2_client.patch(f"{URL}/{OLD_ID}", json=body)
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", *body]
    assert await listed(v2_client) == [OLD]


async def test_delete(v2_client: Client) -> None:
    assert (await v2_client.delete(f"{URL}/{OLD_ID}")).status == 204
    assert await listed(v2_client) == []


@pytest.mark.parametrize(("method", "body"), [("PATCH", {}), ("DELETE", None)])
async def test_an_unknown_one_is_a_404(
    v2_client: Client, method: str, body: object
) -> None:
    resp = await v2_client.request(method, f"{URL}/{UNKNOWN}", json=body)
    problem = await expect_problem(resp, 404, "not-found")
    assert problem["message"] == {
        "key": "song_moment_not_found",
        "params": {"id": UNKNOWN},
    }


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "", NEW),
        ("POST", "", {**NEW, "scene_id": UNKNOWN_SCENE}),
        ("PATCH", f"/{OLD_ID}", {"scene_id": CHILL}),
        ("PATCH", f"/{UNKNOWN}", {}),
        ("DELETE", f"/{OLD_ID}", None),
        ("DELETE", f"/{UNKNOWN}", None),
    ],
)
async def test_safe_mode_refuses_every_change(
    v2_client: Client, method: str, path: str, body: object
) -> None:
    enter_safe_mode(core_of(v2_client))
    resp = await v2_client.request(method, f"{URL}{path}", json=body)
    await expect_problem(resp, 409, "safe-mode")
    assert await listed(v2_client) == [OLD]
