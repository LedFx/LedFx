"""What v2 says when LedFx switches lights off to make room for another one."""

import asyncio
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import Playlist, Scene, Segment
from ledfx.events import Resource, ResourceChangedEvent
from ledfx.playlists import PlaylistManager
from ledfx.scenes import SceneManager
from ledfx.virtuals import OffBecause
from tests.api_v2.virtuals_client import BIRD, IDS, Client, V, core_of, told
from tests.test_utilities.virtuals_core import add_virtual, running_core

MIRROR = f"{V}/{IDS.mirror}"
RED = {"type": "single_color", "config": {"color": "#ff0000"}}
# Of one half of the matrix, whose own light has the other half here.
HALF = "vrt_ha1f000000"
SCENE = "scn_m1rr0r0000"
BOTH = "scn_b0th000000"
STOPS = "scn_st0ps00000"
STOPS_FIRST = "scn_st0pf1rst0"
PLAYLIST = "pls_ev3n1ng000"

NOTHING: list[dict[str, str]] = []
BIRD_FOR_MIRROR = {
    "virtual_id": IDS.bird,
    "by_virtual_id": IDS.mirror,
    "reason": "same_leds",
}
MIRROR_FOR_BIRD = {
    "virtual_id": IDS.mirror,
    "by_virtual_id": IDS.bird,
    "reason": "same_leds",
}


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """dj bird and Mirror share LEDs, and dj bird is on."""
    for core in running_core(monkeypatch, IDS):
        core.virtuals.set_segments(
            VirtualIdStr(IDS.matrix), [Segment(IDS.matrix_device, 0, 31, False)]
        )
        add_virtual(core, HALF, "Half", [[IDS.matrix_device, 32, 63, False]])
        on = {"action": "activate", **RED}
        scenes: dict[str, dict[str, object]] = {
            SCENE: {IDS.mirror: on},
            BOTH: {IDS.mirror: on, IDS.bird: on},
            STOPS: {IDS.mirror: on, IDS.bird: {"action": "stop"}},
            STOPS_FIRST: {IDS.bird: {"action": "stop"}, IDS.mirror: on},
        }
        core.config.scenes = {
            scene_id: Scene.model_validate({"name": scene_id, "virtuals": virtuals})
            for scene_id, virtuals in scenes.items()
        }
        # Longer than any test takes, so that the first scene is still on at its end.
        items = [{"scene_id": each, "duration_ms": 600_000} for each in (SCENE, STOPS)]
        core.config.playlists = {
            PLAYLIST: Playlist.model_validate(
                {"id": PLAYLIST, "name": "Evening", "items": items}
            )
        }
        core.scenes = SceneManager(core)
        core.playlists = PlaylistManager(core)
        core.virtuals.set_effect(VirtualIdStr(IDS.bird), "rainbow", None)
        yield core


async def ask(client: Client, method: str, path: str, body: object = None) -> object:
    resp = await client.request(method, path, json=body)
    assert resp.status == 200, await resp.text()
    answer: object = await resp.json()
    return answer


async def switched_off(
    client: Client, method: str, path: str, body: object = None
) -> object:
    answer = await ask(client, method, path, body)
    assert isinstance(answer, dict)
    return answer["switched_off"]


async def off_because(client: Client, light: str) -> object:
    answer = await ask(client, "GET", light)
    assert isinstance(answer, dict)
    return answer["off_because"]


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("PUT", f"{MIRROR}/effect", RED),
        ("PUT", f"{MIRROR}/effect", {**RED, "restore_after_s": 60}),
        ("POST", f"{MIRROR}/apply-preset", {"type": "rainbow", "preset_id": "reset"}),
        ("POST", f"{V}/set-effect", {**RED, "virtual_ids": [IDS.mirror]}),
        ("POST", f"{BIRD}/copy-effect", {"virtual_ids": [IDS.mirror]}),
        ("POST", f"/api/v2/scenes/{SCENE}/activate", None),
    ],
    ids=["effect", "temporary", "preset", "set-effect", "copy-effect", "scene"],
)
async def test_an_answer_names_the_light_that_went_off(
    v2_client: Client, method: str, path: str, body: object
) -> None:
    assert await switched_off(v2_client, method, path, body) == [BIRD_FOR_MIRROR]
    assert await off_because(v2_client, BIRD) == BIRD_FOR_MIRROR
    assert await off_because(v2_client, MIRROR) is None


