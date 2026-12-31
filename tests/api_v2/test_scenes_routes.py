"""/api/v2/scenes over the real SceneManager and VirtualManager."""

from collections.abc import Iterator
from typing import NotRequired, TypedDict
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import Preset, Scene, SceneVirtual
from ledfx.playlists import PlaylistManager
from ledfx.scenes import SceneManager
from tests.api_v2.virtuals_client import (
    BIRD,
    IDS,
    NO_VIRTUAL,
    Client,
    EffectJson,
    V,
    core_of,
    expect_problem,
)
from tests.test_utilities.palette import gradient_id, saved_gradients
from tests.test_utilities.virtuals_core import enter_safe_mode, running_core

S = "/api/v2/scenes"
SLOW = "slow"
PARTY = "scn_party00000"
# One entry of every kind that a stored scene can hold.
EVERY = "scn_every00000"
NO_SCENE = "scn_gh0st00000"
# A virtual deleted long ago.
LOST = VirtualId("lost light")

DUSK = "linear-gradient(90deg, #0000ff 0%, #800080 100%)"
DAWN = "linear-gradient(90deg, #ff0000 0%, #ffff00 100%)"
RED = {"type": "single_color", "config": {"color": "#ff0000"}}


class PresetRefJson(TypedDict):
    type: str
    preset_id: str


class EntryJson(TypedDict):
    virtual_id: str
    action: str
    effect: NotRequired[EffectJson | None]
    preset: NotRequired[PresetRefJson | None]
    matching_preset_id: NotRequired[str | None]


class SceneJson(TypedDict):
    id: str
    name: str
    image: str | None
    tags: list[str]
    active: bool
    virtuals: list[EntryJson]


NO_SETTINGS: dict[str, object] = {}
NO_ENTRIES: list[EntryJson] = []
SLOW_REF = {"type": "rainbow", "preset_id": SLOW}
EVERY_ENTRY: dict[str, dict[str, object]] = {
    # With an action of its own, and as v1 wrote them before actions.
    IDS.bird: {"action": "activate", "type": "rainbow", "preset": SLOW},
    IDS.matrix: {"type": "rainbow", "config": {"speed": 3.0}},
    IDS.mirror: {"action": "activate", "type": "nosuchtype", "config": {"x": 1}},
    IDS.empty: NO_SETTINGS,
    LOST: {"action": "activate", "type": "single_color", "config": NO_SETTINGS},
}


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in running_core(monkeypatch, IDS):
        core.config.user_presets = {
            "rainbow": {SLOW: Preset(name="Slow", config={"speed": 0.5})}
        }
        party = {
            "name": "Party",
            "scene_image": "cake.png",
            "scene_tags": "a,b",
            "scene_puturl": "http://example.invalid/hook",
            "scene_payload": "{}",
            "scene_midiactivate": "note 60",
            "virtuals": {IDS.bird: {"action": "activate", **RED}},
        }
        every = {"name": "Every", "virtuals": EVERY_ENTRY}
        core.config.scenes = {
            PARTY: Scene.model_validate(party),
            EVERY: Scene.model_validate(every),
        }
        core.scenes = SceneManager(core)
        core.playlists = PlaylistManager(core)
        yield core


def _stored(client: Client, scene_id: str) -> Scene:
    scene: Scene = core_of(client).config.scenes[scene_id]
    return scene


def _stored_entries(client: Client, scene_id: str) -> dict[str, SceneVirtual]:
    """A copy, to compare with what is stored later."""
    virtuals = _stored(client, scene_id).virtuals
    return {str(key): entry.model_copy(deep=True) for key, entry in virtuals.items()}


async def _get(client: Client, scene_id: str) -> SceneJson:
    resp = await client.get(f"{S}/{scene_id}")
    assert resp.status == 200, await resp.text()
    scene: SceneJson = await resp.json()
    return scene


async def _entries(client: Client, scene_id: str) -> dict[str, EntryJson]:
    scene = await _get(client, scene_id)
    return {entry["virtual_id"]: entry for entry in scene["virtuals"]}


async def _change(client: Client, scene_id: str, **changes: object) -> SceneJson:
    resp = await client.patch(f"{S}/{scene_id}", json=changes)
    assert resp.status == 200, await resp.text()
    scene: SceneJson = await resp.json()
    return scene


