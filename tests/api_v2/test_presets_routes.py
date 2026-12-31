"""/api/v2 presets over the real PresetManager and VirtualManager."""

from collections.abc import Iterator
from typing import TypedDict
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.models import Preset
from ledfx.ids import IdKind, is_id
from ledfx.utils import generate_default_config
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
from tests.test_utilities.virtuals_core import (
    add_virtual,
    enter_safe_mode,
    running_core,
)

P = "/api/v2/effects/rainbow/presets"
SLOW = "slow"
FAST = "fast"
NO_PRESET = "ghost"
DUSK = "linear-gradient(90deg, #0000ff 0%, #800080 100%)"
# A virtual whose effect's plugin is gone.
OLD = "vrt_g0ne000000"
STORED_SPEED_NOT_VALID = {
    "key": "stored_setting_not_valid",
    "params": {"setting": "config.speed"},
}


class PresetJson(TypedDict):
    id: str
    name: str
    builtin: bool
    effect: EffectJson


class VirtualPresetJson(PresetJson):
    active: bool


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in running_core(monkeypatch, IDS):
        core.config.user_presets = {
            "rainbow": {
                SLOW: Preset(name="Slow", config={"speed": 0.5}),
                FAST: Preset(name="Fast", config={"speed": 4.0}),
            }
        }
        add_virtual(
            core,
            OLD,
            "Old",
            [[IDS.strip, 10, 19, False]],
            effect={"type": "gone", "config": {"x": 1}},
        )
        yield core


async def _list(client: Client, path: str = P) -> list[PresetJson]:
    resp = await client.get(path)
    assert resp.status == 200, await resp.text()
    presets: list[PresetJson] = await resp.json()
    return presets


async def _of_virtual(client: Client) -> dict[str, VirtualPresetJson]:
    resp = await client.get(f"{BIRD}/presets")
    assert resp.status == 200, await resp.text()
    presets: list[VirtualPresetJson] = await resp.json()
    return {preset["id"]: preset for preset in presets}


async def _apply(client: Client, effect_type: str, preset_id: str) -> EffectJson:
    resp = await client.post(
        f"{BIRD}/apply-preset", json={"type": effect_type, "preset_id": preset_id}
    )
    assert resp.status == 200, await resp.text()
    effect: EffectJson = (await resp.json())["effect"]
    return effect


def _stored(client: Client) -> dict[str, Preset]:
    presets: dict[str, Preset] = core_of(client).config.user_presets["rainbow"]
    return presets


async def test_the_built_in_presets_come_first_then_the_users(
    v2_client: Client,
) -> None:
    presets = await _list(v2_client)

    assert presets[0]["id"] == "reset"
    assert [p["id"] for p in presets if not p["builtin"]] == [SLOW, FAST]
    assert [p["builtin"] for p in presets] == sorted(
        (p["builtin"] for p in presets), reverse=True
    )


async def test_a_preset_shows_the_effect_it_starts(v2_client: Client) -> None:
    """With every setting: those it does not store have their defaults."""
    defaults = generate_default_config(core_of(v2_client).effects, "rainbow")

    slow = next(p for p in await _list(v2_client) if p["id"] == SLOW)

    assert (slow["name"], slow["builtin"]) == ("Slow", False)
    assert slow["effect"]["config"].items() >= {**defaults, "speed": 0.5}.items()
    assert slow["effect"] == await _apply(v2_client, "rainbow", SLOW)


async def test_an_unknown_effect_type_has_no_presets(v2_client: Client) -> None:
    path = "/api/v2/effects/nosuchtype/presets"
    await expect_problem(await v2_client.get(path), 404, "not-found")
    resp = await v2_client.post(path, json={"name": "Mine", "config": {}})
    await expect_problem(resp, 404, "not-found")


async def test_a_preset_of_a_gone_effect_type_can_only_be_deleted(
    v2_client: Client,
) -> None:
    presets = core_of(v2_client).config.user_presets
    presets["gone"] = {SLOW: Preset(name="Slow", config={"x": 1})}
    path = f"/api/v2/effects/gone/presets/{SLOW}"

    await expect_problem(await v2_client.get(path), 404, "not-found")
    assert (await v2_client.delete(path)).status == 204
    assert presets["gone"] == {}