async def test_the_way_back_names_the_other_light(v2_client: Client) -> None:
    await ask(v2_client, "PUT", f"{MIRROR}/effect", RED)

    back = await ask(v2_client, "PATCH", BIRD, {"active": True})

    assert isinstance(back, dict)
    assert (back["active"], back["off_because"]) == (True, None)
    assert back["effect"]["type"] == "rainbow"
    assert back["switched_off"] == [MIRROR_FOR_BIRD]


async def test_new_segments_can_switch_a_light_off_too(v2_client: Client) -> None:
    apart = [{"device_id": IDS.strip, "start": 0, "end": 9, "invert": False}]
    whole = [{**apart[0], "end": 49}]
    await ask(v2_client, "PATCH", MIRROR, {"segments": [{**apart[0], "start": 5}]})
    assert (
        await switched_off(
            v2_client,
            "PATCH",
            BIRD,
            {"segments": [{**apart[0], "start": 20, "end": 49}]},
        )
        == NOTHING
    )
    assert await switched_off(v2_client, "PUT", f"{MIRROR}/effect", RED) == NOTHING

    assert await switched_off(v2_client, "PATCH", BIRD, {"segments": whole}) == [
        MIRROR_FOR_BIRD
    ]


async def test_an_answer_is_empty_when_nothing_went_off(v2_client: Client) -> None:
    """Also when the light is on already, and has its LEDs."""
    for method, path, body in (
        ("PUT", f"{BIRD}/effect", RED),
        ("PATCH", BIRD, {"active": True}),
        ("PATCH", BIRD, {"active": False}),
    ):
        assert await switched_off(v2_client, method, path, body) == NOTHING


async def test_a_device_shows_its_own_light_or_others(v2_client: Client) -> None:
    """They share no LED, but can't be on together."""
    await ask(v2_client, "PUT", f"{V}/{IDS.matrix}/effect", RED)
    assert await switched_off(v2_client, "PUT", f"{V}/{HALF}/effect", RED) == [
        {"virtual_id": IDS.matrix, "by_virtual_id": HALF, "reason": "same_device"}
    ]


async def test_a_scene_with_two_lights_that_share_leds(v2_client: Client) -> None:
    """Mirror goes on first, and off again for dj bird."""
    path = f"/api/v2/scenes/{BOTH}/activate"
    assert await ask(v2_client, "POST", path) == {
        "not_set": NOTHING,
        "switched_off": [MIRROR_FOR_BIRD],
    }
    assert await off_because(v2_client, BIRD) is None


@pytest.mark.parametrize("scene_id", [STOPS, STOPS_FIRST])
async def test_a_light_that_the_scene_stops_is_not_named(
    v2_client: Client, scene_id: str
) -> None:
    """Also when its effect still fades out as the other light goes on."""
    path = f"/api/v2/scenes/{scene_id}/activate"
    assert await switched_off(v2_client, "POST", path) == NOTHING
    assert await off_because(v2_client, BIRD) is None


async def test_the_player_names_what_went_off_for_its_scene(
    v2_client: Client,
) -> None:
    core_of(v2_client).loop = asyncio.get_running_loop()
    start = f"/api/v2/playlists/{PLAYLIST}/start"
    player = "/api/v2/playlist-player"
    try:
        assert await switched_off(v2_client, "POST", start) == [BIRD_FOR_MIRROR]
        assert await switched_off(v2_client, "GET", player) == [BIRD_FOR_MIRROR]

        # What happened when the scene began, whatever is on by now.
        await ask(v2_client, "PATCH", BIRD, {"active": True})
        assert await switched_off(v2_client, "GET", player) == [BIRD_FOR_MIRROR]
    finally:
        assert await switched_off(v2_client, "POST", f"{player}/stop") == NOTHING