async def _refused(
    client: Client, entry: dict[str, object], *loc: str | int, scene_id: str = PARTY
) -> str:
    """The type of the 422 that a PATCH with this entry gets at loc."""
    before = _stored(client, scene_id).model_copy(deep=True)
    resp = await client.patch(f"{S}/{scene_id}", json={"virtuals": [entry]})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "virtuals", *loc]
    assert _stored(client, scene_id) == before
    return problem["errors"][0]["type"]


async def test_scenes_are_listed_as_they_are_read(v2_client: Client) -> None:
    resp = await v2_client.get(S)
    assert resp.status == 200, await resp.text()
    scenes: list[SceneJson] = await resp.json()
    assert scenes == [await _get(v2_client, PARTY), await _get(v2_client, EVERY)]
    await expect_problem(await v2_client.get(f"{S}/{NO_SCENE}"), 404, "not-found")


async def test_a_scene_shows_what_each_light_gets(v2_client: Client) -> None:
    scene = await _get(v2_client, PARTY)

    assert (scene["name"], scene["image"], scene["tags"]) == (
        "Party",
        "cake.png",
        ["a", "b"],
    )
    [entry] = scene["virtuals"]
    assert (entry["virtual_id"], entry["action"]) == (IDS.bird, "activate")
    assert entry["effect"] is not None
    assert entry["effect"]["config"]["color"] == "#ff0000"
    assert "blur" in entry["effect"]["config"]  # settings it doesn't store too
    assert (entry["preset"], entry["matching_preset_id"]) == (None, "reset")


async def test_what_only_the_old_web_page_uses_is_not_shown(v2_client: Client) -> None:
    scene = await _get(v2_client, PARTY)
    assert not {"scene_midiactivate", "scene_puturl", "scene_payload"} & scene.keys()
    assert "note 60" not in str(scene)


async def test_every_kind_of_entry_can_be_read(v2_client: Client) -> None:
    entries = await _entries(v2_client, EVERY)

    follows = entries[IDS.bird]
    assert follows["preset"] == SLOW_REF
    assert follows["effect"] is not None
    assert follows["effect"]["config"]["speed"] == 0.5
    assert follows["matching_preset_id"] == SLOW
    old = entries[IDS.matrix]
    assert (old["action"], old["preset"]) == ("activate", None)
    gone = entries[IDS.mirror]
    assert gone["effect"] == {
        "type": "nosuchtype",
        "config": {"x": 1},
        "available": False,
    }
    assert gone["matching_preset_id"] is None
    assert entries[IDS.empty] == {"virtual_id": IDS.empty, "action": "ignore"}
    assert entries[LOST]["action"] == "activate"


async def test_entries_sent_back_as_read_change_nothing(v2_client: Client) -> None:
    before = _stored(v2_client, EVERY).model_copy(deep=True)
    read = await _get(v2_client, EVERY)

    answered = await _change(v2_client, EVERY, virtuals=read["virtuals"])

    assert _stored(v2_client, EVERY) == before
    assert answered == read


@pytest.mark.parametrize(
    "stored",
    [
        {"action": "activate"},
        {"action": "activate", "type": "rainbow"},
        {"type": "rainbow", "preset": "deleted-long-ago"},
        {
            "action": "activate",
            "type": "rainbow",
            "preset": SLOW,
            "config": {"speed": 9},
        },
        {"action": "activate", "type": "rainbow", "config": {"speed": 999}},
        {"action": "activate", "type": "nosuchtype", "preset": "gone"},
        {"action": "stop", "type": "rainbow", "config": {"speed": 1}},
        {"action": "ignore"},
        # v1 has no limits here, and stores presets under ids as long as these.
        {"action": "activate", "type": "", "config": NO_SETTINGS},
        {"action": "activate", "type": "x" * 129, "config": NO_SETTINGS},
        {"action": "activate", "type": "rainbow", "preset": "x" * 129},
    ],
)
async def test_an_odd_entry_sent_back_as_read_is_kept(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch, stored: dict[str, object]
) -> None:
    """What old versions of LedFx and other clients left in a scene."""
    # Answers with a stored value beyond the bounds, as in production.
    monkeypatch.setenv("LEDFX_API_VALIDATE_RESPONSES", "0")
    core_of(v2_client).config.scenes[PARTY] = Scene.model_validate(
        {"name": "Party", "virtuals": {IDS.bird: stored}}
    )
    before = _stored_entries(v2_client, PARTY)

    read = await _get(v2_client, PARTY)
    await _change(v2_client, PARTY, virtuals=read["virtuals"])
    await _change(v2_client, PARTY, name="Ball")

    assert _stored_entries(v2_client, PARTY) == before


