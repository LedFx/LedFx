"""Effects that people saved: types that lights, scenes and presets use like any
other."""

import gc
import weakref
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from aiohttp.test_utils import TestClient, TestServer

from ledfx import saved_effects
from ledfx.api.config import ConfigEndpoint
from ledfx.api.virtual_effects import EffectsEndpoint
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import (
    EffectDefinition,
    EffectEntry,
    Preset,
    Scene,
    SceneVirtual,
)
from ledfx.effect_builder.description import Description, read_description
from ledfx.effect_builder.saved_type import EffectChange, SavedEffect, become
from ledfx.effects import Effect
from ledfx.errors import Conflict, InUse, Invalid, NotFound, SafeMode
from ledfx.events import Resource, ResourceChangedEvent
from ledfx.ids import IdKind, is_id
from ledfx.log_records import Named
from ledfx.saved_effects import SavedEffects
from ledfx.scenes import SceneManager
from ledfx.virtuals import Virtual
from tests.test_utilities.virtuals_core import (
    cfg,
    enter_safe_mode,
    reload_virtual,
    running_core,
)
from tests.v1_golden.harness import build_app

Json = dict[str, object]
STRIP = VirtualId("dj bird")
MATRIX = VirtualId("matrix")


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for ledfx in running_core(monkeypatch):
        ledfx.scenes = SceneManager(ledfx)
        for virtual in ledfx.virtuals.values():
            cuts = virtual.config.model_copy(update={"transition_time": 0})
            virtual.replace_config(cuts)
        yield ledfx


@pytest.fixture
def strip(core: MagicMock) -> Virtual:
    return core.virtuals.get_or_raise(STRIP)


def _document(color: str = "#ff0000", *dials: str) -> Json:
    return {
        "version": 1,
        "nodes": [{"id": "a", "type": "solid", "params": {"color": color}}],
        "output": "a",
        "dials": [{"id": dial, "node": "a", "param": dial} for dial in dials],
    }


def _solid(color: str = "#ff0000", *dials: str) -> Description:
    return read_description(_document(color, *dials))


def _save(core: MagicMock, name: str = "Mine", *dials: str) -> str:
    return core.saved_effects.create(name, _solid("#ff0000", *dials)).id


def _color(virtual: Virtual) -> list[float]:
    """Of the first pixel in the light's next frame."""
    with virtual.lock:
        frame = virtual.assemble_frame()
    assert frame is not None
    return frame[0].tolist()


def _effect(virtual: Virtual) -> Effect:
    effect = virtual.active_effect
    assert isinstance(effect, Effect)
    return effect


def _add_scene(core: MagicMock, name: str, **entry: object) -> str:
    virtuals = {STRIP: SceneVirtual.model_validate(entry)}
    return core.scenes.create(Scene(name=name, virtuals=virtuals))


# ---- saving ----------------------------------------------------------------


def test_a_saved_effect_is_a_type_beside_the_built_in_ones(core: MagicMock) -> None:
    before = core.effects.types()
    effect_id = _save(core, "Mine")
    assert is_id(IdKind.SAVED_EFFECT, effect_id)
    assert core.effects.knows(effect_id)
    assert core.effects.get_class(effect_id).NAME == "Mine"
    assert core.effects.types() == before
    assert effect_id not in core.effects.classes()
    stored = core.config.effect_definitions[effect_id]
    assert (stored.name, stored.definition) == ("Mine", _document())
    core.config_store.request_save.assert_called()


def test_the_other_types_are_known_as_before(core: MagicMock) -> None:
    assert core.effects.knows("rainbow")
    assert not core.effects.knows("eff_0000000000")
    with pytest.raises(KeyError):
        core.effects.get_class("eff_0000000000")


@pytest.mark.parametrize(
    "name", ["mine", " MINE ", "SINGLE_COLOR", "single color", "back"]
)
def test_a_name_must_be_free(core: MagicMock, name: str) -> None:
    """Also of the built-in effects, by their names and by their types, and of
    "back" in Home Assistant's lists."""
    _save(core, "Mine")
    with pytest.raises(Conflict):
        _save(core, name)


