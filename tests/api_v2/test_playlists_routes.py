"""/api/v2/playlists and /playlist-player over a real PlaylistManager."""

import asyncio
from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from aiohttp.test_utils import TestClient, TestServer

from ledfx.api.playlists import PlaylistsEndpoint
from ledfx.configuration.models import Playlist
from ledfx.playlists import PlaylistManager
from ledfx.scenes import SceneManager
from tests.api_v2.virtuals_client import Client, core_of, expect_problem
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.resource_changes import resource_changes
from tests.test_utilities.virtuals_core import enter_safe_mode
from tests.v1_golden.harness import build_app

A = "/api/v2/playlists"
EVENING = f"{A}/pls_ev3n1ng000"
ALL = f"{A}/pls_a110000000"
START = f"{EVENING}/start"
PLAYER = "/api/v2/playlist-player"
MINUTE = 60_000
NONE: list[str] = []
STEADY = {"jitter": {"enabled": False, "factor_min": 1.0, "factor_max": 1.0}}

EVENING_JSON = {
    "id": "pls_ev3n1ng000",
    "name": "Evening",
    "image": "moon.png",
    "every_scene": False,
    "items": [
        {"scene_id": "scn_warm000000", "duration_ms": MINUTE},
        {"scene_id": "scn_ca1m000000", "duration_ms": None},
    ],
    "missing_scene_ids": NONE,
    "default_duration_ms": 2 * MINUTE,
    "mode": "sequence",
    "timing": STEADY,
}
NOTHING_PLAYS = {
    "playlist_id": None,
    "paused": False,
    "mode": None,
    "timing": None,
    "scene_ids": NONE,
    "position": None,
    "scene_id": None,
    "duration_ms": None,
    "remaining_ms": None,
    "switched_off": NONE,
}


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The playlists' clock, which only moves when told."""
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(
        "ledfx.playlists.time", SimpleNamespace(monotonic=lambda: clock.now)
    )
    return clock


@pytest.fixture
async def v2_ledfx(clock: SimpleNamespace) -> AsyncIterator[MagicMock]:
    """The scenes warm, calm and bright; "Evening" plays the first two, and
    "All" every scene."""
    evening = {
        key: value
        for key, value in EVENING_JSON.items()
        if key not in {"every_scene", "missing_scene_ids"}
    }
    core = fake_ledfx(
        {
            "scenes": {
                scene_id: {"name": scene_id, "virtuals": {}}
                for scene_id in ("scn_warm000000", "scn_ca1m000000", "scn_br1ght0000")
            },
            "playlists": {
                "pls_ev3n1ng000": {**evening, "tags": ["kept"], "extra": 1},
                "pls_a110000000": {"id": "pls_a110000000", "name": "All", "items": []},
            },
            "startup_playlist_id": "pls_ev3n1ng000",
        }
    )
    core.scenes = SceneManager(core)
    core.playlists = PlaylistManager(core)
    yield core
    await core.playlists.stop()


async def get(client: Client, path: str) -> dict[str, object]:
    resp = await client.get(path)
    assert resp.status == 200, await resp.text()
    body: dict[str, object] = await resp.json()
    return body


async def send(
    client: Client, method: str, path: str, body: object = None, status: int = 200
) -> dict[str, object]:
    resp = await client.request(method, path, json=body)
    assert resp.status == status, await resp.text()
    answer: dict[str, object] = await resp.json()
    return answer


def stored(client: Client, playlist_id: str = "pls_ev3n1ng000") -> Playlist:
    playlist: Playlist = core_of(client).config.playlists[playlist_id]
    return playlist


async def refused(client: Client, method: str, path: str, body: object) -> list[object]:
    """Where the 422 says that this request is wrong. It stores nothing."""
    before = core_of(client).config.model_dump()
    resp = await client.request(method, path, json=body)
    problem = await expect_problem(resp, 422, "validation")
    assert core_of(client).config.model_dump() == before
    return list(problem["errors"][0]["loc"])