async def test_an_entry_can_change_next_to_those_kept(v2_client: Client) -> None:
    expected = _stored_entries(v2_client, EVERY)
    expected[IDS.empty] = SceneVirtual(action="stop")
    entries = await _entries(v2_client, EVERY)
    entries[IDS.empty] = {"virtual_id": IDS.empty, "action": "stop"}

    await _change(v2_client, EVERY, virtuals=list(entries.values()))

    assert _stored_entries(v2_client, EVERY) == expected


async def test_a_change_keeps_what_v2_does_not_show(v2_client: Client) -> None:
    await _change(v2_client, PARTY, name="Ball")
    await _change(v2_client, PARTY, virtuals=NO_ENTRIES)
    await _change(
        v2_client,
        PARTY,
        name="Gala",
        image="x.png",
        tags=[],
        virtuals=NO_ENTRIES,
    )
    resp = await v2_client.post(f"{S}/{PARTY}/snapshot", json={})
    assert resp.status == 200, await resp.text()

    scene = _stored(v2_client, PARTY)
    assert (scene.name, scene.scene_image, scene.scene_tags) == (
        "Gala",
        "image:x.png",
        None,
    )
    assert scene.scene_midiactivate == "note 60"
    assert scene.scene_puturl == "http://example.invalid/hook"
    assert scene.scene_payload == "{}"


@pytest.mark.parametrize(
    ("stored", "shown"),
    [(None, []), ("", []), (" a, b c,,\u00e9 ", ["a", "b c", "\u00e9"])],
)
async def test_tags_are_a_list(
    v2_client: Client, stored: str | None, shown: list[str]
) -> None:
    """v1 and the page of LedFx 2 have them in one text, with commas."""
    _stored(v2_client, PARTY).scene_tags = stored
    assert (await _get(v2_client, PARTY))["tags"] == shown

    await _change(v2_client, PARTY, name="Ball")
    assert _stored(v2_client, PARTY).scene_tags == stored

    changed = await _change(v2_client, PARTY, tags=["loud", " late night "])
    assert changed["tags"] == ["loud", "late night"]
    assert _stored(v2_client, PARTY).scene_tags == "loud,late night"


@pytest.mark.parametrize(
    "tags", [["x" * 200], ["a\tb"], [f"tag {number}" for number in range(101)]]
)
async def test_tags_that_api_v1_took_stay_when_something_else_changes(
    v2_client: Client, tags: list[str]
) -> None:
    text = ",".join(tags)
    _stored(v2_client, PARTY).scene_tags = text
    assert (await _get(v2_client, PARTY))["tags"] == tags

    changed = await _change(v2_client, PARTY, name="Ball")
    assert (changed["name"], changed["tags"]) == ("Ball", tags)
    assert _stored(v2_client, PARTY).scene_tags == text


async def test_tags_are_trimmed_beside_a_setting_that_v2_would_refuse(
    v2_client: Client,
) -> None:
    _stored(v2_client, PARTY).scene_image = f"image:{'x' * 3000}.png"
    await _change(v2_client, PARTY, tags=[" late night "])
    assert _stored(v2_client, PARTY).scene_tags == "late night"


@pytest.mark.parametrize("tag", ["", "  ", "a,b", "a\nb", "a\u2028b", "x" * 129, None])
async def test_a_tag_that_the_list_cannot_hold_is_refused(
    v2_client: Client, tag: str | None
) -> None:
    resp = await v2_client.patch(f"{S}/{PARTY}", json={"tags": ["ok", tag]})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "tags", 1]
    assert _stored(v2_client, PARTY).scene_tags == "a,b"


@pytest.mark.parametrize(
    ("stored", "shown"),
    [
        ("image:file:///my cat.png", "my cat.png"),
        ("image: icons/led.png", "icons/led.png"),
        ("image:builtin://skull.gif", "builtin://skull.gif"),
        ("image:https://example.com/a?id=1", "https://example.com/a?id=1"),
        ("parties/cat.webp", "parties/cat.webp"),
        ("https://example.com/cat", "https://example.com/cat"),
        # The names of icons
        ("Wallpaper", None),
        ("mdi:party-popper", None),
        ("yz:logo2", None),
        ("", None),
    ],
)
async def test_the_image_is_a_picture_or_null(
    v2_client: Client, stored: str, shown: str | None
) -> None:
    """The page of LedFx 2 can also show an icon, and writes a picture as image:…"""
    _stored(v2_client, PARTY).scene_image = stored
    assert (await _get(v2_client, PARTY))["image"] == shown

    await _change(v2_client, PARTY, name="Ball")
    await _change(v2_client, PARTY, image=shown)
    assert _stored(v2_client, PARTY).scene_image == stored


