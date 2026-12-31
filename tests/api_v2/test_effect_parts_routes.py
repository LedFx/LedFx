"""/api/v2: the effects that a virtual's effect runs itself."""

from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.configuration.fields import DeviceId, VirtualId
from ledfx.configuration.models import EffectPart, replace_model
from ledfx.effects.blender import Blender
from ledfx.effects.temporal import TemporalEffect
from ledfx.events import LedFxShutdownEvent
from ledfx.integrations import IntegrationManager
from ledfx.preview import PreviewSampler
from ledfx.scenes import SceneManager
from ledfx.venues import VenueManager
from tests.api_v2.live_client import LiveClient, greeted
from tests.api_v2.test_live_previews import receive_frame
from tests.api_v2.virtuals_client import (
    IDS,
    NO_VIRTUAL,
    Client,
    EffectJson,
    V,
    core_of,
    expect_problem,
)
from tests.test_utilities.virtuals_core import (
    cfg,
    deliver_events,
    enter_safe_mode,
    running_core,
)

MATRIX, BIRD = VirtualId(IDS.matrix), VirtualId(IDS.bird)
EFFECT = f"{V}/{IDS.matrix}/effect"
MASK = f"{EFFECT}/parts/mask"
TEXT: dict[str, object] = {"type": "texter2d", "config": {"text": "Hi"}}
P = "/api/v2/effects/blender/presets"
S = "/api/v2/scenes"


class BlenderJson(EffectJson):
    parts: dict[str, EffectJson | None]


@pytest.fixture
async def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    """matrix runs a Blender whose mask is a text that it runs itself. strip is a
    dummy device, so its lights have no LEDs."""
    for core in running_core(monkeypatch, IDS):
        deliver_events(core)
        core.scenes = SceneManager(core)
        core.venues = VenueManager(core)
        core.integrations = IntegrationManager(core)
        core.drawing.stop(1)  # draw does it
        core.preview_sampler = PreviewSampler(core)
        core.devices.get(IDS.strip).type = "dummy"
        core.virtuals.set_device_rows(DeviceId(IDS.matrix_device), 8)
        mask = EffectPart.model_validate(TEXT)
        core.virtuals.set_effect(MATRIX, "blender", cfg({}), parts={"mask": mask})
        yield core


async def blender(client: Client) -> BlenderJson:
    resp = await client.get(EFFECT)
    assert resp.status == 200, await resp.text()
    body: BlenderJson = await resp.json()
    return body


def types(effect: BlenderJson) -> dict[str, str | None]:
    return {name: part and part["type"] for name, part in effect["parts"].items()}


def blender_on(core: MagicMock) -> Blender:
    effect = core.virtuals.get_or_raise(MATRIX).running_effect
    assert isinstance(effect, Blender)
    return effect


ONLY_A_MASK = {"mask": "texter2d", "foreground": None, "background": None}


# ---- what an effect says of its parts


async def test_an_effect_says_each_part_it_can_have(v2_client: Client) -> None:
    effect = await blender(v2_client)
    assert types(effect) == ONLY_A_MASK
    mask = effect["parts"]["mask"]
    assert mask is not None
    assert mask["config"]["text"] == "Hi"

    [listed] = [v for v in await _json(v2_client, V) if v["id"] == MATRIX]
    assert listed["effect"] == effect
    [remembered] = await _json(v2_client, f"{V}/{MATRIX}/effect-history")
    assert remembered == effect


async def test_an_effect_that_can_have_none_has_no_parts(v2_client: Client) -> None:
    resp = await v2_client.put(f"{V}/{BIRD}/effect", json={"type": "rainbow"})
    assert "parts" not in (await resp.json())["effect"]


async def _json(client: Client, path: str) -> list[dict[str, object]]:
    resp = await client.get(path)
    assert resp.status == 200, await resp.text()
    body: list[dict[str, object]] = await resp.json()
    return body


# ---- "Another light"


async def of_another_light(client: Client) -> dict[str, object]:
    """The settings of the mask that are its own."""
    mask = (await blender(client))["parts"]["mask"]
    assert mask is not None
    assert mask["type"] == "another_light"
    return {name: mask["config"][name] for name in ("virtual_id", "fit")}