async def test_a_playlist_that_starts_again_has_switched_nothing_off_yet(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    core.loop = asyncio.get_running_loop()
    await ask(v2_client, "POST", f"/api/v2/playlists/{PLAYLIST}/start")
    assert core.playlists.player().switched_off
    try:
        await core.playlists.start(PLAYLIST)  # its scene begins in the next turn
        assert core.playlists.player().switched_off == []
    finally:
        await core.playlists.stop()


async def test_a_paused_playlist_moved_to_another_scene_has_not_begun_it(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    core.loop = asyncio.get_running_loop()
    await ask(v2_client, "POST", f"/api/v2/playlists/{PLAYLIST}/start")
    try:
        await core.playlists.set_paused(True)
        items = [{"scene_id": STOPS}]
        await core.playlists.create_or_replace(
            {"id": PLAYLIST, "name": "Evening", "items": items}
        )
        player = core.playlists.player()
        assert (player.scene_id, player.switched_off) == (STOPS, [])
    finally:
        await core.playlists.stop()


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("PATCH", BIRD, {"active": False}),
        ("DELETE", f"{BIRD}/effect", None),
        ("DELETE", f"{BIRD}/effect-history/rainbow", None),
        ("POST", f"{V}/clear-effects", {"virtual_ids": [IDS.bird]}),
        ("DELETE", MIRROR, None),
    ],
    ids=[
        "switched off by hand",
        "its effect is stopped",
        "its effect is forgotten",
        "effects are cleared",
        "the other is deleted",
    ],
)
async def test_the_reason_goes_and_a_notice_says_so(
    v2_client: Client, method: str, path: str, body: object
) -> None:
    await ask(v2_client, "PUT", f"{MIRROR}/effect", RED)
    core_of(v2_client).events.fire_event.reset_mock()

    resp = await v2_client.request(method, path, json=body)

    assert resp.ok, await resp.text()
    assert await off_because(v2_client, BIRD) is None
    assert (Resource.VIRTUAL, IDS.bird, "changed") in told(v2_client)


async def test_a_temporary_effect_gives_the_light_back(v2_client: Client) -> None:
    await ask(v2_client, "PUT", f"{MIRROR}/effect", {**RED, "restore_after_s": 60})
    assert (await v2_client.post(f"{MIRROR}/restore-effect")).status == 204

    bird = await ask(v2_client, "GET", BIRD)

    assert isinstance(bird, dict)
    assert (bird["active"], bird["off_because"]) == (True, None)


async def test_a_light_that_only_ran_for_a_temporary_effect_goes_off_with_it(
    v2_client: Client,
) -> None:
    """Another light took its place meanwhile, but it would be off without that."""
    await ask(v2_client, "PUT", f"{MIRROR}/effect", {**RED, "restore_after_s": 60})
    await ask(v2_client, "PATCH", BIRD, {"active": True})
    assert await off_because(v2_client, MIRROR) == MIRROR_FOR_BIRD
    core_of(v2_client).events.fire_event.reset_mock()

    assert (await v2_client.post(f"{MIRROR}/restore-effect")).status == 204

    mirror = await ask(v2_client, "GET", MIRROR)
    assert isinstance(mirror, dict)
    assert (mirror["effect"], mirror["off_because"]) == (None, None)
    assert (Resource.VIRTUAL, IDS.mirror, "changed") in told(v2_client)


async def test_a_light_that_was_off_before_a_temporary_effect_is_off_again(
    v2_client: Client,
) -> None:
    await ask(v2_client, "PUT", f"{MIRROR}/effect", RED)
    await ask(v2_client, "PATCH", MIRROR, {"active": False})
    await ask(v2_client, "PUT", f"{MIRROR}/effect", {**RED, "restore_after_s": 60})
    await ask(v2_client, "PATCH", BIRD, {"active": True})
    assert await off_because(v2_client, MIRROR) == MIRROR_FOR_BIRD

    assert (await v2_client.post(f"{MIRROR}/restore-effect")).status == 204

    mirror = await ask(v2_client, "GET", MIRROR)
    assert isinstance(mirror, dict)
    assert mirror["effect"]["type"] == "single_color"
    assert (mirror["active"], mirror["off_because"]) == (False, None)


@pytest.mark.parametrize("renewed", [False, True])
async def test_a_reason_comes_back_after_a_temporary_effect(
    v2_client: Client, renewed: bool
) -> None:
    """dj bird is off for Mirror, and shows something for a while."""
    await ask(v2_client, "PUT", f"{MIRROR}/effect", RED)
    for _ in range(2 if renewed else 1):
        await ask(v2_client, "PUT", f"{BIRD}/effect", {**RED, "restore_after_s": 60})
    assert await off_because(v2_client, BIRD) is None
    core_of(v2_client).events.fire_event.reset_mock()

    assert (await v2_client.post(f"{BIRD}/restore-effect")).status == 204

    assert await off_because(v2_client, BIRD) == BIRD_FOR_MIRROR
    assert await off_because(v2_client, MIRROR) is None
    assert (Resource.VIRTUAL, IDS.bird, "changed") in told(v2_client)


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [("PATCH", BIRD, {"active": False}), ("DELETE", MIRROR, None)],
    ids=["switched off by hand", "the other is deleted"],
)
async def test_a_reason_that_went_during_a_temporary_effect_stays_away(
    v2_client: Client, method: str, path: str, body: object
) -> None:
    await ask(v2_client, "PUT", f"{MIRROR}/effect", RED)
    await ask(v2_client, "PUT", f"{BIRD}/effect", {**RED, "restore_after_s": 60})
    resp = await v2_client.request(method, path, json=body)
    assert resp.ok, await resp.text()

    assert (await v2_client.post(f"{BIRD}/restore-effect")).status == 204

    assert await off_because(v2_client, BIRD) is None


