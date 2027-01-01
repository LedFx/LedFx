"""/api/v2/virtuals/{virtual_id}/effect(s) over a real VirtualManager,
including stored effects whose type is no longer registered."""

from collections.abc import Iterator, Mapping
from unittest.mock import MagicMock

import pytest
from pydantic import BaseModel

from ledfx.api.v2.core.partial import PatchValidationError
from ledfx.api.v2.models.plugins import checked_config, registered_variant
from ledfx.api.v2.routes import virtual_effect
from ledfx.color import LEDFX_COLOR_IDS, LEDFX_GRADIENT_IDS
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import EffectEntry, Segment
from ledfx.configuration.plugin import PluginConfig
from ledfx.venues import VenueManager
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
from tests.test_utilities.virtuals_core import (
    add_venue,
    add_virtual,
    enter_safe_mode,
    running_core,
)

EFFECT = f"{BIRD}/effect"
DAWN = "linear-gradient(90deg, #ff0000 0%, #ffff00 100%)"


# A virtual whose effect's plugin is gone.
OLD = "vrt_01d0000000"


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in running_core(monkeypatch, IDS):
        # A stored effect whose plugin is gone.
        add_virtual(
            core,
            OLD,
            "Old",
            [[IDS.strip, 10, 19, False]],
            effect={"type": "gone", "config": {"x": 1}},
            effects={"gone": {"type": "gone", "config": {"x": 1}}},
        )
        yield core


async def _put(client: Client, body: dict[str, object]) -> EffectJson:
    resp = await client.put(EFFECT, json=body)
    assert resp.status == 200, await resp.text()
    effect: EffectJson = (await resp.json())["effect"]
    return effect


async def test_no_effect_is_null(v2_client: Client) -> None:
    resp = await v2_client.get(EFFECT)
    assert resp.status == 200
    assert await resp.json() is None


async def test_put_starts_an_effect(v2_client: Client) -> None:
    body = await _put(v2_client, {"type": "rainbow", "config": {"speed": 2.0}})
    assert body["type"] == "rainbow"
    assert body["config"]["speed"] == 2.0
    assert await (await v2_client.get(EFFECT)).json() == body
    entry = core_of(v2_client).virtuals.get_or_raise(VirtualId(IDS.bird)).entry
    assert entry.effect.type == "rainbow"


async def test_put_without_config_restores_the_stored_one(v2_client: Client) -> None:
    await _put(v2_client, {"type": "rainbow", "config": {"speed": 2.0}})
    await _put(v2_client, {"type": "single_color"})
    body = await _put(v2_client, {"type": "rainbow"})
    assert body["config"]["speed"] == 2.0


@pytest.mark.parametrize(
    ("config", "field"),
    [({"speed": "fast"}, "speed"), ({"not_a_setting": 1}, "not_a_setting")],
)
async def test_put_checks_the_config_against_the_type(
    v2_client: Client, config: dict[str, object], field: str
) -> None:
    resp = await v2_client.put(EFFECT, json={"type": "rainbow", "config": config})
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "config", field]


async def test_put_refusals_are_conflicts(v2_client: Client) -> None:
    resp = await v2_client.put(f"{V}/{IDS.empty}/effect", json={"type": "rainbow"})
    body = await expect_problem(resp, 409, "conflict")
    assert body["message"]["key"] == "light_without_segments"
    core = core_of(v2_client)
    core.virtuals.set_segments(
        VirtualId(IDS.bird),
        [Segment(IDS.strip, 0, 49, False), Segment(IDS.matrix_device, 0, 63, False)],
    )
    await _put(v2_client, {"type": "rainbow"})
    resp = await v2_client.put(
        f"{V}/{IDS.matrix}/effect", json={"type": "single_color", "restore_after_s": 5}
    )
    body = await expect_problem(resp, 409, "conflict")
    assert body["message"] == {
        "key": "light_streamed_to",
        "params": {"light": "matrix"},
    }


async def test_put_can_show_the_transition_of_a_temporary_effect(
    v2_client: Client,
) -> None:
    bird = core_of(v2_client).virtuals.get_or_raise(VirtualId(IDS.bird))
    await _put(v2_client, {"type": "rainbow"})
    signal: dict[str, object] = {"type": "single_color", "restore_after_s": 60}
    await _put(v2_client, {**signal, "transition": True})
    assert bird.leaving_effect is not None
    await _put(v2_client, {"type": "rainbow"})
    await _put(v2_client, signal)
    assert bird.leaving_effect is None