async def test_a_part_can_show_another_light(v2_client: Client) -> None:
    shown: dict[str, object] = {"virtual_id": IDS.bird, "fit": "tile"}
    resp = await v2_client.put(MASK, json={"type": "another_light", "config": shown})
    assert resp.status == 200, await resp.text()
    assert await of_another_light(v2_client) == shown

    nowhere = {"config": {"virtual_id": NO_VIRTUAL}}
    resp = await v2_client.patch(MASK, json=nowhere)
    await expect_problem(resp, 422, "validation")
    resp = await v2_client.patch(MASK, json={"config": {"virtual_id": ""}})
    assert resp.status == 200, await resp.text()

    # Whoever deletes that light leaves the part, for another one.
    resp = await v2_client.patch(MASK, json={"config": {"virtual_id": IDS.bird}})
    await v2_client.delete(f"{V}/{IDS.bird}")
    assert await of_another_light(v2_client) == {**shown, "virtual_id": ""}


async def test_no_light_can_run_it(v2_client: Client) -> None:
    only_a_part = {"type": "another_light", "config": {"virtual_id": IDS.bird}}
    resp = await v2_client.put(EFFECT, json=only_a_part)
    problem = await expect_problem(resp, 422, "validation")
    assert problem["message"]["key"] == "effect_only_as_part"
    entry = {"virtual_id": MATRIX, "action": "activate", "effect": only_a_part}
    resp = await v2_client.post(S, json={"name": "Mine", "virtuals": [entry]})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["message"]["key"] == "effect_only_as_part"
    assert types(await blender(v2_client)) == ONLY_A_MASK


# ---- PUT /effect


async def test_an_effect_starts_with_parts(v2_client: Client) -> None:
    body = {
        "type": "blender",
        "config": {"mask_cutoff": 0.5},
        "parts": {"foreground": {"type": "gradient", "config": {"speed": 3}}},
    }
    resp = await v2_client.put(EFFECT, json=body)
    assert resp.status == 200, await resp.text()
    effect = await blender(v2_client)
    assert types(effect) == {"mask": None, "foreground": "gradient", "background": None}
    foreground = effect["parts"]["foreground"]
    assert foreground is not None
    assert foreground["config"]["speed"] == 3


async def test_what_a_client_read_can_be_sent_back(v2_client: Client) -> None:
    effect = await blender(v2_client)
    await v2_client.delete(EFFECT)
    resp = await v2_client.put(EFFECT, json=effect)
    assert resp.status == 200, await resp.text()
    assert await blender(v2_client) == effect


@pytest.mark.parametrize(
    "config", [{}, {"config": {"mask_cutoff": 0.5}}, {"parts": None}]
)
async def test_a_client_that_knows_nothing_of_parts_leaves_them(
    v2_client: Client, config: dict[str, object]
) -> None:
    await v2_client.put(EFFECT, json={"type": "rainbow"})
    await v2_client.put(EFFECT, json={"type": "blender", **config})
    assert types(await blender(v2_client)) == ONLY_A_MASK


async def test_no_parts_takes_them_away(v2_client: Client) -> None:
    await v2_client.put(EFFECT, json={"type": "blender", "parts": {}})
    assert not blender_on(core_of(v2_client)).parts


@pytest.mark.parametrize(
    ("of_type", "parts", "loc", "type_"),
    [
        ("blender", {"nose": TEXT}, ["nose"], "extra_forbidden"),
        ("blender", {"mask": {"type": "ghost"}}, ["mask", "type"], None),
        ("blender", {"mask": {"type": "blender"}}, ["mask", "type"], None),
        (
            "blender",
            {"mask": {"type": "rainbow", "config": {"speed": "very"}}},
            ["mask", "config", "speed"],
            None,
        ),
        ("rainbow", {"mask": TEXT}, ["mask"], None),
    ],
)
async def test_what_is_wrong_in_a_part_has_its_place(
    v2_client: Client,
    of_type: str,
    parts: dict[str, object],
    loc: list[str],
    type_: str | None,
) -> None:
    resp = await v2_client.put(EFFECT, json={"type": of_type, "parts": parts})
    problem = await expect_problem(resp, 422, "validation")
    [error] = problem["errors"]
    assert error["loc"] == ["body", "parts", *loc]
    assert type_ in (None, error["type"])
    assert types(await blender(v2_client)) == ONLY_A_MASK