@pytest.mark.parametrize("preset_id", ["reset", NO_PRESET])
async def test_an_unknown_effect_type_has_nothing_to_change(
    v2_client: Client, preset_id: str
) -> None:
    path = f"/api/v2/effects/nosuchtype/presets/{preset_id}"
    renamed = await v2_client.patch(path, json={"name": "Mine"})
    await expect_problem(renamed, 404, "not-found")
    await expect_problem(await v2_client.delete(path), 404, "not-found")


async def test_one_preset_can_be_read(v2_client: Client) -> None:
    resp = await v2_client.get(f"{P}/{SLOW}")
    assert resp.status == 200
    assert await resp.json() in await _list(v2_client)
    missing = await v2_client.get(f"{P}/{NO_PRESET}")
    await expect_problem(missing, 404, "not-found")


async def test_create_stores_a_preset(
    v2_client: Client,
) -> None:
    resp = await v2_client.post(P, json={"name": "Quick", "config": {"speed": 5.0}})

    assert resp.status == 201, await resp.text()
    created: PresetJson = await resp.json()
    assert (created["name"], created["builtin"]) == ("Quick", False)
    assert created["effect"]["config"]["speed"] == 5.0
    assert _stored(v2_client)[created["id"]] == Preset(
        name="Quick", config={"speed": 5.0}
    )
    assert resp.headers["Location"] == f"{P}/{created['id']}"
    assert await (await v2_client.get(resp.headers["Location"])).json() == created


async def test_create_never_replaces_a_preset(v2_client: Client) -> None:
    resp = await v2_client.post(P, json={"name": " slow", "config": {"speed": 5.0}})

    await expect_problem(resp, 409, "conflict")
    assert list(_stored(v2_client)) == [SLOW, FAST]
    assert _stored(v2_client)[SLOW].config == {"speed": 0.5}


@pytest.mark.parametrize(
    ("config", "setting"),
    [({"speed": "fast"}, "speed"), ({"not_a_setting": 1}, "not_a_setting")],
)
async def test_create_checks_the_settings(
    v2_client: Client, config: dict[str, object], setting: str
) -> None:
    resp = await v2_client.post(P, json={"name": "Quick", "config": config})

    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "config", setting]
    assert list(_stored(v2_client)) == [SLOW, FAST]


async def test_rename_keeps_the_id_and_the_settings(v2_client: Client) -> None:
    resp = await v2_client.patch(f"{P}/{SLOW}", json={"name": "Calm"})

    assert resp.status == 200, await resp.text()
    renamed: PresetJson = await resp.json()
    assert (renamed["id"], renamed["name"]) == (SLOW, "Calm")
    assert _stored(v2_client)[SLOW] == Preset(name="Calm", config={"speed": 0.5})


async def test_rename_refuses_the_name_of_another(v2_client: Client) -> None:
    resp = await v2_client.patch(f"{P}/{SLOW}", json={"name": "FAST"})
    await expect_problem(resp, 409, "conflict")
    assert _stored(v2_client)[SLOW].name == "Slow"


async def test_patch_changes_the_settings_sent(v2_client: Client) -> None:
    """The id and the name stay, and so do the settings that are not sent."""
    resp = await v2_client.patch(f"{P}/{SLOW}", json={"config": {"brightness": 0.5}})

    assert resp.status == 200, await resp.text()
    changed: PresetJson = await resp.json()
    assert (changed["id"], changed["name"]) == (SLOW, "Slow")
    config = changed["effect"]["config"]
    assert (config["speed"], config["brightness"]) == (0.5, 0.5)
    assert _stored(v2_client)[SLOW] == Preset(
        name="Slow", config={"speed": 0.5, "brightness": 0.5}
    )


async def test_a_stored_setting_of_the_wrong_type_has_to_be_replaced(
    v2_client: Client,
) -> None:
    """LedFx does not check the settings of the presets in config.json. A change
    of another setting would leave a preset that no virtual can start."""
    broken = Preset(name="Slow", config={"speed": "quick"})
    _stored(v2_client)[SLOW] = broken

    resp = await v2_client.patch(f"{P}/{SLOW}", json={"config": {"brightness": 0.5}})
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["message"] == STORED_SPEED_NOT_VALID
    assert _stored(v2_client)[SLOW] == broken

    await _apply(v2_client, "rainbow", FAST)
    every_setting = (await (await v2_client.get(f"{BIRD}/effect")).json())["config"]
    resp = await v2_client.patch(f"{P}/{SLOW}", json={"config": every_setting})
    assert resp.status == 200, await resp.text()
    applied = await _apply(v2_client, "rainbow", SLOW)
    assert applied["config"] == every_setting