async def test_read(v2_client: Client) -> None:
    assert await get(v2_client, EVENING) == EVENING_JSON
    listed = await (await v2_client.get(A)).json()
    assert listed == [EVENING_JSON, await get(v2_client, ALL)]
    await expect_problem(await v2_client.get(f"{A}/pls_n0svch0000"), 404, "not-found")


async def test_a_playlist_of_every_scene_says_so(v2_client: Client) -> None:
    playlist = await get(v2_client, ALL)
    assert (playlist["every_scene"], playlist["items"]) == (True, [])


async def test_a_scene_that_is_gone_is_named(v2_client: Client) -> None:
    twice = [
        *EVENING_JSON["items"],
        {"scene_id": "scn_ca1m000000", "duration_ms": MINUTE},
    ]
    await send(v2_client, "PATCH", EVENING, {"items": twice})
    core_of(v2_client).config.scenes.pop("scn_ca1m000000")
    playlist = await get(v2_client, EVENING)
    assert playlist["items"] == twice
    assert playlist["missing_scene_ids"] == ["scn_ca1m000000"]
    assert playlist["every_scene"] is False


async def test_create(v2_client: Client) -> None:
    made = await send(
        v2_client,
        "POST",
        A,
        {
            "name": "Evening!",
            "items": [{"scene_id": "scn_ca1m000000"}],
            "mode": "shuffle",
        },
        status=201,
    )
    assert made == {
        **EVENING_JSON,
        "id": made["id"],
        "name": "Evening!",
        "image": None,
        "items": [{"scene_id": "scn_ca1m000000", "duration_ms": None}],
        "default_duration_ms": 30_000,
        "mode": "shuffle",
    }
    assert await get(v2_client, f"{A}/{made['id']}") == made
    assert stored(v2_client, str(made["id"])).image == "Wallpaper"
    core_of(v2_client).config_store.request_save.assert_called_once()


@pytest.mark.parametrize(
    "body", [{}, {"every_scene": True}, {"every_scene": True, "items": []}]
)
async def test_create_one_of_every_scene(
    body: dict[str, object], v2_client: Client
) -> None:
    made = await send(v2_client, "POST", A, {"name": "New", **body}, status=201)
    assert (made["every_scene"], made["items"]) == (True, [])


WARM = {"scene_id": "scn_warm000000"}
GHOST = {"scene_id": "ghost"}


@pytest.mark.parametrize(
    ("body", "loc"),
    [
        ({"items": []}, ["items"]),
        ({"items": [], "every_scene": False}, ["items"]),
        ({"items": [WARM], "every_scene": True}, ["every_scene"]),
        ({"items": [WARM, GHOST]}, ["items", 1, "scene_id"]),
        ({"items": [{**WARM, "duration_ms": 499}]}, ["items", 0, "duration_ms"]),
        ({"default_duration_ms": 499}, ["default_duration_ms"]),
        ({"mode": "random"}, ["mode"]),
        ({"tags": []}, ["tags"]),
        (
            {"timing": {"jitter": {"factor_min": 2.0, "factor_max": 1.0}}},
            ["timing", "jitter", "factor_min"],
        ),
        (
            {"timing": {"jitter": {"factor_min": -1.0}}},
            ["timing", "jitter", "factor_min"],
        ),
    ],
)
async def test_what_can_not_play_is_refused(
    body: dict[str, object], loc: list[object], v2_client: Client
) -> None:
    created = await refused(v2_client, "POST", A, {"name": "New", **body})
    assert created == ["body", *loc]
    assert await refused(v2_client, "PATCH", EVENING, body) == ["body", *loc]


async def test_a_list_needs_items_in_place_of_every_scene(v2_client: Client) -> None:
    body = {"every_scene": False}
    assert await refused(v2_client, "PATCH", ALL, body) == ["body", "every_scene"]
    new = {"name": "New", **body}
    assert await refused(v2_client, "POST", A, new) == ["body", "every_scene"]
    # Nothing changes for one that is a list already.
    assert await send(v2_client, "PATCH", EVENING, body) == EVENING_JSON