@pytest.mark.parametrize(
    ("stored", "shown"),
    [
        ("image:../cat.png", "../cat.png"),
        ("image:image:cat.png", "image:cat.png"),
        (f"image:{'x' * 3000}.png", f"{'x' * 3000}.png"),
    ],
)
async def test_an_image_that_api_v1_took_stays_when_something_else_changes(
    v2_client: Client, stored: str, shown: str
) -> None:
    _stored(v2_client, PARTY).scene_image = stored
    changed = await _change(v2_client, PARTY, name="Ball")
    assert (changed["name"], changed["image"]) == ("Ball", shown)
    assert _stored(v2_client, PARTY).scene_image == stored


async def test_an_image_is_stored_as_ledfx_2s_page_reads_it(
    v2_client: Client,
) -> None:
    for image, stored in (
        ("my cat.png", "image:my cat.png"),
        ("builtin://skull.gif", "image:builtin://skull.gif"),
        ("https://example.com/cat", "image:https://example.com/cat"),
        (None, "Wallpaper"),
    ):
        assert (await _change(v2_client, PARTY, image=image))["image"] == image
        assert _stored(v2_client, PARTY).scene_image == stored


@pytest.mark.parametrize(
    "image",
    ["Wallpaper", "mdi:party-popper", "", "image:x.png", "file:///x.png", "a/../x.png"],
)
async def test_an_image_that_is_no_picture_is_refused(
    v2_client: Client, image: str
) -> None:
    resp = await v2_client.patch(f"{S}/{PARTY}", json={"image": image})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "image"]
    assert _stored(v2_client, PARTY).scene_image == "cake.png"


async def test_a_name_in_use_is_a_conflict(v2_client: Client) -> None:
    renamed = await v2_client.patch(f"{S}/{PARTY}", json={"name": "EVERY"})
    await expect_problem(renamed, 409, "conflict")
    created = await v2_client.post(S, json={"name": "party "})
    await expect_problem(created, 409, "conflict")
    assert _stored(v2_client, PARTY).name == "Party"
    assert len(core_of(v2_client).config.scenes) == 2


@pytest.mark.parametrize(
    ("change", "loc", "type_"),
    [
        *(
            (
                {"effect": {"type": "rainbow", "config": config}},
                ["effect", "config"],
                "model_type",
            )
            for config in (None, 5, "x", ["x"])
        ),
        ({"effect": {"config": {}}}, ["effect", "type"], "missing"),
        ({"effect": 5}, ["effect"], "model_type"),
        ({"preset": {"type": "rainbow"}}, ["preset", "preset_id"], "missing"),
        ({"activate": 1}, ["activate"], "extra_forbidden"),
        ({"virtual_id": 5}, ["virtual_id"], "string_type"),
        ({"action": "stop", "effect": None}, ["effect"], "extra_forbidden"),
        ({"action": "nosuch"}, [], "union_tag_invalid"),
    ],
)
async def test_what_is_wrong_in_an_entry_has_its_place_in_it(
    v2_client: Client, change: dict[str, object], loc: list[str], type_: str
) -> None:
    entry = {"virtual_id": IDS.bird, "action": "activate", "effect": RED, **change}
    for method, path, body in (
        ("POST", S, {"name": "New", "virtuals": [entry]}),
        ("PATCH", f"{S}/{PARTY}", {"virtuals": [entry]}),
    ):
        resp = await v2_client.request(method, path, json=body)
        problem = await expect_problem(resp, 422, "validation")
        [error] = problem["errors"]
        assert (error["loc"], error["type"]) == (["body", "virtuals", 0, *loc], type_)
        # The text of pydantic's own would name a class of LedFx.
        assert "instance of" not in error["msg"]


async def test_an_entry_can_have_settings_of_its_own(v2_client: Client) -> None:
    entry = {"virtual_id": IDS.bird, "action": "activate", "effect": RED}
    await _change(v2_client, EVERY, virtuals=[entry])
    [stored] = _stored(v2_client, EVERY).virtuals.values()
    assert stored == SceneVirtual.model_validate({"action": "activate", **RED})