async def test_put_with_a_stale_stored_config_is_a_409(v2_client: Client) -> None:
    core = core_of(v2_client)
    entry = core.virtuals.get_or_raise(VirtualId(IDS.bird)).entry
    assert entry is not None
    entry.effects["rainbow"] = EffectEntry(type="rainbow", config={"speed": "x"})
    known = len(list(core.effects))
    resp = await v2_client.put(EFFECT, json={"type": "rainbow"})
    body = await expect_problem(resp, 409, "conflict")
    assert body["message"] == {
        "key": "stored_setting_not_valid",
        "params": {"setting": "config.speed"},
    }
    assert len(list(core.effects)) == known
    # Sending the setting replaces the stale one.
    await _put(v2_client, {"type": "rainbow", "config": {"speed": 2.0}})


async def test_a_streamed_to_refusal_creates_no_effect(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = core_of(v2_client)
    core.virtuals.set_segments(
        VirtualId(IDS.bird),
        [Segment(IDS.strip, 0, 49, False), Segment(IDS.matrix_device, 0, 63, False)],
    )
    await _put(v2_client, {"type": "rainbow"})
    known = len(list(core.effects))
    create = MagicMock(wraps=core.effects.create)
    monkeypatch.setattr(core.effects, "create", create)
    resp = await v2_client.put(
        f"{V}/{IDS.matrix}/effect", json={"type": "single_color", "restore_after_s": 5}
    )
    await expect_problem(resp, 409, "conflict")
    create.assert_not_called()
    assert len(list(core.effects)) == known


async def test_patch_changes_the_running_effect(v2_client: Client) -> None:
    started = await _put(v2_client, {"type": "rainbow"})
    resp = await v2_client.patch(EFFECT, json={"config": {"speed": 3.0}})
    assert resp.status == 200
    body = await resp.json()
    assert body["config"] == {**started["config"], "speed": 3.0}


@pytest.mark.parametrize(
    ("config", "field"),
    [
        ({"speed": None}, "speed"),
        ({"color": "#ff0000"}, "color"),  # a single_color setting, not rainbow's
    ],
)
async def test_patch_checks_against_the_running_type(
    v2_client: Client, config: dict[str, object], field: str
) -> None:
    """PATCH applies to the current type."""
    await _put(v2_client, {"type": "rainbow"})
    core = core_of(v2_client)
    effect = core.virtuals.get_or_raise(VirtualId(IDS.bird)).active_effect
    assert effect is not None
    stored, saved = effect.config, core.config.model_dump()
    core.config_store.request_save.reset_mock()
    resp = await v2_client.patch(EFFECT, json={"config": config})
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "config", field]
    assert effect.config == stored
    assert core.config.model_dump() == saved
    core.config_store.request_save.assert_not_called()


async def test_a_stored_text_with_half_an_emoji_does_not_block_a_patch(
    v2_client: Client,
) -> None:
    text = "Party \ud83d"
    core_of(v2_client).virtuals.set_effect(
        VirtualId(IDS.bird),
        "texter2d",
        PluginConfig.model_validate({"text": text}),
    )
    resp = await v2_client.patch(EFFECT, json={"config": {"brightness": 0.5}})
    assert resp.status == 200, await resp.text()
    config = (await resp.json())["config"]
    assert (config["brightness"], config["text"]) == (0.5, text)


async def test_a_stored_setting_beyond_the_bounds_does_not_block_a_patch(
    v2_client: Client,
) -> None:
    """v1 accepts text of any length; v2 caps what a request sends."""
    core = core_of(v2_client)
    long_text = "x" * 9000
    core.virtuals.set_effect(
        VirtualId(IDS.bird),
        "texter2d",
        PluginConfig.model_validate({"text": long_text}),
    )
    resp = await v2_client.patch(EFFECT, json={"config": {"brightness": 0.5}})
    assert resp.status == 200, await resp.text()
    body = await resp.json()
    assert (body["config"]["brightness"], body["config"]["text"]) == (0.5, long_text)
    # A setting the PATCH sets is held to the bounds.
    saved = core.config.model_dump()
    resp = await v2_client.patch(EFFECT, json={"config": {"text": "y" * 9000}})
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "config", "text"]
    assert core.config.model_dump() == saved
    resp = await v2_client.patch(EFFECT, json={"config": {"text": "short"}})
    assert resp.status == 200