async def test_the_settings_change_beside_a_name_too_long_for_v2(
    v2_client: Client,
) -> None:
    """v1 takes a longer name than v2 does. It counts only when it is sent."""
    long_name = "a" * 200
    core_of(v2_client).presets.update("rainbow", SLOW, name=long_name)

    resp = await v2_client.patch(f"{P}/{SLOW}", json={"config": {"speed": 2.0}})
    assert resp.status == 200, await resp.text()
    assert _stored(v2_client)[SLOW] == Preset(name=long_name, config={"speed": 2.0})

    resp = await v2_client.patch(f"{P}/{SLOW}", json={"name": long_name})
    await expect_problem(resp, 422, "validation")


async def test_a_renamed_preset_takes_what_a_virtual_runs(v2_client: Client) -> None:
    """The settings go to the preset by its id, whatever its name is."""
    await v2_client.patch(f"{P}/{SLOW}", json={"name": "Calm"})
    await _apply(v2_client, "rainbow", FAST)
    running = (await (await v2_client.get(f"{BIRD}/effect")).json())["config"]

    resp = await v2_client.patch(f"{P}/{SLOW}", json={"config": running})

    assert resp.status == 200, await resp.text()
    changed: PresetJson = await resp.json()
    assert (changed["name"], changed["effect"]["config"]) == ("Calm", running)
    assert (await _of_virtual(v2_client))[SLOW]["active"] is True


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"name": "Fast", "config": {"speed": 2.0}}, 409),
        ({"name": "Calm", "config": {"speed": "fast"}}, 422),
        ({"name": "Calm", "config": {"not_a_setting": 1}}, 422),
    ],
)
async def test_a_refused_patch_changes_nothing(
    v2_client: Client, body: dict[str, object], status: int
) -> None:
    core = core_of(v2_client)
    core.events.fire_event.reset_mock()

    resp = await v2_client.patch(f"{P}/{SLOW}", json=body)

    await expect_problem(resp, status, "conflict" if status == 409 else "validation")
    assert _stored(v2_client)[SLOW] == Preset(name="Slow", config={"speed": 0.5})
    core.events.fire_event.assert_not_called()


async def test_delete_removes_the_preset(v2_client: Client) -> None:
    resp = await v2_client.delete(f"{P}/{SLOW}")
    assert resp.status == 204
    assert list(_stored(v2_client)) == [FAST]
    again = await v2_client.delete(f"{P}/{SLOW}")
    await expect_problem(again, 404, "not-found")


@pytest.mark.parametrize("preset_id", ["reset", "cascade"])
async def test_a_built_in_preset_cannot_change(
    v2_client: Client, preset_id: str
) -> None:
    renamed = await v2_client.patch(f"{P}/{preset_id}", json={"name": "Mine"})
    changed = await v2_client.patch(f"{P}/{preset_id}", json={"config": {"speed": 2.0}})
    deleted = await v2_client.delete(f"{P}/{preset_id}")

    for resp in (renamed, changed, deleted):
        problem = await expect_problem(resp, 409, "conflict")
        assert problem["message"]["key"] == "builtin_preset_not_changeable"
    assert preset_id in {p["id"] for p in await _list(v2_client)}


async def test_apply_starts_the_presets_effect(v2_client: Client) -> None:
    effect = await _apply(v2_client, "rainbow", SLOW)

    assert effect["type"] == "rainbow"
    assert effect["config"]["speed"] == 0.5
    assert await (await v2_client.get(f"{BIRD}/effect")).json() == effect


async def test_apply_takes_reset_of_the_type_asked_for(v2_client: Client) -> None:
    """Every effect type has a preset called reset."""
    await _apply(v2_client, "rainbow", SLOW)
    assert (await _apply(v2_client, "single_color", "reset"))["type"] == "single_color"


async def test_the_active_preset_is_marked(v2_client: Client) -> None:
    await _apply(v2_client, "rainbow", SLOW)
    presets = await _of_virtual(v2_client)
    assert [id for id, preset in presets.items() if preset["active"]] == [SLOW]
    assert presets.keys() == {p["id"] for p in await _list(v2_client)}

    await v2_client.patch(f"{BIRD}/effect", json={"config": {"speed": 0.75}})
    presets = await _of_virtual(v2_client)
    assert not any(preset["active"] for preset in presets.values())