async def test_from_a_list_to_every_scene_and_back(v2_client: Client) -> None:
    every = await send(v2_client, "PATCH", EVENING, {"every_scene": True})
    assert (every["every_scene"], every["items"]) == (True, [])
    listed = await send(v2_client, "PATCH", EVENING, {"items": [WARM]})
    assert listed["every_scene"] is False
    assert listed["items"] == [{**WARM, "duration_ms": None}]


async def test_a_patch_changes_only_what_it_sends(v2_client: Client) -> None:
    changed = await send(
        v2_client,
        "PATCH",
        EVENING,
        {"name": "Late", "timing": {"jitter": {"enabled": True, "factor_max": 1.5}}},
    )
    assert changed == {
        **EVENING_JSON,
        "name": "Late",
        "timing": {"jitter": {"enabled": True, "factor_min": 1.0, "factor_max": 1.5}},
    }
    assert stored(v2_client).tags == ["kept"]
    assert stored(v2_client).model_extra == {"extra": 1}
    core_of(v2_client).config_store.request_save.assert_called_once()


async def test_the_image_is_a_picture_or_null(v2_client: Client) -> None:
    """As that of a scene, in test_scenes_routes.py."""
    for image in ("mdi:moon", None):  # one from the page of LedFx 2, and none
        stored(v2_client).image = image
        shown = await send(v2_client, "PATCH", EVENING, {"image": None, "name": "Late"})
        assert (shown["image"], stored(v2_client).image) == (None, image)

    shown = await send(v2_client, "PATCH", EVENING, {"image": "sun.png"})
    assert (shown["image"], stored(v2_client).image) == ("sun.png", "image:sun.png")
    await send(v2_client, "PATCH", EVENING, {"image": None})
    assert stored(v2_client).image == "Wallpaper"
    icon = {"image": "Wallpaper"}
    assert await refused(v2_client, "PATCH", EVENING, icon) == ["body", "image"]


async def test_what_is_read_can_be_sent_back(v2_client: Client) -> None:
    core = core_of(v2_client)
    core.config.scenes.pop("scn_ca1m000000")
    before = stored(v2_client)
    for path in (EVENING, ALL):
        playlist = await get(v2_client, path)
        del playlist["id"], playlist["missing_scene_ids"]
        await send(v2_client, "PATCH", path, playlist)
    assert stored(v2_client) == before
    core.config_store.request_save.assert_not_called()
    assert resource_changes(core) == []


async def test_a_stored_value_beyond_the_bounds_may_stay(v2_client: Client) -> None:
    """v1 takes longer times than v2."""
    core = core_of(v2_client)
    month = 30 * 24 * 60 * MINUTE
    v1_body = {
        "name": "Long",
        "items": [WARM],
        "default_duration_ms": month,
        "timing": {"jitter": {"enabled": True, "factor_max": 500}, "extra": 1},
    }
    long_id = (await core.playlists.create_or_replace(v1_body))["id"]
    changed = await send(
        v2_client,
        "PATCH",
        f"{A}/{long_id}",
        {
            "items": [{"scene_id": "scn_ca1m000000"}],
            "timing": {"jitter": {"factor_min": 2}},
        },
    )
    assert changed["items"] == [{"scene_id": "scn_ca1m000000", "duration_ms": None}]
    assert changed["default_duration_ms"] == month
    assert changed["timing"] == {
        "jitter": {"enabled": True, "factor_min": 2.0, "factor_max": 500.0}
    }
    assert stored(v2_client, long_id).timing.model_extra == {"extra": 1}


async def test_a_name_in_use_is_refused(v2_client: Client) -> None:
    for method, path in (("POST", A), ("PATCH", EVENING)):
        resp = await v2_client.request(method, path, json={"name": " all "})
        problem = await expect_problem(resp, 409, "conflict")
        assert problem["in_use_by"] == {"kind": "playlist", "id": "pls_a110000000"}
    assert stored(v2_client).name == "Evening"