async def test_patch_on_an_effect_swapped_after_the_check_is_a_conflict(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fallback timer can swap the effect between the check and the change:
    the patch, checked against rainbow, must not reach single_color."""
    await _put(v2_client, {"type": "rainbow"})
    core = core_of(v2_client)
    check = virtual_effect.checked_change

    def swap_then_check(
        variant: type[BaseModel],
        stored: PluginConfig,
        sent: Mapping[str, object],
    ) -> dict[str, object]:
        core.virtuals.set_effect(VirtualId(IDS.bird), "single_color", None)
        return check(variant, stored, sent)

    monkeypatch.setattr(virtual_effect, "checked_change", swap_then_check)
    resp = await v2_client.patch(EFFECT, json={"config": {"speed": 3.0}})
    body = await expect_problem(resp, 409, "conflict")
    assert body["message"] == {
        "key": "light_runs_other_effect",
        "params": {"light": "dj bird", "running": "single_color", "sent": "rainbow"},
    }


def test_a_stored_setting_of_the_wrong_type_is_a_409() -> None:
    variant = registered_variant("effect", "rainbow")
    with pytest.raises(PatchValidationError) as info:
        checked_config(variant, {"speed": "x", "brightness": 0.5}, {"brightness": 0.5})
    assert (info.value.status, info.value.stored_field) == (409, "config.speed")


async def test_patch_for_the_running_type_changes_it(v2_client: Client) -> None:
    await _put(v2_client, {"type": "rainbow"})
    resp = await v2_client.patch(
        EFFECT, json={"type": "rainbow", "config": {"speed": 3.0}}
    )
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["config"]["speed"] == 3.0


async def test_patch_for_another_type_changes_nothing(v2_client: Client) -> None:
    """A client that edits the effect it last read learns that another one runs
    now, also when its settings would not fit that one."""
    await _put(v2_client, {"type": "rainbow"})
    core = core_of(v2_client)
    saved = core.config.model_dump()
    core.config_store.request_save.reset_mock()
    resp = await v2_client.patch(
        EFFECT, json={"type": "single_color", "config": {"color": "#ff0000"}}
    )
    body = await expect_problem(resp, 409, "conflict")
    assert body["message"] == {
        "key": "light_runs_other_effect",
        "params": {"light": "dj bird", "running": "rainbow", "sent": "single_color"},
    }
    assert core.config.model_dump() == saved
    core.config_store.request_save.assert_not_called()


async def test_patch_for_a_type_while_none_runs_is_a_conflict(
    v2_client: Client,
) -> None:
    resp = await v2_client.patch(
        EFFECT, json={"type": "rainbow", "config": {"speed": 3.0}}
    )
    body = await expect_problem(resp, 409, "conflict")
    assert body["message"] == {
        "key": "light_without_effect",
        "params": {"light": "dj bird"},
    }


async def test_patch_for_a_type_means_the_temporary_effect_while_it_runs(
    v2_client: Client,
) -> None:
    """The temporary effect is the one a PATCH changes, not the one its end
    brings back."""
    await _put(v2_client, {"type": "rainbow"})
    await _put(v2_client, {"type": "single_color", "restore_after_s": 60})
    lasting = await v2_client.patch(
        EFFECT, json={"type": "rainbow", "config": {"speed": 3.0}}
    )
    await expect_problem(lasting, 409, "conflict")
    temporary = await v2_client.patch(
        EFFECT, json={"type": "single_color", "config": {"color": "blue"}}
    )
    assert temporary.status == 200, await temporary.text()
    assert (await temporary.json())["config"]["color"] == "#0000ff"


async def test_patch_for_a_type_means_the_effect_under_a_pad(
    v2_client: Client,
) -> None:
    """A pad gives the effect its color; the effect runs on."""
    await _put(v2_client, {"type": "rainbow"})
    core = core_of(v2_client)
    core.venues = VenueManager(core)
    add_venue(core, "ven_stage00000", "Stage", 1, 1)
    core.venues.add_virtual("ven_stage00000", VirtualId(IDS.bird))
    core.venues.activate_override("ven_stage00000", 0)
    resp = await v2_client.patch(
        EFFECT, json={"type": "rainbow", "config": {"speed": 3.0}}
    )
    assert resp.status == 200, await resp.text()
    other = await v2_client.patch(
        EFFECT, json={"type": "single_color", "config": {"color": "blue"}}
    )
    await expect_problem(other, 409, "conflict")


async def test_a_refusal_has_the_name_of_the_virtual_and_not_its_id(
    v2_client: Client,
) -> None:
    async def refusal(method: str, path: str, body: object) -> object:
        resp = await v2_client.request(method, f"{BIRD}{path}", json=body)
        return (await expect_problem(resp, 409, "conflict"))["message"]

    await v2_client.patch(BIRD, json={"config": {"name": "Shelf"}})
    copy = {"virtual_ids": [IDS.mirror]}
    none = {"key": "light_without_effect", "params": {"light": "Shelf"}}
    assert await refusal("POST", "/copy-effect", copy) == none
    assert await refusal("PATCH", "/effect", {"config": {"blur": 1}}) == none
    assert await refusal("PATCH", "", {"active": True}) == {
        "key": "light_without_stored_effect",
        "params": {},
    }
    await _put(v2_client, {"type": "rainbow"})
    energy = {"type": "energy", "config": {"blur": 1}}
    assert await refusal("PATCH", "/effect", energy) == {
        "key": "light_runs_other_effect",
        "params": {"light": "Shelf", "running": "rainbow", "sent": "energy"},
    }


async def test_patch_without_an_effect_is_a_conflict(v2_client: Client) -> None:
    resp = await v2_client.patch(EFFECT, json={"config": {"speed": 3.0}})
    body = await expect_problem(resp, 409, "conflict")
    assert body["message"] == {
        "key": "light_without_effect",
        "params": {"light": "dj bird"},
    }


async def test_put_changes_the_type(v2_client: Client) -> None:
    await _put(v2_client, {"type": "rainbow"})
    body = await _put(v2_client, {"type": "single_color", "config": {"color": "blue"}})
    assert body["type"] == "single_color"
    assert body["config"]["color"] == "#0000ff"


async def test_an_unregistered_stored_effect_is_an_unknown_plugin(
    v2_client: Client,
) -> None:
    unknown = {"type": "gone", "config": {"x": 1}, "available": False}
    listed = await (await v2_client.get(V)).json()
    assert [v["effect"] for v in listed if v["id"] == OLD] == [unknown]
    assert await (await v2_client.get(f"{V}/{OLD}/effect")).json() == unknown
    history = await (await v2_client.get(f"{V}/{OLD}/effect-history")).json()
    assert history == [unknown]
    resp = await v2_client.put(f"{V}/{OLD}/effect", json={"type": "gone"})
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["type"] == "effect_type_unknown"
    assert body["errors"][0]["loc"] == ["body", "type"]


async def test_randomize_and_reset(v2_client: Client) -> None:
    await _put(
        v2_client, {"type": "rainbow", "config": {"brightness": 0.3, "speed": 3.0}}
    )
    resp = await v2_client.post(f"{EFFECT}/randomize")
    assert resp.status == 200
    assert (await resp.json())["config"]["brightness"] == 0.3
    resp = await v2_client.post(f"{EFFECT}/reset")
    assert resp.status == 200
    assert (await resp.json())["config"]["brightness"] == 1.0


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("PATCH", EFFECT, {"config": {"color": "#00ff00"}}),
        ("POST", f"{EFFECT}/randomize", None),
        ("POST", f"{EFFECT}/reset", None),
    ],
)
async def test_a_restart_keeps_a_paused_virtual_paused(
    v2_client: Client, method: str, path: str, body: dict[str, object] | None
) -> None:
    await _put(v2_client, {"type": "single_color"})
    assert (await v2_client.patch(BIRD, json={"active": False})).status == 200
    resp = await v2_client.request(method, path, json=body)
    assert resp.status == 200, await resp.text()
    assert (await (await v2_client.get(BIRD)).json())["active"] is False
    entry = core_of(v2_client).virtuals.get_or_raise(VirtualId(IDS.bird)).entry
    assert entry is not None and entry.active is False


async def test_clear_keeps_the_history(v2_client: Client) -> None:
    await _put(v2_client, {"type": "rainbow"})
    assert (await v2_client.delete(EFFECT)).status == 204
    assert await (await v2_client.get(EFFECT)).json() is None
    history = await (await v2_client.get(f"{BIRD}/effect-history")).json()
    assert [h["type"] for h in history] == ["rainbow"]


async def test_delete_from_the_history(v2_client: Client) -> None:
    await _put(v2_client, {"type": "single_color"})
    await _put(v2_client, {"type": "rainbow"})
    assert (await v2_client.delete(f"{BIRD}/effect-history/rainbow")).status == 204
    assert await (await v2_client.get(EFFECT)).json() is None
    history = await (await v2_client.get(f"{BIRD}/effect-history")).json()
    assert [h["type"] for h in history] == ["single_color"]
    resp = await v2_client.delete(f"{BIRD}/effect-history/rainbow")
    body = await expect_problem(resp, 404, "not-found")
    assert body["message"] == {
        "key": "effect_not_found",
        "params": {"id": "rainbow"},
    }


async def test_fallback(v2_client: Client) -> None:
    assert (await v2_client.post(f"{BIRD}/restore-effect")).status == 204
    await expect_problem(
        await v2_client.post(f"{V}/{NO_VIRTUAL}/restore-effect"), 404, "not-found"
    )


async def test_fallback_runs_the_virtual_again_that_the_effect_paused(
    v2_client: Client,
) -> None:
    await _put(v2_client, {"type": "rainbow"})
    resp = await v2_client.put(
        f"{V}/{IDS.mirror}/effect", json={"type": "single_color", "restore_after_s": 60}
    )
    assert resp.status == 200, await resp.text()
    assert (await (await v2_client.get(BIRD)).json())["active"] is False

    assert (await v2_client.post(f"{V}/{IDS.mirror}/restore-effect")).status == 204

    assert (await (await v2_client.get(BIRD)).json())["active"] is True
    assert (await (await v2_client.get(f"{V}/{IDS.mirror}")).json())["active"] is False


async def test_safe_mode_refuses_changes_but_serves_reads(v2_client: Client) -> None:
    await _put(v2_client, {"type": "rainbow"})
    core = core_of(v2_client)
    enter_safe_mode(core)
    before = core.config.model_dump()
    for method, path, body in (
        ("PUT", EFFECT, {"type": "single_color"}),
        ("PATCH", EFFECT, {"config": {"speed": 3.0}}),
        ("DELETE", EFFECT, None),
        ("POST", f"{EFFECT}/randomize", None),
        ("POST", f"{EFFECT}/reset", None),
        ("DELETE", f"{BIRD}/effect-history/rainbow", None),
    ):
        resp = await v2_client.request(method, path, json=body)
        await expect_problem(resp, 409, "safe-mode")
    assert core.config.model_dump() == before
    assert (await v2_client.get(EFFECT)).status == 200
    assert (await v2_client.get(f"{BIRD}/effect-history")).status == 200
    assert (await v2_client.post(f"{BIRD}/restore-effect")).status == 204


async def test_put_refuses_a_setting_naming_a_missing_virtual(
    v2_client: Client,
) -> None:
    resp = await v2_client.put(
        f"{V}/{IDS.matrix}/effect",
        json={"type": "radial", "config": {"source_virtual": "ghost"}},
    )
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "config", "source_virtual"]
    assert body["errors"][0]["type"] == "light_id_unknown"


@pytest.mark.parametrize("effect_type", ["blender", "radial"])
async def test_an_effects_own_settings_can_be_sent_back(
    v2_client: Client, effect_type: str
) -> None:
    """The defaults name no virtual, which is not naming a missing one."""
    effect = f"{V}/{IDS.matrix}/effect"
    assert (await v2_client.put(effect, json={"type": effect_type})).status == 200
    assert (await v2_client.post(f"{effect}/reset")).status == 200
    shown = await (await v2_client.get(effect)).json()
    resp = await v2_client.put(
        effect, json={"type": effect_type, "config": shown["config"]}
    )
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["effect"]["config"] == shown["config"]


async def test_radials_former_default_can_still_be_sent(v2_client: Client) -> None:
    """A client may have kept "unknown", its default before "", for none."""
    effect = f"{V}/{IDS.matrix}/effect"
    config = {"source_virtual": "unknown"}
    resp = await v2_client.put(effect, json={"type": "radial", "config": config})
    assert resp.status == 200, await resp.text()
    resp = await v2_client.patch(effect, json={"config": config})
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["config"]["source_virtual"] == "unknown"
    resp = await v2_client.post(
        f"{V}/set-effect",
        json={"type": "radial", "config": config, "virtual_ids": [IDS.matrix]},
    )
    assert (await resp.json())["applied"] == 1


async def test_a_patch_leaves_a_stored_reference_to_nothing_alone(
    v2_client: Client,
) -> None:
    core_of(v2_client).virtuals.set_effect(
        VirtualId(IDS.matrix),
        "radial",
        PluginConfig.model_validate({"source_virtual": "gone"}),
    )
    effect = f"{V}/{IDS.matrix}/effect"
    resp = await v2_client.patch(effect, json={"config": {"brightness": 0.5}})
    assert resp.status == 200, await resp.text()
    config = (await resp.json())["config"]
    assert (config["brightness"], config["source_virtual"]) == (0.5, "gone")
    resp = await v2_client.patch(effect, json={"config": {"source_virtual": "gone"}})
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "config", "source_virtual"]


async def test_a_patch_is_checked_with_the_stored_settings(v2_client: Client) -> None:
    virtuals = core_of(v2_client).virtuals
    bird = virtuals.set_effect(VirtualId(IDS.bird), "rainbow", PluginConfig())
    effect = bird.active_effect
    # No config can store a number here, so only this check can meet it.
    effect._stored_config = effect.config.model_copy(update={"background_color": 5})
    patch = {"config": {"brightness": 0.5}}
    with pytest.warns(UserWarning, match="field_name='background_color'"):
        resp = await v2_client.patch(f"{BIRD}/effect", json=patch)
    body = await expect_problem(resp, 409, "conflict")
    assert body["message"]["params"] == {"setting": "config.background_color"}


async def test_put_takes_a_setting_naming_a_live_virtual(v2_client: Client) -> None:
    resp = await v2_client.put(
        f"{V}/{IDS.matrix}/effect",
        json={"type": "radial", "config": {"source_virtual": IDS.bird}},
    )
    assert resp.status == 200, await resp.text()
    body = (await resp.json())["effect"]
    assert body["config"]["source_virtual"] == IDS.bird


async def test_a_setting_can_be_the_id_of_a_saved_gradient(v2_client: Client) -> None:
    """The answer holds the id, so a client knows what the light follows."""
    core = core_of(v2_client)
    dawn = core.palette.gradients.create("Dawn", DAWN)
    body = await _put(v2_client, {"type": "gradient", "config": {"gradient": dawn.id}})
    assert body["config"]["gradient"] == dawn.id
    # Another setting is changed, and the id stays.
    resp = await v2_client.patch(EFFECT, json={"config": {"brightness": 0.5}})
    assert (await resp.json())["config"]["gradient"] == dawn.id
    virtual = core.virtuals.get_or_raise(VirtualId(IDS.bird))
    assert virtual.active_effect.config.gradient == DAWN


async def test_a_built_in_gradients_name_is_answered_as_its_id(
    v2_client: Client,
) -> None:
    config = {"gradient": "Dancefloor"}
    body = await _put(v2_client, {"type": "gradient", "config": config})
    assert body["config"]["gradient"] == LEDFX_GRADIENT_IDS["Dancefloor"]


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("gradient", "grd_zzzzzzzzzz"),  # no such entry
        ("gradient", LEDFX_COLOR_IDS["red"]),  # a color
        ("background_color", "col_zzzzzzzzzz"),
        ("background_color", LEDFX_GRADIENT_IDS["Dancefloor"]),
    ],
)
async def test_an_id_that_fits_no_entry_is_refused(
    v2_client: Client, setting: str, value: str
) -> None:
    resp = await v2_client.put(
        EFFECT, json={"type": "gradient", "config": {setting: value}}
    )
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "config", setting]