def test_a_name_may_not_be_blank(core: MagicMock) -> None:
    with pytest.raises(Invalid):
        _save(core, " ")


def test_safe_mode_changes_nothing(core: MagicMock) -> None:
    effect_id = _save(core)
    enter_safe_mode(core)
    with pytest.raises(SafeMode):
        _save(core, "Other")
    with pytest.raises(SafeMode):
        core.saved_effects.update(effect_id, name="Other")
    with pytest.raises(SafeMode):
        core.saved_effects.delete(effect_id)
    assert [entry.name for entry in core.saved_effects.entries()] == ["Mine"]


# ---- on a light ------------------------------------------------------------


def test_a_light_runs_it_and_keeps_it_over_a_restart(
    core: MagicMock, strip: Virtual
) -> None:
    effect_id = _save(core, "Mine", "color")
    core.virtuals.set_effect(STRIP, effect_id, cfg({"color": "#0000ff"}))
    assert _color(strip) == [0, 0, 255]
    assert strip.entry is not None
    assert strip.entry.effect is not None
    assert strip.entry.effect.type == effect_id

    core.saved_effects = SavedEffects(core)
    assert _color(reload_virtual(core, STRIP)) == [0, 0, 255]


def test_a_new_color_does_not_start_it_again(core: MagicMock, strip: Virtual) -> None:
    effect_id = _save(core, "Mine", "color")
    core.virtuals.set_effect(STRIP, effect_id, cfg({}))
    effect = _effect(strip)
    core.virtuals.patch_effect(STRIP, cfg({"color": "#00ff00"}))
    assert strip.active_effect is effect
    assert _color(strip) == [0, 255, 0]


def test_a_change_shows_on_every_light_at_once(core: MagicMock) -> None:
    effect_id = _save(core)
    lights = [core.virtuals.get_or_raise(virtual_id) for virtual_id in (STRIP, MATRIX)]
    for light in lights:
        core.virtuals.set_effect(VirtualId(light.id), effect_id, cfg({}))
    effects = [_effect(light) for light in lights]
    core.saved_effects.update(effect_id, description=_solid("#00ff00"))
    assert [_color(light) for light in lights] == [[0, 255, 0]] * 2
    assert [light.active_effect for light in lights] == effects


def test_a_new_name_is_the_effects_too(core: MagicMock, strip: Virtual) -> None:
    effect_id = _save(core)
    core.virtuals.set_effect(STRIP, effect_id, cfg({}))
    assert core.saved_effects.update(effect_id, name="mine").entry.name == "mine"
    assert _effect(strip).name == "mine"
    assert isinstance(_effect(strip).name, Named)  # somebody's own words, for the log


def test_a_stored_dial_that_no_longer_fits_takes_its_default(
    core: MagicMock, strip: Virtual
) -> None:
    effect_id = _save(core, "Mine", "color")
    core.virtuals.set_effect(STRIP, effect_id, cfg({"color": "#0000ff"}))
    core.virtuals.clear_effect(STRIP)
    changed = _document("#ff0000")
    changed["dials"] = [{"id": "color", "node": "a", "param": "brightness"}]
    core.saved_effects.update(effect_id, description=read_description(changed))
    core.virtuals.set_effect(STRIP, effect_id, None)
    assert _color(strip) == [255, 0, 0]


def test_a_palette_color_in_it_is_in_use_and_redraws(
    core: MagicMock, strip: Virtual
) -> None:
    colors = core.palette.colors
    teal = colors.create("Teal one", "#008080").id
    effect_id = core.saved_effects.create("Mine", _solid(teal)).id
    core.virtuals.set_effect(STRIP, effect_id, cfg({}))
    assert _color(strip) == [0, 128, 128]
    colors.update(teal, value="#0000ff")
    assert _color(strip) == [0, 0, 255]
    with pytest.raises(InUse) as refused:
        colors.delete(teal)
    assert refused.value.holder_id == effect_id


