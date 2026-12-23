"""Three effect types got new names. v1, MQTT and the websocket still take the old
ones, and answer the new. v2 knows only the new."""

import asyncio
import importlib
import json
from collections.abc import Iterator, Mapping
from unittest.mock import MagicMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import ledfx.integrations.mqtt_hass as hass_module
from ledfx.api.effects import EffectsEndpoint
from ledfx.api.preset_delete import PresetDeleteEndpoint
from ledfx.api.presets import PresetsEndpoint
from ledfx.api.scenes import ScenesEndpoint
from ledfx.api.virtual_effects import EffectsEndpoint as VirtualEffectsEndpoint
from ledfx.api.virtual_effects_delete import EffectsEndpoint as EffectDeleteEndpoint
from ledfx.api.virtual_presets import VirtualPresetsEndpoint
from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import Preset, Scene
from ledfx.effects import Effect
from ledfx.events import EffectSetEvent, Event
from ledfx.integrations.mqtt_hass import MQTT_HASS
from ledfx.old_effect_types import NEW_NAMES
from ledfx.scenes import SceneManager
from tests.test_qlc_scene_events import BLACKOUT, qlc_core, request
from tests.test_utilities.mqtt_message import mqtt_message
from tests.test_utilities.palette import gradient_id, saved_gradients
from tests.test_utilities.stored_listeners import without_ids
from tests.test_utilities.virtuals_core import running_core
from tests.test_websocket_subscribe import make_connection
from tests.v1_golden.harness import build_app

BIRD = VirtualIdStr("dj bird")
EFFECTS = "/api/virtuals/dj%20bird/effects"
PRESETS = "/api/effects/singleColor/presets"


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    monkeypatch.setattr(hass_module, "get_primary_ip", lambda: "127.0.0.1")
    for core in running_core(monkeypatch):
        core.config.user_presets["single_color"] = {
            "mine": Preset(name="Mine", config={"color": "#00ff00"})
        }
        core.scenes = SceneManager(core)
        yield core


@pytest.fixture
async def client(ledfx: MagicMock) -> TestClient[web.Request, web.Application]:
    endpoints = (
        VirtualEffectsEndpoint,
        EffectDeleteEndpoint,
        VirtualPresetsEndpoint,
        EffectsEndpoint,
        PresetsEndpoint,
        PresetDeleteEndpoint,
        ScenesEndpoint,
    )
    return TestClient(TestServer(build_app(ledfx, endpoints)))


async def answer(
    client: TestClient[web.Request, web.Application],
    method: str,
    path: str,
    body: Mapping[str, object] | None = None,
) -> str:
    """The text of an answer, which must be a success without the old name."""
    async with client:
        response = await client.request(method, path, json=body)
        text = await response.text()
    assert json.loads(text)["status"] == "success", text
    assert "singleColor" not in text
    return text


def running(ledfx: MagicMock) -> str | None:
    effect = ledfx.virtuals.get_or_raise(BIRD).active_effect
    return effect.type if effect else None


def test_each_new_name_is_an_effect_and_no_old_one() -> None:
    for new in NEW_NAMES.values():
        importlib.import_module(f"ledfx.effects.{new}")
    types = Effect.registry()
    assert set(NEW_NAMES.values()) <= set(types)
    assert not set(NEW_NAMES) & set(types)


# ---- v1 ----


@pytest.mark.parametrize("old, new", NEW_NAMES.items())
async def test_v1_starts_an_effect_by_its_old_type(
    ledfx: MagicMock,
    client: TestClient[web.Request, web.Application],
    old: str,
    new: str,
) -> None:
    text = await answer(client, "POST", EFFECTS, {"type": old, "config": {}})
    assert json.loads(text)["effect"]["type"] == new
    assert running(ledfx) == new
    entry = ledfx.virtuals.get_or_raise(BIRD).entry
    assert entry.effect.type == new


async def test_v1_changes_an_effect_by_its_old_type(
    ledfx: MagicMock, client: TestClient[web.Request, web.Application]
) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", None)
    body = {"type": "singleColor", "config": {"color": "#0000ff"}}
    await answer(client, "PUT", EFFECTS, body)
    changed = ledfx.virtuals.get_or_raise(BIRD).active_effect
    assert (changed.type, changed.config.color) == ("single_color", "#0000ff")


async def test_v1_forgets_the_settings_of_an_old_type(
    ledfx: MagicMock, client: TestClient[web.Request, web.Application]
) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", None)
    assert "single_color" in ledfx.virtuals.get_or_raise(BIRD).entry.effects
    path = f"{EFFECTS}/delete"
    await answer(client, "POST", path, {"type": "singleColor"})
    assert "single_color" not in ledfx.virtuals.get_or_raise(BIRD).entry.effects


async def test_v1_applies_an_old_type_to_all(
    ledfx: MagicMock, client: TestClient[web.Request, web.Application]
) -> None:
    body = {
        "action": "apply_global_effect",
        "type": "singleColor",
        "virtuals": ["dj bird"],
    }
    text = await answer(client, "PUT", "/api/effects", body)
    assert "Applied effect 'single_color' to 1 virtuals" in text
    assert running(ledfx) == "single_color"