async def test_an_entry_can_follow_a_preset(v2_client: Client) -> None:
    """It gets what the preset has at that time, not what it had when saved."""
    entry = {"virtual_id": IDS.bird, "action": "activate", "preset": SLOW_REF}
    await _change(v2_client, PARTY, virtuals=[entry])
    core_of(v2_client).presets.create_or_replace("rainbow", "Slow", {"speed": 0.25})

    shown = (await _entries(v2_client, PARTY))[IDS.bird]
    assert shown["effect"] is not None
    assert shown["effect"]["config"]["speed"] == 0.25
    await v2_client.post(f"{S}/{PARTY}/activate")
    running = await (await v2_client.get(f"{BIRD}/effect")).json()
    assert running["config"]["speed"] == 0.25


async def test_a_changed_setting_next_to_a_preset_is_refused(
    v2_client: Client,
) -> None:
    """The preset would win, and the change be lost without a word."""
    entry = dict((await _entries(v2_client, EVERY))[IDS.bird])
    entry["effect"] = {"type": "rainbow", "config": {"speed": 0.75}}

    type_ = await _refused(v2_client, entry, 0, "effect", scene_id=EVERY)
    assert type_ == "settings_not_of_preset"

    await _change(v2_client, EVERY, virtuals=[{**entry, "preset": None}])
    stored = _stored_entries(v2_client, EVERY)[IDS.bird]
    assert (stored.preset, stored.config) == (None, {"speed": 0.75})


async def test_a_new_entry_may_hold_a_preset_and_its_settings(
    v2_client: Client,
) -> None:
    """An entry copied from another scene, for another light."""
    entry = dict((await _entries(v2_client, EVERY))[IDS.bird])
    entry["virtual_id"] = IDS.matrix
    await _change(v2_client, PARTY, virtuals=[entry])
    stored = _stored_entries(v2_client, PARTY)[IDS.matrix]
    assert (stored.type, stored.preset) == ("rainbow", SLOW)


async def test_the_matching_preset_in_a_request_is_ignored(v2_client: Client) -> None:
    entry = {
        "virtual_id": IDS.bird,
        "action": "activate",
        "effect": {"type": "rainbow", "config": NO_SETTINGS},
        "matching_preset_id": "cascade",
    }
    scene = await _change(v2_client, PARTY, virtuals=[entry])
    assert scene["virtuals"][0].get("matching_preset_id") == "reset"


async def test_an_entry_that_cannot_work_is_refused(v2_client: Client) -> None:
    def entry(**of: object) -> dict[str, object]:
        return {"virtual_id": IDS.bird, "action": "activate", **of}

    await _refused(v2_client, entry(), 0)
    await _refused(
        v2_client, {"virtual_id": "ghost", "action": "stop"}, 0, "virtual_id"
    )
    gone = {"type": "nosuchtype", "config": NO_SETTINGS}
    await _refused(v2_client, entry(effect=gone), 0, "effect", "type")
    fast = {"type": "rainbow", "config": {"speed": "fast"}}
    await _refused(v2_client, entry(effect=fast), 0, "effect", "config", "speed")
    for ref in (
        {"type": "rainbow", "preset_id": "ghost"},
        {"type": "nosuchtype", "preset_id": "reset"},
    ):
        await _refused(v2_client, entry(preset=ref), 0, "preset")


async def test_a_light_can_be_in_a_scene_once(v2_client: Client) -> None:
    entry = {"virtual_id": IDS.bird, "action": "stop"}
    resp = await v2_client.patch(f"{S}/{PARTY}", json={"virtuals": [entry, entry]})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "virtuals", 1, "virtual_id"]


async def _run_red_on_bird(client: Client) -> None:
    resp = await client.put(f"{BIRD}/effect", json=RED)
    assert resp.status == 200, await resp.text()


async def test_create_saves_the_current_look(v2_client: Client) -> None:
    await _run_red_on_bird(v2_client)

    resp = await v2_client.post(S, json={"name": "Now"})

    assert resp.status == 201, await resp.text()
    created: SceneJson = await resp.json()
    assert resp.headers["Location"] == f"{S}/{created['id']}"
    assert (created["image"], created["tags"], created["active"]) == (
        None,
        [],
        True,
    )
    actions = {entry["virtual_id"]: entry["action"] for entry in created["virtuals"]}
    assert actions == {
        IDS.bird: "activate",
        IDS.mirror: "stop",
        IDS.empty: "stop",
        IDS.matrix: "stop",
    }