@pytest.mark.parametrize(
    ("palette", "node_type", "setting", "value"),
    [
        ("colors", "solid", "color", "#ff0000"),
        (
            "gradients",
            "gradient",
            "gradient",
            "linear-gradient(90deg, #ff0000 0%, #0000ff 100%)",
        ),
    ],
)
async def test_a_node_that_is_not_drawn_keeps_a_deleted_color(
    core: MagicMock, palette: str, node_type: str, setting: str, value: str
) -> None:
    """Else the definition would be refused when it is sent back."""
    entries = getattr(core.palette, palette)
    entry = entries.create("Mine", value)

    def document(used: str) -> Json:
        drawn = {"id": "a", "type": "solid", "params": {"color": "#ff0000"}}
        spare = {"id": "b", "type": node_type, "params": {setting: used}}
        return {"version": 1, "nodes": [drawn, spare], "output": "a"}

    description = read_description(document(entry.id))
    effect_id = core.saved_effects.create("Mine", description).id
    draft = await core.drafts.create(description, duration_s=60)
    entries.delete(entry.id)
    assert core.saved_effects.get_or_raise(effect_id).document == document(value)
    assert draft.description.document == document(value)
    core.drafts.end(draft.id)


async def test_a_text_that_reads_like_the_id_of_a_color_is_only_a_text(
    core: MagicMock,
) -> None:
    color = core.palette.colors.create("Mine", "#ff0000")
    text = {"id": "a", "type": "text", "params": {"text": color.id}}
    spare = {"id": "b", "type": "text", "params": {"text": color.id}}
    document: Json = {"version": 1, "nodes": [text, spare], "output": "a"}
    description = read_description(document)
    effect_id = core.saved_effects.create("Mine", description).id
    draft = await core.drafts.create(description, duration_s=60)
    core.palette.colors.delete(color.id)
    assert core.saved_effects.get_or_raise(effect_id).document == document
    assert draft.description.document == document
    core.drafts.end(draft.id)


# ---- presets and scenes ----------------------------------------------------


def test_presets_of_its_own(core: MagicMock, strip: Virtual) -> None:
    effect_id = _save(core, "Mine", "color")
    preset_id = core.presets.create(effect_id, "Blue", {"color": "#0000ff"})
    listed = core.presets.presets_of(effect_id)
    assert [preset.name for preset in listed] == ["reset", "Blue"]
    core.presets.apply(STRIP, effect_id, preset_id)
    assert _color(strip) == [0, 0, 255]
    core.presets.apply(STRIP, effect_id, "reset")
    assert _color(strip) == [255, 0, 0]


def test_a_scene_starts_it_and_shows_a_later_change(
    core: MagicMock, strip: Virtual
) -> None:
    effect_id = _save(core)
    scene_id = _add_scene(core, "Party", type=effect_id, config={}, action="activate")
    core.saved_effects.update(effect_id, description=_solid("#00ff00"))
    core.scenes.activate(scene_id)
    assert _color(strip) == [0, 255, 0]
    assert core.scenes.is_active(scene_id)


@pytest.mark.parametrize(
    "dials",
    [[{"id": "color", "node": "a", "param": "brightness"}], []],
    ids=["another setting", "gone"],
)
def test_a_scene_with_a_dial_that_no_longer_fits_is_still_the_one_shown(
    core: MagicMock, strip: Virtual, dials: list[Json]
) -> None:
    effect_id = _save(core, "Mine", "color")
    stored: Json = {"color": "#0000ff"}
    scene_id = _add_scene(
        core, "Party", type=effect_id, config=stored, action="activate"
    )
    changed = _document("#ff0000")
    changed["dials"] = dials
    core.saved_effects.update(effect_id, description=read_description(changed))
    core.scenes.activate(scene_id)
    assert _color(strip) == [255, 0, 0]
    assert core.scenes.is_active(scene_id)


# ---- deleting --------------------------------------------------------------


def test_one_that_a_light_or_a_scene_uses_stays(
    core: MagicMock, strip: Virtual
) -> None:
    effect_id = _save(core)
    core.virtuals.set_effect(STRIP, effect_id, cfg({}))
    _add_scene(core, "Party", type=effect_id, config={}, action="activate")
    with pytest.raises(InUse) as refused:
        core.saved_effects.delete(effect_id)
    assert refused.value.message is not None
    assert refused.value.message.values["users"] == '"dj bird", "Party"'
    assert (refused.value.kind, refused.value.holder_id) == ("virtual", STRIP)
    assert core.effects.knows(effect_id)