# ---- one part


async def test_a_part_can_be_read(v2_client: Client) -> None:
    mask = await (await v2_client.get(MASK)).json()
    assert mask == (await blender(v2_client))["parts"]["mask"]
    resp = await v2_client.get(f"{EFFECT}/parts/foreground")
    assert resp.status == 200
    assert await resp.json() is None


async def test_a_part_is_chosen(v2_client: Client) -> None:
    core = core_of(v2_client)
    running = blender_on(core)
    resp = await v2_client.put(MASK, json={"type": "gradient", "config": {"speed": 2}})
    assert resp.status == 200, await resp.text()
    answer = await resp.json()
    assert (answer["type"], answer["config"]["speed"]) == ("gradient", 2)
    assert blender_on(core) is running  # it goes on
    assert running.parts["mask"].type == "gradient"
    entry = core.virtuals.get_or_raise(MATRIX).entry
    assert entry.effect.parts["mask"].type == "gradient"


async def test_no_setting_of_a_blender_names_a_light(v2_client: Client) -> None:
    resp = await v2_client.patch(EFFECT, json={"config": {"mask": BIRD}})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "config", "mask"]


async def test_a_part_changes_some_settings(v2_client: Client) -> None:
    for body in ({"config": {"text": "Ho"}}, {**TEXT, "config": {"text": "Hey"}}):
        resp = await v2_client.patch(MASK, json=body)
        assert resp.status == 200, await resp.text()
    part = blender_on(core_of(v2_client)).parts["mask"]
    assert part.config.as_dict()["text"] == "Hey"
    entry = core_of(v2_client).virtuals.get_or_raise(MATRIX).entry
    assert entry.effect.parts["mask"].config["text"] == "Hey"


async def test_a_change_for_another_effect_than_the_part_runs(
    v2_client: Client,
) -> None:
    resp = await v2_client.patch(MASK, json={"type": "rainbow", "config": {}})
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["message"]["key"] == "light_runs_other_effect"


async def test_a_part_is_taken_away(v2_client: Client) -> None:
    resp = await v2_client.delete(MASK)
    assert resp.status == 204
    assert set(types(await blender(v2_client)).values()) == {None}
    assert (await v2_client.delete(MASK)).status == 204  # as often as you like


async def test_a_part_that_isnt_there_has_no_settings(v2_client: Client) -> None:
    path = f"{EFFECT}/parts/foreground"
    resp = await v2_client.patch(path, json={"config": {"speed": 2}})
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["message"]["key"] == "effect_part_not_chosen"


@pytest.mark.parametrize(
    ("path", "status", "suffix"),
    [
        (f"{EFFECT}/parts/nose", 404, "not-found"),
        (f"{V}/{NO_VIRTUAL}/effect/parts/mask", 404, "not-found"),
        (f"{V}/{BIRD}/effect/parts/mask", 409, "conflict"),  # it runs nothing
        (f"{V}/{IDS.mirror}/effect/parts/mask", 404, "not-found"),  # a rainbow
    ],
)
@pytest.mark.parametrize(
    ("method", "body"),
    [
        ("GET", None),
        ("PUT", TEXT),
        ("PATCH", {"config": {}}),
        ("DELETE", None),
    ],
)
async def test_no_such_part(
    v2_client: Client,
    method: str,
    body: dict[str, object] | None,
    path: str,
    status: int,
    suffix: str,
) -> None:
    core_of(v2_client).virtuals.set_effect(VirtualId(IDS.mirror), "rainbow", cfg({}))
    await expect_problem(
        await v2_client.request(method, path, json=body), status, suffix
    )


async def test_the_spec_says_that_no_effect_may_run(v2_client: Client) -> None:
    spec = await (await v2_client.get("/api/v2/openapi.json")).json()
    part = spec["paths"]["/api/v2/virtuals/{virtual_id}/effect/parts/{part}"]
    assert all("409" in operation["responses"] for operation in part.values())