async def test_a_refused_start_switches_nothing_off(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    mirror = core_of(v2_client).virtuals.get_or_raise(VirtualIdStr(IDS.mirror))
    monkeypatch.setattr(
        mirror, "activate", MagicMock(side_effect=RuntimeError("refused"))
    )
    resp = await v2_client.put(f"{MIRROR}/effect", json=RED)
    assert resp.status == 409
    assert await off_because(v2_client, BIRD) is None


async def test_a_restart_says_it_again(v2_client: Client) -> None:
    """Both are stored as on, and the later one in the list gets the LEDs."""
    await ask(v2_client, "PUT", f"{MIRROR}/effect", RED)
    virtuals = core_of(v2_client).virtuals
    entries = [virtual.entry.model_copy(deep=True) for virtual in virtuals.values()]
    for entry in entries:
        virtuals.get_or_raise(entry.id).active = False
        virtuals.destroy(entry.id)

    virtuals.create_from_config(entries)

    assert await off_because(v2_client, BIRD) == BIRD_FOR_MIRROR


async def test_each_light_is_noted_once_also_by_steps_inside_others(
    v2_ledfx: MagicMock,
) -> None:
    virtuals = v2_ledfx.virtuals
    bird, mirror = VirtualIdStr(IDS.bird), VirtualIdStr(IDS.mirror)
    bird_went_off = [OffBecause(IDS.bird, IDS.mirror, "same_leds")]
    with virtuals.noting_switched_off() as all_steps:
        virtuals.set_effect(mirror, "rainbow", None)
        virtuals.set_active(bird, True)
        with virtuals.noting_switched_off() as last_step:
            virtuals.set_active(mirror, True)
    assert (all_steps, last_step) == (bird_went_off, bird_went_off)


async def test_the_reason_that_lasts_beyond_temporary_effects(
    v2_ledfx: MagicMock,
) -> None:
    """What a silence scene puts back with the light."""
    virtuals = v2_ledfx.virtuals
    bird, mirror = VirtualIdStr(IDS.bird), VirtualIdStr(IDS.mirror)
    bird_for_mirror = OffBecause(IDS.bird, IDS.mirror, "same_leds")

    virtuals.set_effect(mirror, "rainbow", None, fallback=60)
    assert virtuals.lasting_off_because(bird) is None  # it comes back
    virtuals.fire_fallback(mirror)

    virtuals.set_effect(bird, "rainbow", None, fallback=60)
    virtuals.set_effect(mirror, "rainbow", None)
    assert virtuals.lasting_off_because(bird) == bird_for_mirror

    virtuals.fire_fallback(bird)
    virtuals.set_effect(bird, "rainbow", None, fallback=60)
    assert virtuals.lasting_off_because(bird) == bird_for_mirror


async def test_a_light_names_the_one_that_has_its_leds_for_good(
    v2_ledfx: MagicMock,
) -> None:
    """Mirror took some of dj bird's LEDs for a while, and Lamp others for good."""
    virtuals = v2_ledfx.virtuals
    bird, mirror = VirtualIdStr(IDS.bird), VirtualIdStr(IDS.mirror)
    lamp = VirtualIdStr("vrt_1amp000000")
    add_virtual(v2_ledfx, lamp, "Lamp", [[IDS.strip, 20, 29, False]])
    bird_for_lamp = OffBecause(IDS.bird, lamp, "same_leds")

    virtuals.set_effect(mirror, "rainbow", None, fallback=60)
    virtuals.set_effect(lamp, "rainbow", None)
    assert virtuals.lasting_off_because(bird) == bird_for_lamp

    v2_ledfx.events.fire_event.reset_mock()
    virtuals.fire_fallback(mirror)
    assert virtuals.get_or_raise(bird).off_because == bird_for_lamp
    changed = [
        event.id
        for (event,), _ in v2_ledfx.events.fire_event.call_args_list
        if isinstance(event, ResourceChangedEvent)
    ]
    assert IDS.bird in changed


async def test_a_light_whose_effect_was_stopped_names_none(
    v2_ledfx: MagicMock,
) -> None:
    """Its effect still fades out as the others take its LEDs."""
    virtuals = v2_ledfx.virtuals
    bird, mirror = VirtualIdStr(IDS.bird), VirtualIdStr(IDS.mirror)
    lamp = VirtualIdStr("vrt_1amp000000")
    add_virtual(v2_ledfx, lamp, "Lamp", [[IDS.strip, 20, 29, False]])

    virtuals.clear_effect(bird)
    virtuals.set_effect(mirror, "rainbow", None, fallback=60)
    virtuals.set_effect(lamp, "rainbow", None)
    assert virtuals.lasting_off_because(bird) is None

    virtuals.fire_fallback(mirror)
    assert virtuals.get_or_raise(bird).off_because is None


@pytest.mark.parametrize("shows_temporary", [False, True])
async def test_a_refused_way_back_keeps_the_reason(
    v2_client: Client, shows_temporary: bool
) -> None:
    await ask(v2_client, "PUT", f"{MIRROR}/effect", RED)
    if shows_temporary:
        await ask(v2_client, "PUT", f"{BIRD}/effect", {**RED, "restore_after_s": 60})
        await ask(v2_client, "PATCH", MIRROR, {"active": True})

    no_leds = {"segments": NOTHING, "active": True}
    assert (await v2_client.patch(BIRD, json=no_leds)).status == 409
    assert await off_because(v2_client, BIRD) == BIRD_FOR_MIRROR

    assert (await v2_client.post(f"{BIRD}/restore-effect")).status == 204
    assert await off_because(v2_client, BIRD) == BIRD_FOR_MIRROR


async def test_a_light_names_the_next_one_that_has_its_leds_for_a_while(
    v2_ledfx: MagicMock,
) -> None:
    virtuals = v2_ledfx.virtuals
    bird, mirror = VirtualIdStr(IDS.bird), VirtualIdStr(IDS.mirror)
    lamp = VirtualIdStr("vrt_1amp000000")
    add_virtual(v2_ledfx, lamp, "Lamp", [[IDS.strip, 20, 29, False]])
    virtuals.set_effect(mirror, "rainbow", None, fallback=60)
    virtuals.set_effect(lamp, "rainbow", None, fallback=60)

    virtuals.fire_fallback(mirror)
    assert virtuals.get_or_raise(bird).off_because == OffBecause(
        IDS.bird, lamp, "same_leds"
    )

    virtuals.fire_fallback(lamp)
    assert virtuals.get_or_raise(bird).active
    assert virtuals.get_or_raise(bird).off_because is None


async def test_a_light_names_the_lasting_one_of_two_that_have_its_leds(
    v2_ledfx: MagicMock,
) -> None:
    """Mirror has some for a while and comes first, Lamp has others for good."""
    virtuals = v2_ledfx.virtuals
    bird, mirror = VirtualIdStr(IDS.bird), VirtualIdStr(IDS.mirror)
    lamp, shelf = VirtualIdStr("vrt_1amp000000"), VirtualIdStr("vrt_she1f00000")
    add_virtual(v2_ledfx, lamp, "Lamp", [[IDS.strip, 20, 29, False]])
    add_virtual(v2_ledfx, shelf, "Shelf", [[IDS.strip, 30, 39, False]])
    virtuals.set_effect(shelf, "rainbow", None, fallback=60)
    virtuals.set_effect(mirror, "rainbow", None, fallback=60)
    virtuals.set_effect(lamp, "rainbow", None)

    virtuals.fire_fallback(shelf)

    assert virtuals.get_or_raise(bird).off_because == OffBecause(
        IDS.bird, lamp, "same_leds"
    )


async def test_a_refused_way_back_keeps_the_reason_from_before(
    v2_client: Client,
) -> None:
    """dj bird was off for Mirror. Lamp has only taken its LEDs since."""
    core = core_of(v2_client)
    lamp = "vrt_1amp000000"
    add_virtual(core, lamp, "Lamp", [[IDS.strip, 20, 29, False]])
    await ask(v2_client, "PUT", f"{MIRROR}/effect", RED)
    await ask(v2_client, "PUT", f"{BIRD}/effect", {**RED, "restore_after_s": 60})
    await ask(v2_client, "PUT", f"{V}/{lamp}/effect", RED)
    bird_for_lamp = {**BIRD_FOR_MIRROR, "by_virtual_id": lamp}
    assert await off_because(v2_client, BIRD) == bird_for_lamp

    no_leds = {"segments": NOTHING, "active": True}
    assert (await v2_client.patch(BIRD, json=no_leds)).status == 409
    assert await off_because(v2_client, BIRD) == bird_for_lamp

    assert (await v2_client.post(f"{BIRD}/restore-effect")).status == 204
    assert await off_because(v2_client, BIRD) == BIRD_FOR_MIRROR
