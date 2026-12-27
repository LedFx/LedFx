"""The parts of a Blender are kept with it, wherever LedFx keeps an effect."""

import copy
from collections.abc import Callable, Iterator, Mapping
from unittest.mock import MagicMock

import pytest

from ledfx.api.scenes import ScenesEndpoint
from ledfx.api.virtual_effects import EffectsEndpoint
from ledfx.api.virtual_presets import VirtualPresetsEndpoint
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import (
    EffectEntry,
    EffectPart,
    GlobalEffectUpdate,
    Scene,
    SceneVirtual,
    VirtualEntry,
)
from ledfx.effect_builder.description import Description, read_description
from ledfx.effects import Effect
from ledfx.effects.blender import Blender
from ledfx.errors import Conflict, InUse, Invalid
from ledfx.events import EffectUpdatedEvent
from ledfx.scenes import SceneManager
from ledfx.temporary_effects import PreviousEffect
from tests.test_utilities.v1_requests import call_v1
from tests.test_utilities.virtuals_core import (
    cfg,
    reload_virtual,
    running_core,
    temporary_effects_of,
)

MATRIX, BIRD, MIRROR = VirtualId("matrix"), VirtualId("dj bird"), VirtualId("mirror")

PARTS = {
    "mask": EffectPart(type="texter2d", config={"text": "Hi"}),
    "foreground": EffectPart(type="gradient", config={"speed": 3.0}),
    "background": EffectPart(type="single_color", config={"color": "#0000ff"}),
}


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in running_core(monkeypatch):
        core.scenes = SceneManager(core)
        yield core


def start(
    ledfx: MagicMock,
    virtual_id: VirtualId = MATRIX,
    parts: Mapping[str, EffectPart] | None = PARTS,
    **settings: object,
) -> Blender:
    ledfx.virtuals.set_effect(virtual_id, "blender", cfg(settings), parts=parts)
    return blender_on(ledfx, virtual_id)


def blender_on(ledfx: MagicMock, virtual_id: VirtualId = MATRIX) -> Blender:
    blender = ledfx.virtuals.get_or_raise(virtual_id).active_effect
    assert isinstance(blender, Blender)
    return blender


def entry_of(ledfx: MagicMock, virtual_id: VirtualId = MATRIX) -> VirtualEntry:
    entry = ledfx.virtuals.get_or_raise(virtual_id).entry
    assert isinstance(entry, VirtualEntry)
    return entry


def types(parts: Mapping[str, Effect | EffectPart]) -> dict[str, str]:
    return {name: part.type for name, part in parts.items()}


ALL_THREE = types(PARTS)


def stored_effect(ledfx: MagicMock, virtual_id: VirtualId = MATRIX) -> EffectEntry:
    effect = entry_of(ledfx, virtual_id).effect
    assert effect is not None
    return effect


# ---- the light


def test_a_blender_starts_with_its_parts_and_stores_them(ledfx: MagicMock) -> None:
    blender = start(ledfx)
    assert types(blender.parts) == ALL_THREE
    assert all(part.is_active for part in blender.parts.values())
    for stored in (stored_effect(ledfx), entry_of(ledfx).effects["blender"]):
        assert types(stored.parts) == ALL_THREE
        assert stored.parts["mask"].config["text"] == "Hi"