async def _matching(client: Client) -> object:
    """matching_preset_id of the virtual, the same in the list of virtuals."""
    shown = (await (await client.get(BIRD)).json())["matching_preset_id"]
    listed = await (await client.get("/api/v2/virtuals")).json()
    assert {v["id"]: v["matching_preset_id"] for v in listed}[IDS.bird] == shown
    return shown


async def test_a_virtual_names_the_preset_its_effect_matches(
    v2_client: Client,
) -> None:
    assert await _matching(v2_client) is None  # it runs nothing
    await _apply(v2_client, "rainbow", SLOW)
    assert await _matching(v2_client) == SLOW

    await v2_client.patch(f"{BIRD}/effect", json={"config": {"speed": 0.7}})
    assert await _matching(v2_client) is None
    await v2_client.patch(f"{BIRD}/effect", json={"config": {"speed": 0.5}})
    assert await _matching(v2_client) == SLOW

    # It follows the presets too.
    assert (await v2_client.delete(f"{P}/{SLOW}")).status == 204
    assert await _matching(v2_client) is None


async def test_a_virtual_names_the_first_of_the_presets_that_are_active(
    v2_client: Client,
) -> None:
    await _apply(v2_client, "rainbow", "reset")
    saved = await v2_client.post(f"{BIRD}/save-preset", json={"name": "Mine"})
    mine = (await saved.json())["id"]
    active = [p["id"] for p in (await _of_virtual(v2_client)).values() if p["active"]]
    assert active == ["reset", mine]
    assert await _matching(v2_client) == "reset"