async def _listed_as_active(client: Client) -> list[str]:
    scenes: list[SceneJson] = await (await client.get(S)).json()
    return [scene["id"] for scene in scenes if scene["active"]]


async def test_starting_a_saved_look_gives_that_look_again(v2_client: Client) -> None:
    """Also the darkness of a light that ran nothing when it was saved."""
    await _run_red_on_bird(v2_client)
    created: SceneJson = await (await v2_client.post(S, json={"name": "Now"})).json()
    matrix = f"{V}/{IDS.matrix}/effect"
    assert (await v2_client.put(matrix, json=RED)).status == 200
    assert (await _get(v2_client, created["id"]))["active"] is False
    assert created["id"] not in await _listed_as_active(v2_client)

    await v2_client.post(f"{S}/{created['id']}/activate")

    assert await (await v2_client.get(matrix)).json() is None
    assert (await _get(v2_client, created["id"]))["active"] is True
    assert created["id"] in await _listed_as_active(v2_client)


async def _saved_for_bird(client: Client) -> EntryJson:
    resp = await client.post(S, json={"name": "Now", "virtual_ids": [IDS.bird]})
    assert resp.status == 201, await resp.text()
    entry: EntryJson = (await resp.json())["virtuals"][0]
    return entry


async def test_a_saved_look_keeps_following_a_saved_gradient(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    core.config.user_gradients = saved_gradients({"Dusk": DUSK})
    linked = {"type": "gradient", "config": {"gradient": gradient_id(0)}}
    resp = await v2_client.put(f"{BIRD}/effect", json=linked)
    assert resp.status == 200, await resp.text()

    resp = await v2_client.post(S, json={"name": "Evening", "virtual_ids": [IDS.bird]})
    assert resp.status == 201, await resp.text()
    created: SceneJson = await resp.json()
    resp = await v2_client.post(
        f"{S}/{PARTY}/snapshot", json={"virtual_ids": [IDS.bird]}
    )
    assert resp.status == 200, await resp.text()

    core.palette.gradients.update(gradient_id(0), value=DAWN)
    for scene_id in (created["id"], PARTY):
        stored = _stored_entries(v2_client, scene_id)[IDS.bird].config
        assert stored is not None
        assert stored["gradient"] == gradient_id(0)
        scene = await _get(v2_client, scene_id)
        assert scene["active"]  # the light and the scene both changed
        shown = scene["virtuals"][0]["effect"]
        assert shown is not None
        assert shown["config"]["gradient"] == gradient_id(0)


async def test_a_preset_with_a_saved_gradient_is_compared_by_its_value(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    core.config.user_gradients = saved_gradients({"Dusk": DUSK})
    presets = core.config.user_presets
    presets["gradient"] = {SLOW: Preset(name="S", config={"gradient": gradient_id(0)})}
    entry = {
        "virtual_id": IDS.bird,
        "action": "activate",
        "effect": {"type": "gradient", "config": {"gradient": DUSK}},
    }

    alone = await _change(v2_client, PARTY, virtuals=[entry])
    assert alone["virtuals"][0]["matching_preset_id"] == SLOW

    ref = {"type": "gradient", "preset_id": SLOW}
    followed = await _change(v2_client, PARTY, virtuals=[{**entry, "preset": ref}])
    assert followed["virtuals"][0]["preset"] == ref


async def test_an_entry_with_the_id_of_no_gradient_is_refused(
    v2_client: Client,
) -> None:
    effect = {"type": "gradient", "config": {"gradient": gradient_id(0)}}
    entry: dict[str, object] = {
        "virtual_id": IDS.bird,
        "action": "activate",
        "effect": effect,
    }
    await _refused(v2_client, entry, 0, "effect", "config", "gradient")


async def test_a_paused_light_is_saved_with_its_effect(v2_client: Client) -> None:
    await _run_red_on_bird(v2_client)
    assert (await v2_client.patch(BIRD, json={"active": False})).status == 200

    entry = await _saved_for_bird(v2_client)

    assert entry.get("effect") == await (await v2_client.get(f"{BIRD}/effect")).json()


async def test_a_temporary_effect_is_not_saved(v2_client: Client) -> None:
    """What it replaced is, or "stop" when it replaced nothing."""
    temporary = {"type": "rainbow", "config": NO_SETTINGS, "restore_after_s": 60}
    assert (await v2_client.put(f"{BIRD}/effect", json=temporary)).status == 200
    assert (await _saved_for_bird(v2_client))["action"] == "stop"
    await v2_client.post(f"{BIRD}/restore-effect")

    await _run_red_on_bird(v2_client)
    red = await (await v2_client.get(f"{BIRD}/effect")).json()
    assert (await v2_client.put(f"{BIRD}/effect", json=temporary)).status == 200
    await v2_client.patch(f"{S}/{PARTY}", json={"virtuals": NO_ENTRIES})
    path = f"{S}/{PARTY}/snapshot"
    resp = await v2_client.post(path, json={"virtual_ids": [IDS.bird]})
    [entry] = (await resp.json())["virtuals"]
    assert (entry["action"], entry["effect"]) == ("activate", red)
    await v2_client.post(f"{BIRD}/restore-effect")


async def test_create_can_save_the_look_of_some_lights(v2_client: Client) -> None:
    await _run_red_on_bird(v2_client)
    resp = await v2_client.post(S, json={"name": "Now", "virtual_ids": [IDS.bird]})
    assert [e["virtual_id"] for e in (await resp.json())["virtuals"]] == [IDS.bird]


async def test_create_can_say_what_each_light_gets(v2_client: Client) -> None:
    entry = {"virtual_id": IDS.matrix, "action": "forceblack"}
    body = {"name": "Dark", "image": "moon.png", "tags": ["night"], "virtuals": [entry]}
    resp = await v2_client.post(S, json=body)
    created: SceneJson = await resp.json()
    assert created["virtuals"] == [entry]
    assert (created["image"], created["tags"]) == ("moon.png", ["night"])


async def test_create_takes_one_way_to_name_the_lights(v2_client: Client) -> None:
    body = {"name": "Two", "virtuals": NO_ENTRIES, "virtual_ids": [IDS.bird]}
    await expect_problem(await v2_client.post(S, json=body), 422, "validation")
    unknown = {"name": "Two", "virtual_ids": [IDS.bird, NO_VIRTUAL]}
    problem = await expect_problem(
        await v2_client.post(S, json=unknown), 404, "not-found"
    )
    assert problem["message"] == {
        "key": "light_not_found",
        "params": {"id": NO_VIRTUAL},
    }
    assert len(core_of(v2_client).config.scenes) == 2


async def test_a_snapshot_keeps_to_the_lights_of_the_scene(v2_client: Client) -> None:
    await _run_red_on_bird(v2_client)
    await v2_client.put(f"{V}/{IDS.matrix}/effect", json=RED)
    await _change(
        v2_client, PARTY, virtuals=[{"virtual_id": IDS.bird, "action": "stop"}]
    )

    resp = await v2_client.post(f"{S}/{PARTY}/snapshot", json={})

    scene: SceneJson = await resp.json()
    [entry] = scene["virtuals"]
    assert (entry["virtual_id"], entry["action"]) == (IDS.bird, "activate")
    assert scene["active"] is True


async def test_a_snapshot_can_name_the_lights(v2_client: Client) -> None:
    path = f"{S}/{PARTY}/snapshot"
    resp = await v2_client.post(path, json={"virtual_ids": [IDS.matrix]})
    assert [e["virtual_id"] for e in (await resp.json())["virtuals"]] == [IDS.matrix]
    unknown = await v2_client.post(path, json={"virtual_ids": [NO_VIRTUAL]})
    await expect_problem(unknown, 404, "not-found")


async def test_a_snapshot_can_rename_the_scene_in_the_same_step(
    v2_client: Client,
) -> None:
    await _run_red_on_bird(v2_client)
    core = core_of(v2_client)
    core.config_store.request_save.reset_mock()
    path = f"{S}/{PARTY}/snapshot"
    resp = await v2_client.post(
        path, json={"name": "After Party", "virtual_ids": [IDS.bird]}
    )
    assert resp.status == 200, await resp.text()
    scene: SceneJson = await resp.json()
    assert (scene["id"], scene["name"]) == (PARTY, "After Party")
    assert scene["virtuals"][0]["action"] == "activate"
    core.config_store.request_save.assert_called_once_with()

    before = _stored(v2_client, PARTY).model_dump()
    taken = await v2_client.post(path, json={"name": " every "})
    await expect_problem(taken, 409, "conflict")
    for name in ("", "  "):
        blank = await v2_client.post(path, json={"name": name})
        await expect_problem(blank, 422, "validation")
    assert _stored(v2_client, PARTY).model_dump() == before


async def test_a_snapshot_keeps_the_entries_it_does_not_set(
    v2_client: Client,
) -> None:
    """Of a missing light, and of one that the scene ignores. The others get
    what they run now, which is nothing."""
    expected = _stored_entries(v2_client, EVERY)
    for virtual_id in (IDS.bird, IDS.matrix, IDS.mirror):
        expected[virtual_id] = SceneVirtual(action="stop")
    await v2_client.post(f"{S}/{EVERY}/snapshot", json={})
    assert _stored_entries(v2_client, EVERY) == expected
    assert list(_stored(v2_client, EVERY).virtuals) == list(EVERY_ENTRY)


async def test_activate_says_which_lights_it_could_not_set(v2_client: Client) -> None:
    resp = await v2_client.post(f"{S}/{PARTY}/activate")
    assert resp.status == 200, await resp.text()
    assert await resp.json() == {"not_set": [], "switched_off": []}
    assert (await _get(v2_client, PARTY))["active"] is True

    resp = await v2_client.post(f"{S}/{EVERY}/activate")
    refusals = (await resp.json())["not_set"]
    not_set = {e["virtual_id"]: e["message"] for e in refusals}
    assert not_set.keys() == {IDS.mirror, LOST}
    assert not_set[IDS.mirror] == {
        "key": "effect_type_unknown",
        "params": {"type": "nosuchtype"},
    }
    assert not_set[LOST]["key"] == "light_gone"
    running = await (await v2_client.get(f"{BIRD}/effect")).json()
    assert running["config"]["speed"] == 0.5


async def test_activate_names_the_setting_that_an_effect_refuses(
    v2_client: Client,
) -> None:
    """For a person to read: which stored setting it is, and what is wrong."""
    stored = {"type": "rainbow", "config": {"speed": "fast", "blur": -1}}
    core_of(v2_client).config.scenes[PARTY] = Scene.model_validate(
        {"name": "Party", "virtuals": {IDS.bird: stored}}
    )

    resp = await v2_client.post(f"{S}/{PARTY}/activate")

    [refused] = (await resp.json())["not_set"]
    assert refused["virtual_id"] == IDS.bird
    # What is wrong is told by pydantic and Python.
    for part in (
        "blur",
        "greater than or equal to 0",
        "speed",
        "could not convert string to float: 'fast'",
    ):
        assert part in refused["reason"]


async def test_deactivate_clears_the_scenes_lights(v2_client: Client) -> None:
    await v2_client.post(f"{S}/{PARTY}/activate")
    resp = await v2_client.post(f"{S}/{PARTY}/deactivate")
    assert resp.status == 204
    assert await (await v2_client.get(f"{BIRD}/effect")).json() is None


async def test_delete_removes_the_scene(v2_client: Client) -> None:
    assert (await v2_client.delete(f"{S}/{PARTY}")).status == 204
    assert list(core_of(v2_client).config.scenes) == [EVERY]


async def test_a_scene_that_is_not_there_is_a_404(v2_client: Client) -> None:
    path = f"{S}/{NO_SCENE}"
    for resp in (
        await v2_client.patch(path, json={"name": "X"}),
        await v2_client.delete(path),
        await v2_client.post(f"{path}/activate"),
        await v2_client.post(f"{path}/deactivate"),
        await v2_client.post(f"{path}/snapshot", json={}),
    ):
        await expect_problem(resp, 404, "not-found")


async def test_safe_mode_refuses_every_change(v2_client: Client) -> None:
    enter_safe_mode(core_of(v2_client))
    path = f"{S}/{NO_SCENE}"
    for resp in (
        await v2_client.post(S, json={"name": "X", "virtual_ids": [NO_VIRTUAL]}),
        await v2_client.patch(path, json={"name": "X"}),
        await v2_client.delete(path),
        await v2_client.post(f"{path}/activate"),
        await v2_client.post(f"{path}/deactivate"),
        await v2_client.post(f"{path}/snapshot", json={}),
    ):
        await expect_problem(resp, 409, "safe-mode")
    assert (await v2_client.get(S)).status == 200