async def test_safe_mode_changes_no_part(v2_client: Client) -> None:
    enter_safe_mode(core_of(v2_client))
    for method, path, body in (
        ("PUT", MASK, TEXT),
        ("PATCH", MASK, {"config": {"text": "Ho"}}),
        ("DELETE", MASK, None),
    ):
        resp = await v2_client.request(method, path, json=body)
        await expect_problem(resp, 409, "safe-mode")


# ---- presets and scenes


async def test_a_preset_has_the_parts(v2_client: Client) -> None:
    body = {"name": "Mix", "config": {"mask_cutoff": 0.5}, "parts": {"mask": TEXT}}
    resp = await v2_client.post(P, json=body)
    assert resp.status == 201, await resp.text()
    preset = await resp.json()
    assert types(preset["effect"]) == ONLY_A_MASK

    path = f"{P}/{preset['id']}"
    changed = await (await v2_client.patch(path, json={"name": "Mix 2"})).json()
    assert types(changed["effect"]) == ONLY_A_MASK
    changed = await (await v2_client.patch(path, json={"parts": None})).json()
    assert types(changed["effect"]) == ONLY_A_MASK
    parts = {"background": {"type": "rainbow"}}
    changed = await (await v2_client.patch(path, json={"parts": parts})).json()
    mixed = {"mask": None, "foreground": None, "background": "rainbow"}
    assert types(changed["effect"]) == mixed

    ref = {"type": "blender", "preset_id": preset["id"]}
    resp = await v2_client.post(f"{V}/{MATRIX}/apply-preset", json=ref)
    assert types((await resp.json())["effect"]) == mixed
    [active] = [
        p for p in await _json(v2_client, f"{V}/{MATRIX}/presets") if p["active"]
    ]
    assert active["id"] == preset["id"]


async def test_a_part_has_presets(v2_client: Client) -> None:
    core = core_of(v2_client)
    resp = await v2_client.post(
        f"{V}/{MATRIX}/save-preset", json={"name": "Hi", "part": "mask"}
    )
    assert resp.status == 200, await resp.text()
    saved = await resp.json()
    assert saved["effect"]["type"] == "texter2d"

    # The type is that of the part, not of the effect that runs it.
    for type_id, status in (("texter2d", 200), ("blender", 409)):
        body = {"name": "Hi", "type": type_id, "part": "mask"}
        resp = await v2_client.post(f"{V}/{MATRIX}/save-preset", json=body)
        assert resp.status == status, await resp.text()

    await v2_client.patch(MASK, json={"config": {"text": "Ho"}})
    shown = await _json(v2_client, f"{V}/{MATRIX}/presets?part=mask")
    assert {p["id"]: p["active"] for p in shown}[saved["id"]] is False

    ref = {"type": "texter2d", "preset_id": saved["id"], "part": "mask"}
    resp = await v2_client.post(f"{V}/{MATRIX}/apply-preset", json=ref)
    assert resp.status == 200, await resp.text()
    assert types((await resp.json())["effect"]) == ONLY_A_MASK
    assert blender_on(core).parts["mask"].config.as_dict()["text"] == "Hi"
    shown = await _json(v2_client, f"{V}/{MATRIX}/presets?part=mask")
    assert {p["id"]: p["active"] for p in shown}[saved["id"]] is True
    assert await _json(v2_client, f"{V}/{MATRIX}/presets?part=foreground") == []


async def test_a_part_without_its_type_is_refused(v2_client: Client) -> None:
    """The parts that a preset gets take the place of those it has, so each is sent
    whole. The spec says so too."""
    resp = await v2_client.post(P, json={"name": "Mix", "config": {}})
    path = f"{P}/{(await resp.json())['id']}"
    parts = {"mask": {"config": {"brightness": 0.5}}}
    resp = await v2_client.patch(path, json={"parts": parts})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "parts", "mask", "type"]

    spec = await (await v2_client.get("/api/v2/openapi.json")).json()
    schemas = spec["components"]["schemas"]
    sent = {
        name: schemas[name]["properties"]["parts"]["anyOf"]
        for name in ("PresetCreate", "PresetUpdatePartial")
    }
    assert sent["PresetUpdatePartial"] == sent["PresetCreate"]
    assert schemas["EffectPartBody"]["required"] == ["type"]