def test_an_effect_without_parts_is_stored_as_before(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    dump = entry_of(ledfx, BIRD).model_dump()
    assert dump["effect"].keys() == {"type", "config"}
    assert dump["effects"]["rainbow"].keys() == {"type", "config"}


def test_a_restart_brings_the_parts_back(ledfx: MagicMock) -> None:
    start(ledfx)
    reload_virtual(ledfx, MATRIX)
    assert types(blender_on(ledfx).parts) == ALL_THREE
    assert blender_on(ledfx).parts["foreground"].config.as_dict()["speed"] == 3.0


def test_a_start_mends_parts_or_leaves_them_out(ledfx: MagicMock) -> None:
    start(ledfx)
    stored = stored_effect(ledfx)
    stored.parts["mask"].config["text"] = "Hi"
    stored.parts["foreground"].config["speed"] = "very"
    stored.parts["background"].type = "of_a_plugin_that_is_gone"

    reload_virtual(ledfx, MATRIX)

    parts = blender_on(ledfx).parts
    assert types(parts) == {"mask": "texter2d", "foreground": "gradient"}
    assert parts["foreground"].config.as_dict()["speed"] == 1.0
    (path, value, _), *_ = [
        call.args for call in ledfx.config_store.quarantine.call_args_list
    ]
    assert path == "virtuals.matrix.effect.parts.foreground.config.speed"
    assert value == "very"
    # Nothing was changed by a person: the config keeps the one that is gone.
    assert set(stored_effect(ledfx).parts) == set(PARTS)


@pytest.fixture
def gone(ledfx: MagicMock) -> EffectPart:
    """The background of the Blender on matrix, whose effect LedFx doesn't know."""
    part = EffectPart(type="of_a_plugin_that_is_gone", config={"depth": 3})
    start(ledfx)
    for stored in (stored_effect(ledfx), entry_of(ledfx).effects["blender"]):
        stored.parts["background"] = part.model_copy(deep=True)
    reload_virtual(ledfx, MATRIX)
    return part


def _change_a_setting(ledfx: MagicMock) -> None:
    ledfx.virtuals.patch_effect(MATRIX, cfg({"mask_cutoff": 0.5}))


def _color_all_lights(ledfx: MagicMock) -> None:
    ledfx.virtuals.apply_global_config(GlobalEffectUpdate(brightness=0.5))


def _start_it_again(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(MATRIX, "blender", cfg({}))


@pytest.mark.parametrize(
    "change", [_change_a_setting, _color_all_lights, _start_it_again]
)
def test_a_part_that_is_gone_stays_stored(
    ledfx: MagicMock, gone: EffectPart, change: Callable[[MagicMock], None]
) -> None:
    """Its settings are nowhere else, and its effect may come back."""
    change(ledfx)
    assert set(blender_on(ledfx).parts) == {"mask", "foreground"}
    for stored in (stored_effect(ledfx), entry_of(ledfx).effects["blender"]):
        assert set(stored.parts) == set(PARTS)
        assert stored.parts["background"] == gone


TWO = {name: PARTS[name] for name in ("mask", "foreground")}


def _start_with(
    parts: Mapping[str, EffectPart], fallback: float | None = None
) -> Callable[[MagicMock], None]:
    return lambda ledfx: ledfx.virtuals.set_effect(
        MATRIX, "blender", cfg({}), parts=parts, fallback=fallback
    )


def _copy_here(ledfx: MagicMock) -> None:
    start(ledfx, BIRD, TWO)
    ledfx.virtuals.copy_effect(BIRD, [MATRIX])


def _apply_a_preset(ledfx: MagicMock) -> None:
    preset_id = ledfx.presets.create("blender", "Two", {}, parts=TWO)
    ledfx.presets.apply(MATRIX, "blender", preset_id)


def _start_a_scene(ledfx: MagicMock) -> None:
    scene_id = add_scene(ledfx, type="blender", config={}, parts=TWO)
    assert ledfx.scenes.start(scene_id) == {}


def _start_everywhere(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect_all("blender", cfg({}), parts=TWO)


def _take_it_away(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_part(MATRIX, "background", None)


CHOICES = [
    pytest.param(_start_with(PARTS), ALL_THREE, id="three"),
    pytest.param(_start_with(TWO), types(TWO), id="two"),
    pytest.param(_start_with({}), {}, id="none"),
    pytest.param(_copy_here, types(TWO), id="a copy"),
    pytest.param(_apply_a_preset, types(TWO), id="a preset"),
    pytest.param(_start_a_scene, types(TWO), id="a scene"),
    pytest.param(_take_it_away, types(TWO), id="taken away"),
    pytest.param(_start_everywhere, types(TWO), id="on all lights"),
]


@pytest.mark.parametrize(("choose", "chosen"), CHOICES)
def test_a_part_that_is_gone_makes_way_for_a_choice(
    ledfx: MagicMock,
    gone: EffectPart,
    choose: Callable[[MagicMock], None],
    chosen: dict[str, str],
) -> None:
    """Also for the choice to have nothing there: it is not to come back one day."""
    choose(ledfx)
    _change_a_setting(ledfx)
    for stored in (stored_effect(ledfx), entry_of(ledfx).effects["blender"]):
        assert types(stored.parts) == chosen


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["PUT", "POST"])
async def test_v1_leaves_a_part_that_is_gone(
    ledfx: MagicMock, gone: EffectPart, method: str
) -> None:
    """It can't show the part, so its clients choose nothing by leaving that out."""
    effects = EffectsEndpoint(ledfx)
    _, shown = await call_v1(effects, "GET", virtual_id=MATRIX)
    config = {**shown["effect"]["config"], "invert_mask": True}
    body = {"type": "blender", "config": config}
    _, answer = await call_v1(effects, method, body, virtual_id=MATRIX)
    assert answer["status"] == "success"
    assert stored_effect(ledfx).config["invert_mask"] is True
    assert stored_effect(ledfx).parts["background"] == gone


def test_a_temporary_choice_leaves_a_part_that_is_gone(
    ledfx: MagicMock, gone: EffectPart
) -> None:
    _start_with(TWO, fallback=60)(ledfx)
    _change_a_setting(ledfx)
    temporary_effects_of(ledfx).end(ledfx.virtuals.get_or_raise(MATRIX))
    _change_a_setting(ledfx)
    assert stored_effect(ledfx).parts["background"] == gone


def test_a_part_that_was_mended_and_taken_away_stays_away(ledfx: MagicMock) -> None:
    """The wrong value is still stored then, if it could not be noted."""
    start(ledfx)
    ledfx.config_store.quarantine_failed = True
    for stored in (stored_effect(ledfx), entry_of(ledfx).effects["blender"]):
        stored.parts["background"].config["color"] = 7
    reload_virtual(ledfx, MATRIX)
    assert types(blender_on(ledfx).parts) == ALL_THREE
    _start_with(TWO)(ledfx)
    reload_virtual(ledfx, MATRIX)
    assert types(blender_on(ledfx).parts) == types(TWO)


def test_a_part_starts_mended_also_when_that_cant_be_noted(ledfx: MagicMock) -> None:
    """Then the config keeps the wrong value, as with the settings of an effect."""
    start(ledfx)
    ledfx.config_store.quarantine_failed = True
    stored_effect(ledfx).parts["foreground"].config["speed"] = "very"

    reload_virtual(ledfx, MATRIX)

    assert types(blender_on(ledfx).parts) == ALL_THREE
    foreground = blender_on(ledfx).parts["foreground"]
    assert foreground.config.as_dict()["speed"] == 1.0
    assert stored_effect(ledfx).parts["foreground"].config["speed"] == "very"


def test_whoever_knows_no_parts_leaves_them_alone(ledfx: MagicMock) -> None:
    """API v1, and all else that starts an effect by its type and settings."""
    start(ledfx)
    ledfx.virtuals.set_effect(MATRIX, "blender", cfg({"invert_mask": True}))
    assert types(blender_on(ledfx).parts) == ALL_THREE

    ledfx.virtuals.set_effect(MATRIX, "rainbow", cfg({}))
    ledfx.virtuals.set_effect(MATRIX, "blender", None)
    assert types(blender_on(ledfx).parts) == ALL_THREE
    assert blender_on(ledfx).config.as_dict()["invert_mask"] is True

    ledfx.virtuals.set_effect(MATRIX, "rainbow", cfg({}))
    ledfx.virtuals.set_effect(MATRIX, "blender", cfg({}))
    assert types(blender_on(ledfx).parts) == ALL_THREE

    ledfx.virtuals.set_effect_all("blender", None, [MATRIX, BIRD])
    assert types(blender_on(ledfx).parts) == ALL_THREE
    assert blender_on(ledfx, BIRD).parts == {}


def test_a_light_that_is_switched_on_again_has_them(ledfx: MagicMock) -> None:
    start(ledfx)
    ledfx.virtuals.clear_effect(MATRIX)
    ledfx.virtuals.set_active(MATRIX, True)
    assert types(blender_on(ledfx).parts) == ALL_THREE
    assert types(entry_of(ledfx).effects["blender"].parts) == ALL_THREE


def test_parts_do_not_pile_up(ledfx: MagicMock) -> None:
    for _ in range(5):
        start(ledfx)
    # That which runs, and the one it takes the place of in a transition.
    assert [effect.type for effect in ledfx.effects.values()] == ["blender"] * 2


def test_parts_that_are_named_replace_all(ledfx: MagicMock) -> None:
    start(ledfx)
    start(ledfx, parts={"mask": EffectPart(type="fire")})
    assert types(blender_on(ledfx).parts) == {"mask": "fire"}
    start(ledfx, parts={})
    assert blender_on(ledfx).parts == {}
    assert stored_effect(ledfx).parts == {}


@pytest.mark.parametrize(
    ("effect_type", "parts", "loc"),
    [
        ("rainbow", {"mask": EffectPart(type="fire")}, ("mask",)),
        ("blender", {"sky": EffectPart(type="fire")}, ("sky",)),
        ("blender", {"mask": EffectPart(type="nothing")}, ("mask", "type")),
        ("blender", {"mask": EffectPart(type="blender")}, ("mask", "type")),
        (
            "blender",
            {"mask": EffectPart(type="fire", config={"speed": "x"})},
            ("mask", "config", "speed"),
        ),
    ],
)
def test_parts_that_do_not_fit_are_refused_and_nothing_starts(
    ledfx: MagicMock,
    effect_type: str,
    parts: dict[str, EffectPart],
    loc: tuple[str, ...],
) -> None:
    ledfx.virtuals.set_effect(MATRIX, "rainbow", cfg({}))
    running = ledfx.virtuals.get(MATRIX).active_effect
    with pytest.raises(Invalid) as refused:
        ledfx.virtuals.set_effect(MATRIX, effect_type, cfg({}), parts=parts)
    assert refused.value.loc == ("body", "parts", *loc)
    assert ledfx.virtuals.get(MATRIX).active_effect is running


def test_changes_of_the_blender_keep_its_parts(ledfx: MagicMock) -> None:
    blender = start(ledfx)
    before = dict(blender.parts)
    ledfx.virtuals.patch_effect(MATRIX, cfg({"invert_mask": True}))
    assert blender_on(ledfx).parts == before
    assert types(stored_effect(ledfx).parts) == ALL_THREE
    ledfx.virtuals.reset_effect(MATRIX)
    assert blender_on(ledfx).config.as_dict()["invert_mask"] is False
    assert types(blender_on(ledfx).parts) == ALL_THREE


def test_a_copy_and_a_duplicate_have_the_parts(ledfx: MagicMock) -> None:
    start(ledfx)
    assert ledfx.virtuals.copy_effect(MATRIX, [BIRD]) == {}
    assert types(blender_on(ledfx, BIRD).parts) == ALL_THREE
    assert blender_on(ledfx, BIRD).parts["mask"] is not blender_on(ledfx).parts["mask"]

    copied = ledfx.virtuals.duplicate(MATRIX, "Second")
    assert types(stored_effect(ledfx, copied.id).parts) == ALL_THREE
    stored_effect(ledfx, copied.id).parts["mask"].config["text"] = "Other"
    assert stored_effect(ledfx).parts["mask"].config["text"] == "Hi"


def test_a_temporary_effect_brings_the_parts_back(ledfx: MagicMock) -> None:
    start(ledfx)
    ledfx.virtuals.set_effect(MATRIX, "rainbow", cfg({}), fallback=5)
    ledfx.virtuals.fire_fallback(MATRIX)
    assert types(blender_on(ledfx).parts) == ALL_THREE
    assert types(stored_effect(ledfx).parts) == ALL_THREE


# ---- a light, a color or a saved effect that they use


@pytest.mark.parametrize("temporary", [False, True])
def test_a_deleted_light_is_forgotten_by_a_part(
    ledfx: MagicMock, temporary: bool
) -> None:
    """Radial shows another light, also as a part."""
    radial = EffectPart(type="radial", config={"source_virtual": MIRROR})
    start(ledfx, parts={"foreground": radial})
    if temporary:
        ledfx.virtuals.set_effect(MATRIX, "rainbow", cfg({}), fallback=5)
    removal = ledfx.virtuals.plan_removal(MIRROR)
    assert ledfx.virtuals.references_to(removal).virtual_ids == [MATRIX]

    ledfx.virtuals.remove(MIRROR)

    if temporary:
        ledfx.virtuals.fire_fallback(MATRIX)
    running = blender_on(ledfx).parts["foreground"]
    assert running.config.as_dict()["source_virtual"] == ""
    for stored in (stored_effect(ledfx), entry_of(ledfx).effects["blender"]):
        assert stored.parts["foreground"].config["source_virtual"] == ""


def test_a_saved_color_of_a_part(ledfx: MagicMock) -> None:
    color = ledfx.palette.colors.create("Mine", "#112233")
    of_color = EffectPart(type="single_color", config={"color": color.id})
    start(ledfx, parts={"background": of_color})
    assert ledfx.palette.colors.usage(color.id).virtuals.keys() == {MATRIX}

    ledfx.palette.colors.update(color.id, value="#445566")
    part = blender_on(ledfx).parts["background"]
    assert part.config.as_dict()["color"] == "#445566"
    assert stored_effect(ledfx).parts["background"].config["color"] == color.id

    ledfx.virtuals.set_effect(MATRIX, "rainbow", cfg({}))
    ledfx.palette.colors.delete(color.id)
    last = entry_of(ledfx).effects["blender"].parts["background"]
    assert last.config["color"] == "#445566"


def test_new_colors_for_all_lights(ledfx: MagicMock) -> None:
    """The mask keeps its own, as only its brightness counts, and what the Blender
    does itself isn't done twice."""
    start(ledfx, parts={**PARTS, "background": EffectPart(type="fade")})
    result = ledfx.virtuals.apply_global_config(
        GlobalEffectUpdate(gradient="Ocean", brightness=0.5, flip=True), [MATRIX]
    )
    assert result == (1, 0, 0)
    blender = blender_on(ledfx)
    settings = {name: part.config.as_dict() for name, part in blender.parts.items()}
    untouched = ledfx.effects.validate_config("gradient", {}).as_dict()["gradient"]
    assert settings["foreground"]["gradient"] != untouched
    assert settings["background"]["gradient"] == settings["foreground"]["gradient"]
    assert settings["mask"]["gradient"] == untouched
    assert blender.config.as_dict()["brightness"] == 0.5
    assert blender.config.as_dict()["flip"] is True
    for part in settings.values():
        assert part["brightness"] == 1.0
        assert part["flip"] is False
    stored = stored_effect(ledfx).parts["foreground"].config["gradient"]
    assert stored == blender.parts["foreground"].stored_config.as_dict()["gradient"]


def test_new_colors_reach_a_blender_that_has_none_itself(ledfx: MagicMock) -> None:
    start(ledfx)
    update = GlobalEffectUpdate(background_color="#123456")
    assert ledfx.virtuals.apply_global_config(update, [MATRIX]) == (1, 0, 0)
    foreground = blender_on(ledfx).parts["foreground"]
    assert foreground.config.as_dict()["background_color"] == "#123456"


def test_a_change_of_a_part_that_doesnt_run_is_said(ledfx: MagicMock) -> None:
    """One that did not start is changed too, and can't say so itself."""
    only_one = {"foreground": PARTS["foreground"]}
    start(ledfx, parts=only_one).parts["foreground"]._deactivate()
    ledfx.events.fire_event.reset_mock()
    update = GlobalEffectUpdate(background_color="#123456")
    ledfx.virtuals.apply_global_config(update, [MATRIX])
    said = [call.args[0] for call in ledfx.events.fire_event.call_args_list]
    assert [e.virtual_id for e in said if isinstance(e, EffectUpdatedEvent)] == [MATRIX]


def test_what_comes_back_is_a_copy(ledfx: MagicMock) -> None:
    start(ledfx)
    previous = ledfx.virtuals.lasting_effect(MATRIX)
    assert isinstance(previous, PreviousEffect)
    assert types(previous.parts) == ALL_THREE
    assert not temporary_effects_of(ledfx).is_running(ledfx.virtuals.get(MATRIX))


# ---- presets


def test_one_preset_holds_the_whole_look(ledfx: MagicMock) -> None:
    start(ledfx)
    preset_id = ledfx.presets.save_running_effect(MATRIX, "Mine")
    stored = ledfx.config.user_presets["blender"][preset_id]
    assert types(stored.parts) == ALL_THREE

    start(ledfx, BIRD, parts={"mask": EffectPart(type="fire")})
    ledfx.presets.apply(BIRD, "blender", preset_id)
    assert types(blender_on(ledfx, BIRD).parts) == ALL_THREE
    assert ledfx.presets.matching_running_effect(BIRD).id == preset_id


def test_a_preset_is_shown_only_with_its_parts(ledfx: MagicMock) -> None:
    start(ledfx)
    preset_id = ledfx.presets.save_running_effect(MATRIX, "Mine")
    shown = ledfx.presets.matching_running_effect

    other = EffectPart(type="texter2d", config={"text": "Bye"})
    start(ledfx, parts={**PARTS, "mask": other})
    assert shown(MATRIX) is None
    start(ledfx, parts={})
    assert shown(MATRIX).id == "reset"
    # What only a page uses doesn't count, as with the effect itself.
    noted = EffectPart(type="texter2d", config={"text": "Hi", "diag": True})
    start(ledfx, parts={**PARTS, "mask": noted})
    assert shown(MATRIX).id == preset_id


def test_a_built_in_preset_leaves_the_parts(ledfx: MagicMock) -> None:
    start(ledfx, invert_mask=True)
    ledfx.presets.apply(MATRIX, "blender", "reset")
    assert blender_on(ledfx).config.as_dict()["invert_mask"] is False
    assert types(blender_on(ledfx).parts) == ALL_THREE


def test_other_settings_for_a_preset_keep_its_parts(ledfx: MagicMock) -> None:
    preset_id = ledfx.presets.create("blender", "Mine", {}, parts=PARTS)
    ledfx.presets.update("blender", preset_id, name="Ours", changes={"flip": True})
    preset = ledfx.presets.get_or_raise("blender", preset_id)
    assert (preset.name, preset.config["flip"]) == ("Ours", True)
    assert types(preset.parts) == ALL_THREE
    assert preset.parts["mask"].config.keys() > {"text", "font", "brightness"}


def test_presets_are_compared_anew_when_a_part_of_one_changes(
    ledfx: MagicMock,
) -> None:
    preset_id = ledfx.presets.create("blender", "Mine", {}, parts=PARTS)
    before = ledfx.presets.drawn("blender")
    assert ledfx.presets.drawn("blender") is before
    ledfx.config.user_presets["blender"][preset_id].parts["mask"].config = {}
    assert ledfx.presets.drawn("blender") is not before


# ---- scenes


def add_scene(ledfx: MagicMock, **entry: object) -> str:
    virtuals = {MATRIX: SceneVirtual.model_validate(copy.deepcopy(entry))}
    return ledfx.scenes.create(Scene(name="Party", virtuals=virtuals))


def test_a_scene_brings_the_parts(ledfx: MagicMock) -> None:
    start(ledfx)
    look = ledfx.scenes.current_look([MATRIX])
    assert types(look[MATRIX].parts) == ALL_THREE
    scene_id = ledfx.scenes.create(Scene(name="Party", virtuals=look))
    assert ledfx.scenes.is_active(scene_id)

    start(ledfx, parts={"mask": PARTS["mask"]})
    assert not ledfx.scenes.is_active(scene_id)

    assert ledfx.scenes.start(scene_id) == {}
    assert types(blender_on(ledfx).parts) == ALL_THREE
    assert ledfx.scenes.is_active(scene_id)
    assert ledfx.scenes.snapshot_virtuals()[MATRIX].parts == look[MATRIX].parts


def test_a_scene_without_parts_takes_them_away(ledfx: MagicMock) -> None:
    """As one from before there were any: it has lights in their place."""
    scene_id = add_scene(
        ledfx, action="activate", type="blender", config={"mask": BIRD}
    )
    start(ledfx, mask=BIRD)
    assert not ledfx.scenes.is_active(scene_id)
    ledfx.scenes.activate(scene_id)
    assert blender_on(ledfx).parts == {}
    assert ledfx.scenes.is_active(scene_id)


def test_a_scene_follows_a_preset_with_parts(ledfx: MagicMock) -> None:
    preset_id = ledfx.presets.create("blender", "Mine", {}, parts=PARTS)
    scene_id = add_scene(ledfx, action="activate", type="blender", preset=preset_id)
    ledfx.scenes.activate(scene_id)
    assert types(blender_on(ledfx).parts) == ALL_THREE
    assert ledfx.scenes.is_active(scene_id)
    started = ledfx.scenes.started_effect(scene_id, MATRIX)
    assert started.matching_preset_id == preset_id


def test_a_scene_that_follows_a_built_in_preset(ledfx: MagicMock) -> None:
    scene_id = add_scene(ledfx, action="activate", type="blender", preset="reset")
    start(ledfx, invert_mask=True)
    ledfx.scenes.activate(scene_id)
    assert types(blender_on(ledfx).parts) == ALL_THREE
    assert ledfx.scenes.is_active(scene_id)
    assert ledfx.scenes.started_effect(scene_id, MATRIX).matching_preset_id == "reset"


def test_a_scene_says_which_part_it_could_not_start(ledfx: MagicMock) -> None:
    parts = {"mask": {"type": "gone"}}
    scene_id = add_scene(
        ledfx, action="activate", type="blender", config={}, parts=parts
    )
    assert "gone" in str(ledfx.scenes.start(scene_id)[MATRIX])


def test_a_scene_forgets_a_deleted_light_in_a_part(ledfx: MagicMock) -> None:
    radial = {"type": "radial", "config": {"source_virtual": MIRROR}}
    scene_id = add_scene(
        ledfx,
        action="activate",
        type="blender",
        config={},
        parts={"foreground": radial},
    )
    assert ledfx.scenes.naming([MIRROR]) == [scene_id]
    ledfx.virtuals.remove(MIRROR)
    entry = ledfx.scenes.get_or_raise(scene_id).virtuals[MATRIX]
    assert entry.parts["foreground"].config["source_virtual"] == ""


def test_a_color_in_a_part_of_a_preset_or_scene_is_in_use(ledfx: MagicMock) -> None:
    color = ledfx.palette.colors.create("Mine", "#112233")
    parts = {"mask": EffectPart(type="single_color", config={"color": color.id})}
    scene_id = add_scene(
        ledfx, action="activate", type="blender", config={}, parts=parts
    )
    preset_id = ledfx.presets.create("blender", "Mine", {}, parts=parts)
    usage = ledfx.palette.colors.usage(color.id)
    assert usage.scenes.keys() == {scene_id}
    assert usage.presets.keys() == {("blender", preset_id)}
    with pytest.raises(InUse):
        ledfx.palette.colors.delete(color.id)


# ---- effects that people made


def test_a_dial_that_is_called_parts(ledfx: MagicMock) -> None:
    node = {"id": "a", "type": "bars", "params": {"speed": 0}}
    dial = {"id": "parts", "node": "a", "param": "count"}
    document = {"version": 1, "nodes": [node], "output": "a", "dials": [dial]}
    effect_id = ledfx.saved_effects.create("Bars", read_description(document)).id
    for count in (3, 9):
        ledfx.virtuals.set_effect(MATRIX, effect_id, cfg({"parts": count}))
        preset_id = ledfx.presets.save_running_effect(MATRIX, f"With {count}")
    assert ledfx.presets.matching_running_effect(MATRIX).id == preset_id


def one_color(*, with_dial: bool) -> Description:
    return read_description(
        {
            "version": 1,
            "nodes": [
                {"id": "a", "type": "solid", "params": {"color": "#ff0000"}},
            ],
            "output": "a",
            "dials": [{"id": "color", "node": "a", "param": "color"}]
            if with_dial
            else [],
        }
    )


def test_a_saved_effect_that_is_a_part(ledfx: MagicMock) -> None:
    effect_id = ledfx.saved_effects.create("Mine", one_color(with_dial=True)).id
    parts = {"mask": EffectPart(type=effect_id, config={"color": "#00ff00"})}
    start(ledfx, parts=parts)
    scene_id = add_scene(
        ledfx, action="activate", type="blender", config={}, parts=parts
    )
    preset_id = ledfx.presets.create("blender", "Mine", {}, parts=parts)

    usage = ledfx.saved_effects.usage(effect_id)
    assert usage.virtuals.keys() == {MATRIX}
    assert usage.scenes.keys() == {scene_id}
    assert usage.presets.keys() == {("blender", preset_id)}
    with pytest.raises(Conflict):
        ledfx.saved_effects.delete(effect_id)

    # It loses its setting: what is stored for it follows, wherever it is.
    change = ledfx.saved_effects.update(
        effect_id, description=one_color(with_dial=False)
    )
    assert {(holder.kind, holder.id) for holder in change.adjusted} == {
        ("virtual", MATRIX),
        ("scene", scene_id),
        ("preset", preset_id),
    }
    scene = ledfx.scenes.get_or_raise(scene_id)
    preset = ledfx.config.user_presets["blender"][preset_id]
    for stored in (
        stored_effect(ledfx).parts,
        entry_of(ledfx).effects["blender"].parts,
        scene.virtuals[MATRIX].parts,
        preset.parts,
    ):
        assert "color" not in stored["mask"].config
    assert ledfx.scenes.is_active(scene_id)


def test_a_deleted_saved_effect_leaves_the_history(ledfx: MagicMock) -> None:
    effect_id = ledfx.saved_effects.create("Mine", one_color(with_dial=True)).id
    start(ledfx, parts={**PARTS, "mask": EffectPart(type=effect_id)})
    ledfx.virtuals.set_effect(MATRIX, "rainbow", cfg({}))
    ledfx.saved_effects.delete(effect_id)
    left = entry_of(ledfx).effects["blender"].parts
    assert set(left) == {"foreground", "background"}


# ---- API v1, which knows nothing of parts


@pytest.mark.asyncio
async def test_v1_does_not_show_parts_and_leaves_them_alone(ledfx: MagicMock) -> None:
    start(ledfx)
    scene_id = ledfx.scenes.create(
        Scene(name="Party", virtuals=ledfx.scenes.current_look([MATRIX]))
    )
    scenes, effects = ScenesEndpoint(ledfx), EffectsEndpoint(ledfx)
    _, shown = await call_v1(scenes, "GET")
    entry = shown["scenes"][scene_id]["virtuals"][MATRIX]
    assert "parts" not in entry
    _, answer = await call_v1(effects, "GET", virtual_id=MATRIX)
    assert "parts" not in str(answer)

    # A page sends back what it read, with other settings.
    config = {**entry["config"], "invert_mask": True}
    entry = {"type": "blender", "config": config}
    body = {"id": scene_id, "name": "Party", "virtuals": {MATRIX: entry}}
    _, answer = await call_v1(scenes, "POST", body)
    assert answer["status"] == "success"
    assert "parts" not in str(answer)
    stored = ledfx.scenes.get_or_raise(scene_id).virtuals[MATRIX]
    assert types(stored.parts) == ALL_THREE
    assert stored.config["invert_mask"] is True

    for method in ("PUT", "POST"):
        _, answer = await call_v1(effects, method, entry, virtual_id=MATRIX)
        assert answer["status"] == "success"
        assert "parts" not in str(answer)
        assert types(blender_on(ledfx).parts) == ALL_THREE


@pytest.mark.asyncio
@pytest.mark.parametrize("beside", [None, {"mask_cutoff": 0.4}])
async def test_a_scene_that_leaves_its_preset_through_v1_keeps_the_parts(
    ledfx: MagicMock, beside: dict[str, object] | None
) -> None:
    """The old page sends settings beside the preset."""
    preset_id = ledfx.presets.create("blender", "Mine", {}, parts=PARTS)
    scene_id = add_scene(
        ledfx, action="activate", type="blender", preset=preset_id, config=beside
    )
    entry = {"type": "blender", "config": {"invert_mask": True}}
    body = {"id": scene_id, "virtuals": {MATRIX: entry}}
    _, answer = await call_v1(ScenesEndpoint(ledfx), "POST", body)
    assert answer["status"] == "success"
    stored = ledfx.scenes.get_or_raise(scene_id).virtuals[MATRIX]
    assert types(stored.parts) == ALL_THREE
    preset = ledfx.presets.get_or_raise("blender", preset_id)
    assert stored.parts["mask"] is not preset.parts["mask"]


@pytest.mark.asyncio
async def test_v1_shows_no_parts_of_a_scene_without_settings(ledfx: MagicMock) -> None:
    add_scene(ledfx, type="blender", config={}, parts=PARTS)
    _, answer = await call_v1(ScenesEndpoint(ledfx), "GET")
    assert "parts" not in str(answer)


@pytest.mark.asyncio
async def test_a_new_scene_of_v1_takes_the_parts_of_the_light(
    ledfx: MagicMock,
) -> None:
    start(ledfx)
    entry = {"type": "blender", "config": blender_on(ledfx).config.as_dict()}
    other = {"type": "rainbow", "config": {}}
    body = {"name": "New", "virtuals": {MATRIX: entry, BIRD: other}}
    _, answer = await call_v1(ScenesEndpoint(ledfx), "POST", body)
    stored = ledfx.scenes.get_or_raise(answer["scene"]["id"]).virtuals
    assert types(stored[MATRIX].parts) == ALL_THREE
    assert stored[BIRD].parts == {}


@pytest.mark.asyncio
async def test_a_preset_through_v1_has_the_parts(ledfx: MagicMock) -> None:
    start(ledfx, invert_mask=True)
    presets = VirtualPresetsEndpoint(ledfx)
    _, saved = await call_v1(presets, "POST", {"name": "Mine"}, virtual_id=MATRIX)
    assert "parts" not in str(saved)
    preset_id = saved["preset"]["id"]
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    body = {
        "category": "user_presets",
        "effect_id": "blender",
        "preset_id": preset_id,
    }
    await call_v1(presets, "PUT", body, virtual_id=BIRD)
    assert types(blender_on(ledfx, BIRD).parts) == ALL_THREE
    _, listed = await call_v1(presets, "GET", virtual_id=BIRD)
    assert listed["user_presets"][preset_id]["active"] is True
    assert "parts" not in str(listed)