async def test_v1_applies_a_preset_of_an_old_type(
    ledfx: MagicMock, client: TestClient[web.Request, web.Application]
) -> None:
    body = {
        "category": "user_presets",
        "effect_id": "singleColor",
        "preset_id": "mine",
    }
    await answer(client, "PUT", "/api/virtuals/dj%20bird/presets", body)
    assert running(ledfx) == "single_color"


async def test_v1_lists_the_presets_of_an_old_type(
    client: TestClient[web.Request, web.Application],
) -> None:
    shown = json.loads(await answer(client, "GET", PRESETS))
    assert shown["effect"] == "single_color"
    assert "mine" in shown["user_presets"]


async def test_v1_renames_a_preset_of_an_old_type(
    ledfx: MagicMock, client: TestClient[web.Request, web.Application]
) -> None:
    body = {"category": "user_presets", "preset_id": "mine", "name": "Ours"}
    await answer(client, "PUT", PRESETS, body)
    assert ledfx.config.user_presets["single_color"]["mine"].name == "Ours"


@pytest.mark.parametrize("path", [PRESETS, f"{PRESETS}/mine"])
async def test_v1_deletes_a_preset_of_an_old_type(
    ledfx: MagicMock, client: TestClient[web.Request, web.Application], path: str
) -> None:
    body = {"category": "user_presets", "preset_id": "mine"}
    await answer(client, "DELETE", path, body)
    assert "mine" not in ledfx.config.user_presets.get("single_color", {})


async def test_v1_saves_a_scene_with_an_old_type(
    ledfx: MagicMock, client: TestClient[web.Request, web.Application]
) -> None:
    entry = {"action": "activate", "type": "singleColor", "config": {}}
    body = {"name": "Calm", "virtuals": {"dj bird": entry}}
    text = await answer(client, "POST", "/api/scenes", body)
    scene = ledfx.config.scenes[json.loads(text)["scene"]["id"]]
    assert scene.virtuals["dj bird"].type == "single_color"


async def test_a_scene_sent_back_with_an_old_type_stays_linked(
    ledfx: MagicMock, client: TestClient[web.Request, web.Application]
) -> None:
    """To the saved gradient, of which v1 shows only the value."""
    dawn = "linear-gradient(90deg, #ff0000 0%, #ffff00 100%)"
    ledfx.config.user_gradients.update(saved_gradients({"Dawn": dawn}))
    bird = {"type": "multi_bar", "config": {"gradient": gradient_id(0)}}
    scene = Scene.model_validate({"name": "Bars", "virtuals": {BIRD: bird}})
    scene_id = ledfx.scenes.create(scene)
    sent = {"type": "multiBar", "config": {"gradient": dawn}}
    await answer(
        client, "POST", "/api/scenes", {"id": scene_id, "virtuals": {BIRD: sent}}
    )
    stored = ledfx.scenes.get_or_raise(scene_id).virtuals[BIRD]
    assert (stored.type, stored.config) == ("multi_bar", {"gradient": gradient_id(0)})


async def test_a_qlc_listener_takes_an_old_type() -> None:
    core, _ = await qlc_core([])
    sent = {"event_type": "effect_set", "event_filter": {"effect_type": "singleColor"}}
    assert await request(core, "POST", {**sent, "qlc_payload": BLACKOUT}) == "success"
    (entry,) = core.config.integrations
    now = {"effect_type": "single_color"}
    assert without_ids(entry.data) == [["effect_set", now, True, BLACKOUT]]

    assert await request(core, "PUT", sent) == "success"
    assert without_ids(entry.data) == [["effect_set", now, False, BLACKOUT]]
    assert await request(core, "DELETE", sent) == "success"
    assert entry.data == []


# ---- MQTT and the websocket ----


def test_home_assistant_starts_an_effect_by_its_old_type(ledfx: MagicMock) -> None:
    config = MQTT_HASS.Config(name="HA", topic="ha")
    integration = MQTT_HASS(ledfx, config, False, None)
    payload = json.dumps({"state": "on", "effect": "singleColor"}).encode()
    integration._handle_message(
        MagicMock(), mqtt_message("ha/light/dj bird/set", payload)
    )
    assert running(ledfx) == "single_color"


@pytest.mark.parametrize("key", ["effect_type", "effect_id"])
async def test_a_subscription_with_an_old_type_gets_its_events(
    key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    core, connection = make_connection()
    connection.subscribe_event_handler(
        {
            "id": 1,
            "type": "subscribe_event",
            "event_type": Event.EFFECT_SET,
            "event_filter": {key: "singleColor"},
        }
    )
    sent = MagicMock()
    monkeypatch.setattr(connection, "send_event", sent)
    for effect_type in ("rainbow", "single_color"):
        core.events.fire_event(
            EffectSetEvent("Name", effect_type, "strip", effect_type, True, False)
        )
    for _ in range(3):
        await asyncio.sleep(0)
    ((_, event),) = [call.args for call in sent.call_args_list]
    assert event.effect_type == "single_color"