def test_one_that_comes_back_after_a_temporary_effect_stays(core: MagicMock) -> None:
    effect_id = _save(core)
    core.virtuals.set_effect(STRIP, effect_id, cfg({}), store=False)
    core.virtuals.set_effect(STRIP, "rainbow", cfg({}), fallback=60)
    with pytest.raises(InUse) as refused:
        core.saved_effects.delete(effect_id)
    assert refused.value.holder_id == STRIP


def test_one_that_a_light_only_has_stored_stays(core: MagicMock) -> None:
    """Another effect runs unstored in its place, until the next start."""
    effect_id = _save(core)
    core.virtuals.set_effect(STRIP, effect_id, cfg({}))
    core.virtuals.set_effect(STRIP, "rainbow", cfg({}), store=False)
    with pytest.raises(InUse) as refused:
        core.saved_effects.delete(effect_id)
    assert refused.value.holder_id == STRIP


def test_a_scene_that_leaves_the_light_alone_does_not_use_it(core: MagicMock) -> None:
    effect_id = _save(core)
    _add_scene(core, "Quiet", type=effect_id, config={}, action="ignore")
    core.saved_effects.delete(effect_id)


def test_deleting_takes_its_presets_and_its_place_in_the_history(
    core: MagicMock, strip: Virtual
) -> None:
    effect_id = _save(core)
    core.presets.create(effect_id, "Blue", {})
    core.virtuals.set_effect(STRIP, effect_id, cfg({}))
    core.virtuals.clear_effect(STRIP)
    assert strip.entry is not None
    assert strip.entry.last_effect == effect_id

    core.saved_effects.delete(effect_id)
    assert not core.effects.knows(effect_id)
    assert effect_id not in core.config.effect_definitions
    assert effect_id not in core.config.user_presets
    assert effect_id not in strip.entry.effects
    assert strip.entry.last_effect is None
    with pytest.raises(NotFound):
        core.saved_effects.get_or_raise(effect_id)
    with pytest.raises(NotFound):
        core.saved_effects.delete(effect_id)


def test_each_change_is_told(core: MagicMock) -> None:
    told: list[tuple[str, str | None, str]] = []

    def hear(event: object) -> None:
        if isinstance(event, ResourceChangedEvent):
            told.append((event.resource, event.id, event.change))

    core.events.fire_event.side_effect = hear
    effect_id = _save(core)
    core.saved_effects.update(effect_id, name="Other")
    core.saved_effects.update(effect_id, name="Other")
    core.saved_effects.delete(effect_id)
    assert told == [
        (resource, resource_id, change)
        for change in ("changed", "changed", "removed")
        for resource, resource_id in (
            (Resource.EFFECT, effect_id),
            (Resource.SCHEMA, f"effect/{effect_id}"),
        )
    ]