async def test_delete(v2_client: Client) -> None:
    await send(v2_client, "POST", START)
    assert (await v2_client.delete(EVENING)).status == 204
    core = core_of(v2_client)
    assert list(core.config.playlists) == ["pls_a110000000"]
    assert core.config.startup_playlist_id == ""
    assert await get(v2_client, PLAYER) == NOTHING_PLAYS
    await expect_problem(await v2_client.delete(EVENING), 404, "not-found")


async def test_a_deleted_scene_never_makes_a_list_every_scene(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    await core.scenes.destroy("scn_warm000000")
    assert (await get(v2_client, EVENING))["items"] == EVENING_JSON["items"][1:]
    await core.scenes.destroy("scn_ca1m000000")
    await expect_problem(await v2_client.get(EVENING), 404, "not-found")


async def test_start_plays_the_first_scene(
    v2_client: Client, clock: SimpleNamespace
) -> None:
    playing = {
        "playlist_id": "pls_ev3n1ng000",
        "paused": False,
        "mode": "sequence",
        "timing": STEADY,
        "scene_ids": ["scn_warm000000", "scn_ca1m000000"],
        "position": 0,
        "scene_id": "scn_warm000000",
        "duration_ms": MINUTE,
        "remaining_ms": MINUTE,
        "switched_off": NONE,
    }
    assert await get(v2_client, PLAYER) == NOTHING_PLAYS
    assert await send(v2_client, "POST", START) == playing
    clock.now += 20
    assert await get(v2_client, PLAYER) == {**playing, "remaining_ms": 40_000}


async def test_the_time_left_stands_still_while_paused(
    v2_client: Client, clock: SimpleNamespace
) -> None:
    await send(v2_client, "POST", START)
    clock.now += 20
    paused = await send(v2_client, "PATCH", PLAYER, {"paused": True})
    assert (paused["paused"], paused["remaining_ms"]) == (True, 40_000)
    clock.now += 100
    assert await get(v2_client, PLAYER) == paused
    resumed = await send(v2_client, "PATCH", PLAYER, {"paused": False})
    assert resumed == {**paused, "paused": False}


async def test_pausing_what_is_paused_keeps_the_time_left(
    v2_client: Client, clock: SimpleNamespace
) -> None:
    await send(v2_client, "POST", START)
    clock.now += 20
    paused = await send(v2_client, "PATCH", PLAYER, {"paused": True})
    clock.now += 20
    assert await send(v2_client, "PATCH", PLAYER, {"paused": True}) == paused


async def test_a_change_to_the_same_fires_no_event(v2_client: Client) -> None:
    playing = await send(v2_client, "POST", START)
    fire_event = core_of(v2_client).events.fire_event
    fire_event.reset_mock()
    same: tuple[dict[str, object], ...] = ({"paused": False}, {})
    for body in same:
        assert await send(v2_client, "PATCH", PLAYER, body) == playing
    fire_event.assert_not_called()


async def test_resuming_shows_the_time_of_a_scene_that_begins(
    v2_client: Client,
) -> None:
    """The scene that was playing was removed during the pause."""
    await send(v2_client, "POST", START)
    await send(v2_client, "PATCH", PLAYER, {"paused": True})
    await core_of(v2_client).scenes.destroy("scn_warm000000")
    resumed = await send(v2_client, "PATCH", PLAYER, {"paused": False})
    assert (resumed["scene_id"], resumed["remaining_ms"]) == (
        "scn_ca1m000000",
        2 * MINUTE,
    )


async def test_next_and_prev(v2_client: Client) -> None:
    await send(v2_client, "POST", START)
    second = await send(v2_client, "POST", f"{PLAYER}/next")
    assert (second["position"], second["scene_id"]) == (1, "scn_ca1m000000")
    assert second["remaining_ms"] == 2 * MINUTE
    first = await send(v2_client, "POST", f"{PLAYER}/previous")
    assert (first["position"], first["scene_id"]) == (0, "scn_warm000000")


async def test_controls_with_nothing_playing(v2_client: Client) -> None:
    for method, path, body in (
        ("PATCH", PLAYER, {"paused": True}),
        ("PATCH", PLAYER, {"paused": False}),
        ("POST", f"{PLAYER}/next", None),
        ("POST", f"{PLAYER}/previous", None),
    ):
        resp = await v2_client.request(method, path, json=body)
        problem = await expect_problem(resp, 409, "conflict")
        assert problem["detail"] == "No playlist is playing"
    assert await send(v2_client, "POST", f"{PLAYER}/stop") == NOTHING_PLAYS
    no_change: dict[str, object] = {}
    assert await send(v2_client, "PATCH", PLAYER, no_change) == NOTHING_PLAYS


async def test_stop(v2_client: Client) -> None:
    await send(v2_client, "POST", START)
    assert await send(v2_client, "POST", f"{PLAYER}/stop") == NOTHING_PLAYS
    assert await get(v2_client, PLAYER) == NOTHING_PLAYS


async def test_mode_and_timing_of_a_start_are_not_saved(v2_client: Client) -> None:
    before = stored(v2_client)
    timing = {"jitter": {"enabled": True, "factor_min": 2.0, "factor_max": 2.0}}
    body = {"mode": "shuffle", "timing": timing}
    player = await send(v2_client, "POST", START, body)
    assert (player["mode"], player["timing"]) == ("shuffle", timing)
    assert player["duration_ms"] in (2 * MINUTE, 4 * MINUTE)
    assert stored(v2_client) == before
    assert (await send(v2_client, "POST", START))["mode"] == "sequence"

    jitter = {"factor_min": 3.0, "factor_max": 2.0}
    wrong = await refused(v2_client, "POST", START, {"timing": {"jitter": jitter}})
    assert wrong == ["body", "timing", "jitter", "factor_min"]


async def test_the_timing_of_a_start_takes_the_place_of_the_playlists(
    v2_client: Client,
) -> None:
    jitter = {"enabled": True, "factor_min": 2.0, "factor_max": 2.0}
    await send(v2_client, "PATCH", EVENING, {"timing": {"jitter": jitter}})

    assert (await send(v2_client, "POST", START))["timing"] == {"jitter": jitter}
    sent = {"timing": {"jitter": {"factor_max": 3.0}}}
    assert (await send(v2_client, "POST", START, sent))["timing"] == {
        "jitter": {"enabled": False, "factor_min": 1.0, "factor_max": 3.0}
    }


async def test_what_has_no_scene_to_play_does_not_start(v2_client: Client) -> None:
    core = core_of(v2_client)
    await expect_problem(
        await v2_client.post(f"{A}/pls_n0svch0000/start"), 404, "not-found"
    )
    await send(v2_client, "POST", f"{ALL}/start")

    core.config.scenes = {"scn_br1ght0000": core.config.scenes["scn_br1ght0000"]}
    problem = await expect_problem(await v2_client.post(START), 409, "conflict")
    assert problem["detail"] == "None of this playlist's scenes exist any more"
    assert (await get(v2_client, PLAYER))[
        "playlist_id"
    ] == "pls_a110000000"  # it plays on

    core.config.scenes.clear()
    problem = await expect_problem(
        await v2_client.post(f"{ALL}/start"), 409, "conflict"
    )
    assert problem["detail"] == "This playlist plays every scene, and there are none"


async def waits_for_its_turn(core: MagicMock, waiting: int) -> None:
    """Return once this many commands wait for the playlists' lock."""
    async with asyncio.timeout(5):
        while len(core.playlists._lock._waiters or ()) < waiting:
            await asyncio.sleep(0)


async def test_a_new_playlist_gets_no_scene_that_was_deleted_as_it_waited(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    new = {"name": "New", "items": [{"scene_id": "scn_br1ght0000"}]}
    async with core.playlists._lock:
        creating = asyncio.create_task(v2_client.post(A, json=new))
        await waits_for_its_turn(core, 1)
        deleting = asyncio.create_task(core.scenes.destroy("scn_br1ght0000"))
        await asyncio.sleep(0)
        assert "scn_br1ght0000" not in core.scenes.ids()

    await expect_problem(await creating, 422, "validation")
    await deleting
    names = [playlist.name for playlist in core.config.playlists.values()]
    assert "New" not in names


async def test_a_playlist_that_lost_its_last_scene_as_it_waited_does_not_start(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    del core.config.scenes["scn_ca1m000000"]
    await send(v2_client, "POST", f"{ALL}/start")
    async with core.playlists._lock:
        only_the_gone_one = {"items": [{"scene_id": "scn_ca1m000000"}]}
        changing = asyncio.create_task(v2_client.patch(EVENING, json=only_the_gone_one))
        await waits_for_its_turn(core, 1)
        starting = asyncio.create_task(v2_client.post(START))
        await waits_for_its_turn(core, 2)

    assert (await changing).status == 200
    await expect_problem(await starting, 409, "conflict")
    assert (await get(v2_client, PLAYER))[
        "playlist_id"
    ] == "pls_a110000000"  # it plays on


async def test_a_change_counts_at_once(
    v2_client: Client, clock: SimpleNamespace
) -> None:
    await send(v2_client, "POST", START)
    clock.now += 20
    items = [{"scene_id": "scn_br1ght0000"}, {**WARM, "duration_ms": 2 * MINUTE}]
    await send(v2_client, "PATCH", EVENING, {"items": items})
    player = await get(v2_client, PLAYER)
    assert player["scene_ids"] == ["scn_br1ght0000", "scn_warm000000"]
    assert (player["position"], player["remaining_ms"]) == (1, 100_000)


async def test_patches_at_once_all_count(v2_client: Client) -> None:
    changes: tuple[dict[str, object], ...] = (
        {"timing": {"jitter": {"factor_max": 3.0}}},
        {"timing": {"jitter": {"enabled": True}}},
        {"name": "Late"},
    )
    await asyncio.gather(
        *(send(v2_client, "PATCH", EVENING, change) for change in changes)
    )
    changed = await get(v2_client, EVENING)
    jitter = {"enabled": True, "factor_min": 1.0, "factor_max": 3.0}
    assert (changed["name"], changed["timing"]) == ("Late", {"jitter": jitter})


async def test_changes_and_starts_are_refused_in_safe_mode(v2_client: Client) -> None:
    core = core_of(v2_client)
    await send(v2_client, "POST", START)
    before = core.config.model_dump()
    enter_safe_mode(core)
    for method, path, body in (
        ("POST", A, {"name": "New", "items": NONE}),
        ("PATCH", EVENING, {"items": NONE}),
        ("PATCH", f"{A}/pls_n0svch0000", {"name": "New"}),
        ("DELETE", f"{A}/pls_n0svch0000", None),
        ("POST", f"{A}/pls_n0svch0000/start", None),
    ):
        resp = await v2_client.request(method, path, json=body)
        await expect_problem(resp, 409, "safe-mode")
    assert core.config.model_dump() == before
    assert (await send(v2_client, "PATCH", PLAYER, {"paused": True}))["paused"]
    assert await send(v2_client, "POST", f"{PLAYER}/stop") == NOTHING_PLAYS


async def test_a_change_is_told_once(v2_client: Client) -> None:
    core = core_of(v2_client)
    await send(v2_client, "PATCH", EVENING, {"name": "Late"})
    assert (await v2_client.delete(ALL)).status == 204
    assert resource_changes(core) == [
        ("playlist", "pls_ev3n1ng000", "changed"),
        ("playlist", "pls_a110000000", "removed"),
    ]


async def test_v1_and_v2_show_the_same_playlists(v2_client: Client) -> None:
    core = core_of(v2_client)
    async with TestClient(TestServer(build_app(core, (PlaylistsEndpoint,)))) as v1:
        in_v1 = (await (await v1.get("/api/playlists")).json())["playlists"]
    in_v2 = await (await v2_client.get(A)).json()
    assert [(p["id"], p["name"], len(p["items"])) for p in in_v1.values()] == [
        (p["id"], p["name"], len(p["items"])) for p in in_v2
    ]