async def test_a_preset_that_the_part_no_longer_takes_is_a_conflict(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stored preset is the problem, not the request, as for a whole light."""
    # Shown as stored, which the check of every answer in tests would refuse.
    monkeypatch.setenv("LEDFX_API_VALIDATE_RESPONSES", "0")
    core = core_of(v2_client)
    preset_id = core.presets.create("rainbow", "Fast", {"speed": 2.0})
    core.config.user_presets["rainbow"][preset_id].config["speed"] = 1000.0

    ref = {"type": "rainbow", "preset_id": preset_id, "part": "mask"}
    resp = await v2_client.post(f"{V}/{MATRIX}/apply-preset", json=ref)

    problem = await expect_problem(resp, 409, "conflict")
    assert problem["message"] == {
        "key": "stored_setting_not_valid",
        "params": {"setting": "config.speed"},
    }
    assert types(await blender(v2_client)) == ONLY_A_MASK


async def test_a_virtual_names_the_preset_of_each_part(v2_client: Client) -> None:
    async def matching(virtual_id: str = MATRIX) -> dict[str, str | None]:
        virtual = await (await v2_client.get(f"{V}/{virtual_id}")).json()
        [listed] = [v for v in await _json(v2_client, V) if v["id"] == virtual_id]
        assert listed["matching_part_preset_ids"] == virtual["matching_part_preset_ids"]
        names: dict[str, str | None] = virtual["matching_part_preset_ids"]
        return names

    none = dict.fromkeys(ONLY_A_MASK)
    assert await matching() == none
    await v2_client.put(MASK, json={"type": "rainbow"})
    assert await matching() == {**none, "mask": "reset"}
    await v2_client.patch(MASK, json={"config": {"speed": 0.123}})
    assert await matching() == none
    core_of(v2_client).virtuals.set_effect(BIRD, "rainbow", cfg({}))
    assert await matching(BIRD) == {}
    assert await matching(IDS.empty) == {}


async def test_a_scene_has_the_parts(v2_client: Client) -> None:
    resp = await v2_client.post(S, json={"name": "Party", "virtual_ids": [MATRIX]})
    assert resp.status == 201, await resp.text()
    scene = await resp.json()
    path = f"{S}/{scene['id']}"
    [entry] = scene["virtuals"]
    assert types(entry["effect"]) == ONLY_A_MASK
    assert scene["active"] is True

    async def change(**effect: object) -> dict[str, str | None]:
        sent = {"virtual_id": MATRIX, "action": "activate", "effect": effect}
        resp = await v2_client.patch(path, json={"virtuals": [sent]})
        assert resp.status == 200, await resp.text()
        [shown] = (await resp.json())["virtuals"]
        return types(shown["effect"])

    # As it was read; by a client that knows nothing of parts; and without any.
    assert await change(**entry["effect"]) == ONLY_A_MASK
    assert await change(type="blender", config={"mask_cutoff": 0.5}) == ONLY_A_MASK
    assert await change(type="blender", config={}, parts={}) == dict.fromkeys(
        ONLY_A_MASK
    )
    await v2_client.post(f"{path}/activate")
    assert not blender_on(core_of(v2_client)).parts


@pytest.mark.parametrize("preset", ["Mine", "reset"])
async def test_a_scene_that_leaves_its_preset_keeps_the_parts(
    v2_client: Client, preset: str
) -> None:
    """A client that knows no parts sends other settings, and preset null. The parts are
    those that the scene started until then: with a built-in preset, which has none,
    those that the light had last."""
    preset_id = preset
    if preset == "Mine":
        body: dict[str, object] = {"name": preset, "config": {}}
        body["parts"] = {"mask": TEXT}
        preset_id = (await (await v2_client.post(P, json=body)).json())["id"]
    entry: dict[str, object] = {
        "virtual_id": MATRIX,
        "action": "activate",
        "preset": {"type": "blender", "preset_id": preset_id},
    }
    resp = await v2_client.post(S, json={"name": "Party", "virtuals": [entry]})
    assert resp.status == 201, await resp.text()
    path = f"{S}/{(await resp.json())['id']}"

    effect = {"type": "blender", "config": {"mask_cutoff": 0.5}}
    entry = {**entry, "preset": None, "effect": effect}
    resp = await v2_client.patch(path, json={"virtuals": [entry]})
    assert resp.status == 200, await resp.text()

    [changed] = (await resp.json())["virtuals"]
    assert types(changed["effect"]) == ONLY_A_MASK
    assert changed["effect"]["config"]["mask_cutoff"] == 0.5
    assert (await v2_client.post(f"{path}/activate")).status == 200
    assert types(await blender(v2_client)) == ONLY_A_MASK


async def test_a_part_of_a_scene_has_its_place(v2_client: Client) -> None:
    effect = {"type": "blender", "config": {}, "parts": {"mask": {"type": "ghost"}}}
    entry = {"virtual_id": MATRIX, "action": "activate", "effect": effect}
    resp = await v2_client.post(S, json={"name": "New", "virtuals": [entry]})
    problem = await expect_problem(resp, 422, "validation")
    [error] = problem["errors"]
    place = ["body", "virtuals", 0, "effect", "parts", "mask", "type"]
    assert error["loc"] == place


# ---- the preview of a part


@pytest.fixture
async def live(v2_client: Client, v2_ledfx: MagicMock) -> AsyncIterator[LiveClient]:
    client = await greeted(await v2_client.ws_connect("/api/v2/websocket"))
    yield client
    v2_ledfx.events.fire_event(LedFxShutdownEvent())


def draw(core: MagicMock) -> None:
    """One frame, as the drawing thread makes it."""
    virtual = core.virtuals.get_or_raise(MATRIX)
    for part in blender_on(core).parts.values():
        if isinstance(part, TemporalEffect):
            part.step()
    virtual.active_effect._render()
    virtual._fire_update_event(np.zeros((virtual.pixel_count, 3)))


async def test_a_part_shows_what_nobody_sees_in_the_mix(
    live: LiveClient, v2_client: Client
) -> None:
    core = core_of(v2_client)
    blue = {"type": "single_color", "config": {"color": "#0000ff"}}
    await v2_client.put(f"{EFFECT}/parts/background", json=blue)

    ask = {"virtual_id": MATRIX, "part": "background"}
    assert (await live.ask("subscribe_virtual_preview", 1, **ask))["type"] == "ok"
    draw(core)
    header, rgb = await receive_frame(live)
    assert header[2:4] == (8, 8)
    assert rgb == bytes([0, 0, 255]) * 64

    # A page that opens now has the picture at once.
    await live.ask("subscribe_virtual_preview", 2, **ask)
    frames = [await receive_frame(live) for _ in range(2)]  # the first has it again
    assert {header[-1]: rgb for header, rgb in frames}[2] == bytes([0, 0, 255]) * 64


@pytest.mark.parametrize("grouping", [2, 3])
async def test_a_part_has_as_many_pixels_as_the_light(
    live: LiveClient, v2_client: Client, grouping: int
) -> None:
    """Also when a group of LEDs goes beyond the end of a row."""
    core = core_of(v2_client)
    virtual = core.virtuals.get_or_raise(MATRIX)
    core.virtuals.set_config(MATRIX, replace_model(virtual.config, grouping=grouping))
    draw(core)
    sizes = []
    for ask_id, part in enumerate((None, "mask"), 1):
        ask = {"virtual_id": MATRIX, "part": part}
        await live.ask("subscribe_virtual_preview", ask_id, **ask)
        header, _ = await receive_frame(live)
        sizes.append(header[2:4])
    assert sizes == [(8, 8), (8, 8)]


async def test_a_part_that_isnt_there_shows_nothing(
    live: LiveClient, v2_client: Client
) -> None:
    ask = {"virtual_id": MATRIX, "part": "foreground"}
    assert (await live.ask("subscribe_virtual_preview", 1, **ask))["type"] == "ok"
    draw(core_of(v2_client))
    await live.expect_nothing_more()