def test_one_that_cannot_be_made_is_not_stored(
    core: MagicMock, strip: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    effect_id = _save(core)
    core.virtuals.set_effect(STRIP, effect_id, cfg({}))
    core.config_store.request_save.reset_mock()
    monkeypatch.setattr(saved_effects, "become", MagicMock(side_effect=TypeError))
    with pytest.raises(TypeError):
        _save(core, "Second")
    with pytest.raises(TypeError):
        core.saved_effects.update(effect_id, description=_solid("#0000ff"))
    stored = core.config.effect_definitions
    assert list(stored) == [effect_id]
    assert stored[effect_id].definition == _document()
    assert list(core.effects.saved_types()) == [effect_id]
    core.config_store.request_save.assert_not_called()
    assert _color(strip) == [255, 0, 0]


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize(
    "name",
    ["self", "cls", "class", "config", "name", "type", "values", "model_dump_speed"],
)
def test_a_dial_can_have_any_other_name(
    core: MagicMock, strip: Virtual, name: str
) -> None:
    document = _document()
    document["dials"] = [{"id": name, "node": "a", "param": "brightness"}]
    effect_id = core.saved_effects.create("Mine", read_description(document)).id
    core.virtuals.set_effect(STRIP, effect_id, cfg({name: 0.0}))
    assert _color(strip) == [0, 0, 0]
    _effect(strip).update_config({name: 1.0})
    assert _color(strip) == [255, 0, 0]
    turned = _effect(strip).stored_config.with_values(**{name: 0.0})
    assert turned.as_dict()[name] == 0.0


def test_the_versions_before_a_change_do_not_stay_in_memory(
    core: MagicMock, strip: Virtual
) -> None:
    """People change an effect many times while they build it."""
    effect_id = _save(core, "Mine", "color")
    core.virtuals.set_effect(STRIP, effect_id, cfg({"color": "#00ff00"}))
    before = weakref.ref(core.effects.get_class(effect_id).config_model())
    core.saved_effects.update(effect_id, description=_solid("#0000ff", "color"))
    gc.collect()
    assert before() is None


# ---- what an old or a newer LedFx stored -----------------------------------


NEWER: Json = {"version": 99, "nodes": [], "output": None}


def test_one_from_a_newer_ledfx_is_kept_and_runs_nothing(
    core: MagicMock, strip: Virtual
) -> None:
    effect_id = "eff_0000000001"
    core.config.effect_definitions[effect_id] = EffectDefinition(
        name="Newer", definition=NEWER
    )
    core.config.user_presets[effect_id] = {"blue": Preset(name="Blue")}
    core.saved_effects = SavedEffects(core)
    entry = core.saved_effects.get_or_raise(effect_id)
    assert entry.document == NEWER
    assert [problem.kind for problem in entry.problems] == ["effect_too_new"]
    assert not core.effects.knows(effect_id)
    with pytest.raises(Invalid):
        core.virtuals.set_effect(STRIP, effect_id, cfg({}))

    core.saved_effects.update(effect_id, name="Still newer")
    assert core.config.effect_definitions[effect_id].definition == NEWER
    core.saved_effects.update(effect_id, description=_solid())
    assert core.saved_effects.get_or_raise(effect_id).problems == ()
    core.virtuals.set_effect(STRIP, effect_id, cfg({}))
    assert _color(strip) == [255, 0, 0]


def _start_with(core: MagicMock, stored: dict[str, EffectDefinition]) -> None:
    core.config.effect_definitions = stored
    core.saved_effects = SavedEffects(core)


def test_a_hand_can_have_put_a_wrong_dial_in_the_config(
    core: MagicMock, strip: Virtual
) -> None:
    wrong = _document()
    wrong["dials"] = [{"id": "model_config", "node": "a", "param": "color"}]
    stored = {
        "eff_0000000001": EffectDefinition(name="Wrong", definition=wrong),
        "eff_0000000002": EffectDefinition(name="Good", definition=_document()),
    }
    _start_with(core, stored)
    [bad, good] = core.saved_effects.entries()
    assert [problem.loc for problem in bad.problems] == [("dials", 0, "id")]
    assert good.problems == ()
    core.virtuals.set_effect(STRIP, good.id, cfg({}))
    assert _color(strip) == [255, 0, 0]


def test_a_stored_dial_that_forms_hide_now_is_left_out(
    core: MagicMock, strip: Virtual, caplog: pytest.LogCaptureFixture
) -> None:
    """The rest of the effect runs, and what is stored can be saved again."""
    shown = {"type": "noise2d", "config": {"blur": 3}}
    inside = {"node": "a", "param": "effect"}
    bright = {**inside, "id": "bright", "setting": "brightness"}
    stored: Json = {
        "version": 1,
        "nodes": [{"id": "a", "type": "effect", "params": {"effect": shown}}],
        "output": "a",
        "dials": [{**inside, "id": "soft", "setting": "blur"}, bright],
    }
    effect_id = "eff_0000000001"
    _start_with(core, {effect_id: EffectDefinition(name="Clouds", definition=stored)})
    [entry] = core.saved_effects.entries()
    assert entry.problems == ()
    assert entry.document == {**stored, "dials": [bright]}
    assert "soft" in caplog.text
    core.virtuals.set_effect(STRIP, effect_id, cfg({"soft": 5, "bright": 0.5}))
    assert strip.active_effect is not None
    config = strip.active_effect.stored_config.as_dict()
    assert config["bright"] == 0.5
    assert "soft" not in config


def test_one_effect_that_cannot_be_made_does_not_stop_ledfx(
    core: MagicMock,
    strip: Virtual,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def become_or_fail(
        saved_type: type[SavedEffect], name: str, description: Description
    ) -> EffectChange:
        if name == "Wrong":
            raise TypeError("no such thing")
        return become(saved_type, name, description)

    monkeypatch.setattr(saved_effects, "become", become_or_fail)
    stored = {
        "eff_0000000001": EffectDefinition(name="Wrong", definition=_document()),
        "eff_0000000002": EffectDefinition(name="Good", definition=_document()),
    }
    _start_with(core, stored)
    [bad, good] = core.saved_effects.entries()
    assert [problem.kind for problem in bad.problems] == ["effect_not_usable"]
    assert "no such thing" in caplog.text
    assert "Wrong" in caplog.text
    assert not core.effects.knows(bad.id)
    core.virtuals.set_effect(STRIP, good.id, cfg({}))
    assert _color(strip) == [255, 0, 0]


def test_a_hand_cannot_put_one_in_the_place_of_a_built_in_effect(
    core: MagicMock,
) -> None:
    rainbow = core.effects.get_class("rainbow")
    _start_with(core, {"rainbow": EffectDefinition(name="Me", definition=_document())})
    assert core.effects.get_class("rainbow") is rainbow
    [entry] = core.saved_effects.entries()
    assert [problem.kind for problem in entry.problems] == ["effect_id_not_valid"]


def test_a_light_whose_effect_is_gone_starts_without_one(
    core: MagicMock, strip: Virtual
) -> None:
    assert strip.entry is not None
    strip.entry.effect = EffectEntry(type="eff_0000000009", config={"width": 1})
    reloaded = reload_virtual(core, STRIP)
    assert reloaded.active_effect is None
    assert reloaded.entry is not None
    assert reloaded.entry.effect is not None
    assert reloaded.entry.effect.config == {"width": 1}


def test_the_effects_of_two_cores_stay_apart(core: MagicMock) -> None:
    effect_id = _save(core)
    assert issubclass(core.effects.get_class(effect_id), SavedEffect)
    assert effect_id not in Effect.registry()


# ---- in API v1 -------------------------------------------------------------


async def _v1(
    core: MagicMock, method: str, path: str, body: Json | None = None
) -> Json:
    app = build_app(core, (ConfigEndpoint, EffectsEndpoint))
    async with TestClient(TestServer(app)) as client:
        response = await client.request(method, path, json=body)
        return await response.json()


async def test_v1s_config_names_saved_effects_only_when_there_are_some(
    core: MagicMock,
) -> None:
    assert "effect_definitions" not in await _v1(core, "GET", "/api/config")
    effect_id = _save(core)
    exported = await _v1(core, "GET", "/api/config")
    assert exported["effect_definitions"] == {
        effect_id: {"name": "Mine", "definition": _document()}
    }


async def test_v1_changes_the_settings_of_one_that_runs(
    core: MagicMock, strip: Virtual
) -> None:
    effect_id = _save(core, "Mine", "color")
    core.virtuals.set_effect(STRIP, effect_id, cfg({}))
    path = f"/api/virtuals/{STRIP}/effects"
    change: Json = {"type": effect_id, "config": {"color": "#0000ff"}}
    answer = await _v1(core, "PUT", path, change)
    assert answer["status"] == "success"
    assert _color(strip) == [0, 0, 255]
    shown = (await _v1(core, "GET", path))["effect"]
    assert isinstance(shown, dict)
    assert (shown["type"], shown["name"]) == (effect_id, "Mine")
    assert shown["config"]["color"] == "#0000ff"