async def test_a_preset_with_a_saved_gradient_is_active_while_its_value_shows(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    core.config.user_gradients = saved_gradients({"Dusk": DUSK})
    linked = {"gradient": gradient_id(0)}
    core.config.user_presets["gradient"] = {SLOW: Preset(name="Slow", config=linked)}

    applied = await _apply(v2_client, "gradient", SLOW)

    preset = (await _of_virtual(v2_client))[SLOW]
    assert preset["active"]
    assert preset["effect"] == applied
    assert applied["config"]["gradient"] == gradient_id(0)


async def test_every_built_in_preset_shows_the_effect_it_starts(
    v2_client: Client,
) -> None:
    for effect_type in ("gradient", "energy", "real_strobe"):
        for preset in await _list(v2_client, f"/api/v2/effects/{effect_type}/presets"):
            applied = await _apply(v2_client, effect_type, preset["id"])
            assert preset["effect"] == applied, (effect_type, preset["id"])


async def test_a_virtual_that_runs_nothing_has_no_presets(v2_client: Client) -> None:
    assert await _of_virtual(v2_client) == {}

    await _apply(v2_client, "rainbow", SLOW)
    await v2_client.delete(f"{BIRD}/effect")  # it fades out
    assert await _of_virtual(v2_client) == {}

    assert await _list(v2_client, f"{V}/{OLD}/presets") == []


async def test_save_stores_the_running_settings(v2_client: Client) -> None:
    await _apply(v2_client, "rainbow", SLOW)
    await v2_client.patch(f"{BIRD}/effect", json={"config": {"speed": 0.75}})

    resp = await v2_client.post(f"{BIRD}/save-preset", json={"name": "Mine"})

    assert resp.status == 200, await resp.text()
    saved: PresetJson = await resp.json()
    assert saved["effect"]["config"]["speed"] == 0.75
    assert _stored(v2_client)[saved["id"]].name == "Mine"
    assert (await _of_virtual(v2_client))[saved["id"]]["active"]


async def test_save_under_the_name_of_a_preset_updates_it(v2_client: Client) -> None:
    await _apply(v2_client, "rainbow", SLOW)
    await v2_client.patch(f"{BIRD}/effect", json={"config": {"speed": 0.75}})

    resp = await v2_client.post(f"{BIRD}/save-preset", json={"name": "Slow"})

    assert (await resp.json())["id"] == SLOW
    assert list(_stored(v2_client)) == [SLOW, FAST]
    assert _stored(v2_client)[SLOW].config["speed"] == 0.75


@pytest.mark.parametrize("name", ["Cascade", "reset"])
async def test_a_preset_may_be_called_as_a_builtin_one(
    v2_client: Client, name: str
) -> None:
    """Its id is another, so both can be found."""
    created = await v2_client.post(P, json={"name": name, "config": {"speed": 5.0}})
    assert created.status == 201, await created.text()
    preset: PresetJson = await created.json()
    assert is_id(IdKind.USER_PRESET, preset["id"])
    assert preset["effect"]["config"]["speed"] == 5.0
    [builtin] = [p for p in await _list(v2_client) if p["id"] == name.lower()]
    assert builtin["builtin"] is True


async def test_save_only_the_type_that_is_asked_for(v2_client: Client) -> None:
    """Another effect can start between the choice and the request."""
    await _apply(v2_client, "rainbow", SLOW)
    await v2_client.patch(f"{BIRD}/effect", json={"config": {"speed": 0.75}})
    body = {"name": "Slow", "type": "rainbow"}
    resp = await v2_client.post(f"{BIRD}/save-preset", json=body)
    assert (await resp.json())["id"] == SLOW
    assert _stored(v2_client)[SLOW].config["speed"] == 0.75

    await _apply(v2_client, "gradient", "reset")
    before = core_of(v2_client).config.model_dump()["user_presets"]
    resp = await v2_client.post(f"{BIRD}/save-preset", json=body)
    await expect_problem(resp, 409, "conflict")
    assert core_of(v2_client).config.model_dump()["user_presets"] == before


async def test_save_needs_a_running_effect(v2_client: Client) -> None:
    resp = await v2_client.post(f"{BIRD}/save-preset", json={"name": "Mine"})
    await expect_problem(resp, 409, "conflict")


async def test_apply_refuses_what_is_not_there(v2_client: Client) -> None:
    ghost = await v2_client.post(
        f"{V}/{NO_VIRTUAL}/apply-preset", json={"type": "rainbow", "preset_id": SLOW}
    )
    await expect_problem(ghost, 404, "not-found")
    no_preset = await v2_client.post(
        f"{BIRD}/apply-preset", json={"type": "rainbow", "preset_id": NO_PRESET}
    )
    await expect_problem(no_preset, 404, "not-found")
    no_type = await v2_client.post(
        f"{BIRD}/apply-preset", json={"type": "nosuchtype", "preset_id": "reset"}
    )
    problem = await expect_problem(no_type, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "type"]
    assert await (await v2_client.get(f"{BIRD}/effect")).json() is None


async def test_a_preset_the_effect_no_longer_takes_is_a_conflict(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stored preset is the problem, not the request."""
    # Shown as stored, which the check of every answer in tests would refuse.
    monkeypatch.setenv("LEDFX_API_VALIDATE_RESPONSES", "0")
    _stored(v2_client)[FAST].config["speed"] = 1000.0

    resp = await v2_client.post(
        f"{BIRD}/apply-preset", json={"type": "rainbow", "preset_id": FAST}
    )

    problem = await expect_problem(resp, 409, "conflict")
    assert problem["message"] == STORED_SPEED_NOT_VALID
    assert await (await v2_client.get(f"{BIRD}/effect")).json() is None
    shown = {p["id"]: p["effect"]["config"] for p in await _list(v2_client)}
    assert (shown[FAST]["speed"], shown[SLOW]["speed"]) == (1000.0, 0.5)


async def test_safe_mode_refuses_every_change(v2_client: Client) -> None:
    enter_safe_mode(core_of(v2_client))
    before = {key: preset.model_copy() for key, preset in _stored(v2_client).items()}

    for resp in (
        await v2_client.post(
            P.replace("rainbow", "nosuchtype"), json={"name": "Quick", "config": {}}
        ),
        await v2_client.patch(f"{P}/{NO_PRESET}", json={"name": "Calm"}),
        await v2_client.patch(f"{P}/{SLOW}", json={"config": {"speed": 2.0}}),
        await v2_client.delete(f"{P}/{NO_PRESET}"),
        await v2_client.post(
            f"{BIRD}/apply-preset", json={"type": "nosuchtype", "preset_id": "x"}
        ),
        await v2_client.post(f"{BIRD}/save-preset", json={"name": "Mine"}),
    ):
        await expect_problem(resp, 409, "safe-mode")
    assert _stored(v2_client) == before
    assert await _list(v2_client)
