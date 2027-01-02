"""The layers that show an effect of LedFx. That they look as in a Blender is in
test_layers_look_like_a_blender.py."""

import asyncio
import logging
import time
import timeit
from collections.abc import Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.api.v2.models.schemas import EffectSchema
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import GlobalEffectUpdate, replace_model
from ledfx.drafts import Draft, DraftSound
from ledfx.drawing import LeftOut
from ledfx.effect_builder.description import (
    Description,
    DescriptionRefused,
    read_description,
)
from ledfx.effect_builder.drawing import DRAWERS
from ledfx.effect_builder.effect import BuiltEffect
from ledfx.effect_builder.made_up_audio import MadeUpAudio
from ledfx.effect_builder.pace import Pace
from ledfx.effect_builder.saved_type import become, new_saved_type
from ledfx.effect_builder.screen import Screen, Shape
from ledfx.effect_builder.version import Version, version_of
from ledfx.effects import (
    Effect,
    EffectRegistry,
    hidden_settings,
    is_usable_as_layer,
)
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.temporal import TemporalEffect
from ledfx.effects.twod import Twod
from ledfx.errors import LedFxError
from ledfx.events import EffectUpdatedEvent
from ledfx.virtuals import Virtual
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import cfg, running_core

Json = dict[str, object]

MATRIX = VirtualId("matrix")
DRAW_FRAME = Virtual.draw_frame  # before running_core puts one that draws nothing there
GREEN = (0, 255, 0)


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for ledfx in running_core(monkeypatch):
        ledfx.drawing.stop(1)  # no steps but those that a test takes
        yield ledfx


@pytest.fixture
def matrix(core: MagicMock) -> Virtual:
    """4 rows of 16."""
    light = core.virtuals.get_or_raise(MATRIX)
    light.replace_config(replace_model(light.config, rows=4, transition_time=0))
    return light


def _shows(effect_type: str | None, **settings: object) -> Json:
    """The params of a node."""
    if effect_type is None:
        return {}
    return {"effect": {"type": effect_type, "config": settings}}


def _document(*effects: Json, hidden: str | None = None, mode: str = "add") -> Json:
    """A stack of whole effects, a at the bottom, then b and so on."""
    nodes: list[Json] = []
    below: str | None = None
    for name, params in zip("abcdef", effects, strict=False):
        inputs = {"image": name} if below is None else {"image": name, "below": below}
        mix = {"mode": mode, "hidden": name == hidden}
        nodes.append({"id": name, "type": "effect", "params": params})
        below = f"{name}_layer"
        nodes.append({"id": below, "type": "layer", "inputs": inputs, "params": mix})
    return {"version": 1, "nodes": nodes, "output": below}


def _read(core: MagicMock, document: Json) -> Description:
    return read_description(document, core.effects.settings_of_layer)


def _version(core: MagicMock, *effects: Json, hidden: str | None = None) -> Version:
    return version_of(_read(core, _document(*effects, hidden=hidden)), core.palette)


def _run(core: MagicMock, light: Virtual, *effects: Json) -> BuiltEffect:
    built = BuiltEffect(core, {}, _version(core, *effects))
    light.set_effect(built, transition=False)
    return built


def _problems(core: MagicMock, document: Json) -> list[tuple[object, str]]:
    with pytest.raises(DescriptionRefused) as refused:
        _read(core, document)
    return [(problem.loc, problem.kind) for problem in refused.value.problems]


def _next_frame(built: BuiltEffect) -> NDArray[np.floating]:
    built._render()
    pixels = built.get_pixels()
    assert pixels is not None
    return pixels


def _step(effect: Effect) -> None:
    """One of those that it takes at its own pace."""
    assert isinstance(effect, TemporalEffect)
    effect.step()


def _break(monkeypatch: pytest.MonkeyPatch, effect: Effect) -> None:
    def fails() -> None:
        raise OSError("broken")

    monkeypatch.setattr(effect, "draw", fails)


# ---- what a definition can show ----------------------------------------------


@pytest.mark.parametrize(
    "effect_type", ["blender", "another_light", "radial", "no_such_effect"]
)
def test_what_can_not_be_a_layer(core: MagicMock, effect_type: str) -> None:
    [(loc, _kind)] = _problems(core, _document(_shows(effect_type)))
    assert loc == ("nodes", 0, "params", "effect", "type")


def test_an_effect_that_people_built_can_not_be_a_layer(core: MagicMock) -> None:
    own = core.saved_effects.create("Mine", _read(core, _document(_shows("plasma2d"))))
    [(loc, kind)] = _problems(core, _document(_shows(own.id)))
    assert loc == ("nodes", 0, "params", "effect", "type")
    assert kind == "effect_not_usable_as_layer"


def test_every_setting_that_is_wrong_is_told_at_its_place(core: MagicMock) -> None:
    document = _document(
        _shows("plasma2d", brightness=7, blur="a lot"), _shows("rainbow", speed="fast")
    )
    at_effect = ("params", "effect", "config")
    assert {loc for loc, _kind in _problems(core, document)} == {
        ("nodes", 0, *at_effect, "brightness"),
        ("nodes", 0, *at_effect, "blur"),
        ("nodes", 2, *at_effect, "speed"),
    }


def test_which_effect_a_layer_shows_is_no_setting_of_a_light(core: MagicMock) -> None:
    dial: Json = {"id": "which", "node": "a", "param": "effect"}
    document = {**_document(_shows("plasma2d")), "dials": [dial]}
    [(loc, _kind)] = _problems(core, document)
    assert loc == ("dials", 0, "param")


@pytest.mark.parametrize(
    ("effect", "dial", "place"),
    [
        (_shows("plasma2d"), {"setting": "no_such_setting"}, "setting"),
        (_shows("plasma2d"), {"setting": "blur", "part": "to"}, "part"),
        (_shows(None), {"setting": "blur"}, "setting"),
    ],
)
def test_a_dial_inside_an_effect_that_is_wrong(
    core: MagicMock, effect: Json, dial: Json, place: str
) -> None:
    dial = {"id": "it", "node": "a", "param": "effect", **dial}
    document = {**_document(effect), "dials": [dial]}
    [(loc, _kind)] = _problems(core, document)
    assert loc == ("dials", 0, place)


def test_only_an_effect_has_settings_inside(core: MagicMock) -> None:
    node: Json = {"id": "w", "type": "waves"}
    dial: Json = {"id": "it", "node": "w", "param": "speed", "setting": "blur"}
    document: Json = {"version": 1, "nodes": [node], "output": "w", "dials": [dial]}
    [(loc, _kind)] = _problems(core, document)
    assert loc == ("dials", 0, "setting")


def test_an_effect_with_a_problem_has_no_second_one_for_its_dial(
    core: MagicMock,
) -> None:
    dial: Json = {"id": "it", "node": "a", "param": "effect", "setting": "blur"}
    document = {**_document(_shows("plasma2d", blur="a lot")), "dials": [dial]}
    [(loc, _kind)] = _problems(core, document)
    assert loc == ("nodes", 0, "params", "effect", "config", "blur")


def test_what_was_sent_is_kept_as_it_was(core: MagicMock) -> None:
    document = _document(_shows("plasma2d", brightness=0.5))
    description = _read(core, document)
    assert description.document == document
    assert description.whole_effects["a"].settings.as_dict()["brightness"] == 0.5


# ---- on a light ----------------------------------------------------------------


def test_a_layer_that_shows_no_effect_yet_is_dark(
    core: MagicMock, matrix: Virtual
) -> None:
    built = _run(core, matrix, _shows(None))
    assert not _next_frame(built).any()
    assert built.failure is None


def test_a_new_setting_goes_to_the_effect_that_runs(
    core: MagicMock, matrix: Virtual
) -> None:
    built = _run(core, matrix, _shows("smoke2d"), _shows("plasma2d"))
    before = dict(built.whole_effects)
    built.show(_version(core, _shows("smoke2d", brightness=0.5), _shows("plasma2d")))
    assert dict(built.whole_effects) == before
    assert before["a"].config.as_dict()["brightness"] == 0.5
    # One that is left out of the definition has its default again.
    built.show(_version(core, _shows("smoke2d"), _shows("plasma2d")))
    assert before["a"].config.as_dict()["brightness"] == 1


def test_another_effect_starts_and_the_one_before_stops(
    core: MagicMock, matrix: Virtual
) -> None:
    built = _run(core, matrix, _shows("smoke2d"), _shows("plasma2d"))
    before = dict(built.whole_effects)
    built.show(_version(core, _shows("smoke2d"), _shows("noise2d")))
    now = built.whole_effects
    assert now["a"] is before["a"]
    assert now["b"].type == "noise2d"
    assert now["b"].is_active
    assert not before["b"].is_active
    built.show(_version(core, _shows("smoke2d")))
    assert list(built.whole_effects) == ["a"]
    assert not now["b"].is_active


def test_a_hidden_one_runs_on_and_is_not_drawn(
    core: MagicMock, matrix: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    built = _run(core, matrix, _shows("smoke2d"), _shows("plasma2d"))
    hidden = built.whole_effects["b"]
    _break(monkeypatch, hidden)
    built.show(_version(core, _shows("smoke2d"), _shows("plasma2d"), hidden="b"))
    built._render()
    assert built.failure is None
    assert built.whole_effects["b"] is hidden
    assert hidden.is_active


def test_they_stop_with_the_effect(core: MagicMock, matrix: Virtual) -> None:
    built = _run(core, matrix, _shows("smoke2d"), _shows("rainbow"))
    running = list(built.whole_effects.values())
    assert all(effect.is_active for effect in running)
    matrix.clear_active_effect()
    assert not any(effect.is_active for effect in running)


def test_they_run_on_a_screen_and_then_on_a_light(
    core: MagicMock, matrix: Virtual
) -> None:
    built = BuiltEffect(core, {}, _version(core, _shows("plasma2d")))
    built.activate(Screen(Shape(1024, 32)))
    on_screen = _next_frame(built)
    assert len(on_screen) == 1024
    assert on_screen.any()
    built._deactivate()
    matrix.set_effect(built, transition=False)
    on_light = _next_frame(built)
    assert len(on_light) == 64
    assert on_light.any()


def test_a_draft_is_told_when_its_light_is_turned(
    core: MagicMock, matrix: Virtual
) -> None:
    draft = BuiltEffect(core, {}, _version(core, _shows("plasma2d")))
    matrix.show_draft(draft)
    draft._render()
    matrix.replace_config(replace_model(matrix.config, rotate=1))
    draft._render()
    shown = draft.whole_effects["a"]
    assert isinstance(shown, Twod)
    assert (shown.r_width, shown.r_height) == (4, 16)
    assert draft.failure is None


# ---- what goes wrong -------------------------------------------------------------


@pytest.mark.parametrize("on_a_screen", [False, True])
def test_one_that_fails_is_black_and_the_others_go_on(
    core: MagicMock,
    matrix: Virtual,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    on_a_screen: bool,
) -> None:
    green = _shows("gradient", gradient="#00ff00")
    built = BuiltEffect(core, {}, _version(core, green, _shows("plasma2d")))
    built.activate(Screen(Shape(64, 4)) if on_a_screen else matrix)
    _step(built.whole_effects["a"])
    _break(monkeypatch, built.whole_effects["b"])
    for _ in range(5):
        assert np.all(_next_frame(built) == GREEN)
    assert not built.is_dark
    assert built.failure is not None
    assert built.failure.node_id == "b"
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1


def test_one_that_does_not_start_is_tried_again_with_the_next_change(
    core: MagicMock, matrix: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fails(*_args: object) -> None:
        raise OSError("broken")

    with monkeypatch.context() as broken:
        broken.setattr(core.effects.get_class("plasma2d"), "do_once", fails)
        broken.setattr(core.effects.get_class("plasma2d"), "on_activate", fails)
        built = _run(core, matrix, _shows("plasma2d"))
        built._render()
    assert built.failure is not None
    built.show(_version(core, _shows("plasma2d", brightness=0.9)))
    assert _next_frame(built).any()
    assert built.failure is None


async def test_a_version_that_fails_gives_way_to_the_one_before_with_its_effects(
    core: MagicMock, matrix: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.loop = asyncio.get_running_loop()
    built = _run(core, matrix, _shows("plasma2d", brightness=0.5), _shows("noise2d"))
    built._render()

    document = _document(_shows("plasma2d", brightness=1))
    nodes = document["nodes"]
    assert isinstance(nodes, list)
    nodes[0] = {"id": "a", "type": "effect", "params": _shows("rainbow")}
    nodes += [
        {"id": "x", "type": "solid"},
        {"id": "top", "type": "layer", "inputs": {"image": "x", "below": "a_layer"}},
    ]

    def fails(*_args: object) -> None:
        raise OSError("broken")

    monkeypatch.setattr(DRAWERS["solid"], "draw", fails)
    built.show(version_of(_read(core, {**document, "output": "top"}), core.palette))
    assert {e.type for e in built.whole_effects.values()} == {"rainbow"}
    built._render()
    await asyncio.sleep(0)
    built._render()
    running = built.whole_effects
    assert {name: e.type for name, e in running.items()} == {
        "a": "plasma2d",
        "b": "noise2d",
    }
    assert running["a"].config.as_dict()["brightness"] == 0.5
    assert all(effect.is_active for effect in running.values())
    assert built.failure is not None
    assert built.failure.node_id == "x"


# ---- how long they take ------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _take_time(
    monkeypatch: pytest.MonkeyPatch, clock: _Clock, effect: Effect, seconds: float
) -> None:
    assert isinstance(effect, Twod)
    draw = effect.draw

    def slow() -> None:
        clock.now += seconds
        draw()

    monkeypatch.setattr(effect, "draw", slow)


def test_however_long_they_take_they_stay_and_the_slowest_is_told(
    core: MagicMock, matrix: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(timeit, "default_timer", clock)
    monkeypatch.setattr(time, "thread_time", clock)
    version = _version(core, _shows("plasma2d"), _shows("noise2d"))
    built = BuiltEffect(core, {}, version)
    matrix.set_effect(built, transition=False)
    _take_time(monkeypatch, clock, built.whole_effects["a"], 0.02)
    _take_time(monkeypatch, clock, built.whole_effects["b"], 0.05)
    assert built.slowest_node is None
    for _ in range(300):
        clock.now += 1 / 60
        built._render()
    assert built.pace is Pace.EVERY_SECOND_FRAME
    assert built.slowest_node == "b"
    assert not built.too_slow
    # A change of a setting neither refuses it nor begins at the full pace again.
    changed = _version(core, _shows("plasma2d"), _shows("noise2d", brightness=0.5))
    built.show(changed, built.try_out(changed))
    assert built.pace is Pace.EVERY_SECOND_FRAME
    for _ in range(300):
        clock.now += 1 / 60
        built._render()
    assert not built.too_slow


async def test_a_frame_that_is_left_out_does_not_count_as_a_quick_one(
    core: MagicMock, matrix: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(timeit, "default_timer", clock)
    monkeypatch.setattr(time, "thread_time", clock)
    built = _run(core, matrix, _shows("plasma2d"))
    _take_time(monkeypatch, clock, built.whole_effects["a"], 0.03)
    while built.pace is Pace.FULL:
        clock.now += 1 / 60
        assert not isinstance(DRAW_FRAME(matrix), LeftOut)
    left_out = [isinstance(DRAW_FRAME(matrix), LeftOut) for _ in range(6)]
    assert left_out in ([True, False] * 3, [False, True] * 3)


def test_the_slowest_node_stays_known_after_a_change(
    core: MagicMock, matrix: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(timeit, "default_timer", clock)
    monkeypatch.setattr(time, "thread_time", clock)
    built = _run(core, matrix, _shows("plasma2d"), _shows("noise2d"))
    _take_time(monkeypatch, clock, built.whole_effects["b"], 0.05)
    while built.slowest_node is None:
        clock.now += 1 / 60
        built._render()
    built.show(_version(core, _shows("plasma2d"), _shows("noise2d", brightness=0.5)))
    assert built.slowest_node == "b"
    # Another one takes the most time now.
    _take_time(monkeypatch, clock, built.whole_effects["a"], 0.2)
    for _ in range(60):
        clock.now += 1 / 60
        built._render()
    built.show(_version(core, _shows("plasma2d"), _shows("noise2d")))
    for _ in range(2):
        built._render()
    assert built.slowest_node == "a"
    built.show(_version(core))
    assert built.slowest_node is None


def test_one_in_a_hidden_layer_is_not_the_slowest(
    core: MagicMock, matrix: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(timeit, "default_timer", clock)
    monkeypatch.setattr(time, "thread_time", clock)
    both = _shows("plasma2d"), _shows("noise2d")
    built = _run(core, matrix, *both)
    _take_time(monkeypatch, clock, built.whole_effects["a"], 0.05)
    _take_time(monkeypatch, clock, built.whole_effects["b"], 0.1)
    while built.slowest_node is None:
        clock.now += 1 / 60
        built._render()
    assert built.slowest_node == "b"
    built.show(_version(core, *both, hidden="b"))
    for _ in range(2):  # one of them is left out
        built._render()
    assert built.slowest_node == "a"


# ---- its settings on each light --------------------------------------------------


def _with_dials(document: Json, **settings: tuple[str, str]) -> Json:
    """settings: by the id of each dial, its node and the setting of the effect there."""
    dials: list[Json] = [
        {"id": dial, "node": node, "param": "effect", "setting": setting}
        for dial, (node, setting) in settings.items()
    ]
    return {**document, "dials": dials}


def _save_and_run(
    core: MagicMock, document: Json, **settings: object
) -> tuple[str, BuiltEffect]:
    saved = core.saved_effects.create("Mine", _read(core, document))
    core.virtuals.set_effect(MATRIX, saved.id, cfg(settings))
    built = core.virtuals.get_or_raise(MATRIX).active_effect
    assert isinstance(built, BuiltEffect)
    return saved.id, built


def test_a_light_sets_a_setting_inside_an_effect(
    core: MagicMock, matrix: Virtual
) -> None:
    """Only that one changes, and the effect runs on."""
    document = _with_dials(
        _document(_shows("plasma2d", brightness=0.5), _shows("plasma2d", blur=3)),
        bright=("a", "brightness"),
    )
    _id, built = _save_and_run(core, document, bright=0.25)
    shown, other = built.whole_effects["a"], built.whole_effects["b"]
    assert shown.config.brightness == 0.25
    assert other.config.brightness == 1
    built.update_config({"bright": 0.75})
    assert matrix.active_effect is built
    assert built.whole_effects["a"] is shown
    assert shown.config.brightness == 0.75
    assert other.config.blur == 3


def test_a_light_that_sets_nothing_has_what_was_saved(core: MagicMock) -> None:
    document = _with_dials(
        _document(_shows("plasma2d", brightness=0.5)), bright=("a", "brightness")
    )
    _id, built = _save_and_run(core, document)
    assert built.whole_effects["a"].config.brightness == 0.5


def test_every_setting_of_every_effect_can_be_on_a_light(core: MagicMock) -> None:
    """With the same range, choices and words as where the effect runs by itself."""
    for effect_type, effect in Effect.registry().items():
        if not is_usable_as_layer(effect):
            continue
        alone = EffectSchema.of(effect_type, effect).json_schema["properties"]
        settings = core.effects.validate_config(effect_type, {})
        for name, by_itself in alone.items():
            document = _with_dials(_document(_shows(effect_type)), it=("a", name))
            saved_type = new_saved_type("eff_0000000001")
            become(saved_type, "Mine", _read(core, document))
            schema = EffectSchema.of_saved("eff_0000000001", saved_type)
            expected = {**by_itself, "default": getattr(settings, name)}
            expected.pop("x-ledfx-leads", None)
            told = schema.json_schema["properties"]["it"]
            assert told == expected, (effect_type, name)
            assert "it" not in (*schema.hidden, *schema.advanced)


def test_a_saved_color_that_a_light_sets_inside_an_effect(core: MagicMock) -> None:
    color = core.palette.gradients.create("Sea", "#0000ff")
    document = _with_dials(_document(_shows("gradient")), colors=("a", "gradient"))
    _id, built = _save_and_run(core, document, colors=color.id)
    shown = built.whole_effects["a"]
    _step(shown)
    assert np.all(_next_frame(built) == (0, 0, 255))
    core.palette.gradients.update(color.id, value="#00ff00")
    _step(shown)
    assert np.all(_next_frame(built) == GREEN)
    assert built.whole_effects["a"] is shown


def test_a_setting_inside_an_effect_that_was_never_turned_follows_a_save(
    core: MagicMock,
) -> None:
    def document(blur: float) -> Json:
        shows = _shows("plasma2d", blur=blur)
        return _with_dials(_document(shows), soft=("a", "blur"))

    effect_id, _built = _save_and_run(core, document(2))
    core.saved_effects.update(effect_id, description=_read(core, document(5)))
    built = core.virtuals.get_or_raise(MATRIX).active_effect
    assert built.whole_effects["a"].config.blur == 5


# ---- saved colors and pictures -----------------------------------------------------


def test_a_saved_color_in_one_is_known_redrawn_and_replaced(
    core: MagicMock, matrix: Virtual
) -> None:
    color = core.palette.gradients.create("Sea", "#0000ff")
    shows_it = _shows("gradient", gradient=color.id)
    saved = core.saved_effects.create("Mine", _read(core, _document(shows_it)))
    assert saved.id in core.saved_effects.using(color.id)

    core.virtuals.set_effect(MATRIX, saved.id, cfg({}))
    built = matrix.active_effect
    assert isinstance(built, BuiltEffect)
    shown = built.whole_effects["a"]
    _step(shown)
    assert np.all(_next_frame(built) == (0, 0, 255))

    core.palette.gradients.update(color.id, value="#00ff00")
    _step(shown)
    assert np.all(_next_frame(built) == GREEN)
    assert built.whole_effects["a"] is shown


def test_a_deleted_color_leaves_its_value_in_one_that_is_not_drawn(
    core: MagicMock,
) -> None:
    color = core.palette.gradients.create("Sea", "#0000ff")
    document = _document(_shows("plasma2d"))
    nodes = document["nodes"]
    assert isinstance(nodes, list)
    spare = _shows("gradient", gradient=color.id, brightness=0.5)
    nodes.append({"id": "spare", "type": "effect", "params": spare})
    saved = core.saved_effects.create("Mine", _read(core, document))
    core.palette.gradients.delete(color.id)
    [left] = [n for n in _stored_nodes(core, saved.id) if n["id"] == "spare"]
    assert left["params"] == _shows("gradient", gradient="#0000ff", brightness=0.5)
    # What a client still holds isn't changed behind its back.
    assert spare == _shows("gradient", gradient=color.id, brightness=0.5)


def _stored_nodes(core: MagicMock, effect_id: str) -> list[Json]:
    nodes = core.config.effect_definitions[effect_id].definition["nodes"]
    assert isinstance(nodes, list)
    return nodes


def test_the_picture_of_one_is_in_use(core: MagicMock) -> None:
    shows_it = _shows("gifplayer", image_location="mine.gif")
    saved = core.saved_effects.create("Mine", _read(core, _document(shows_it)))
    assert saved.id in core.saved_effects.drawing_picture("mine.gif".__eq__)
    assert not core.saved_effects.drawing_picture("other.gif".__eq__)


# ---- the made-up beat ----------------------------------------------------------------


def _sources(built: BuiltEffect) -> set[object]:
    """What its effects of LedFx hear."""
    effects = built.whole_effects.values()
    return {e.audio for e in effects if isinstance(e, AudioReactiveEffect)}


async def _draft(core: MagicMock, sound: DraftSound, *effects: Json) -> Draft:
    core.loop = asyncio.get_running_loop()
    description = _read(core, _document(*effects))
    return await core.drafts.create(
        description, duration_s=60, virtual_id=MATRIX, sound=sound
    )


async def test_they_hear_the_made_up_beat_while_the_draft_does(
    core: MagicMock, matrix: Virtual
) -> None:
    draft = await _draft(core, DraftSound.LIVE, _shows("energy"))
    [live] = _sources(draft.effect)
    await core.drafts.change(draft.id, sound=DraftSound.TEST)
    [made_up] = _sources(draft.effect)
    assert isinstance(made_up, MadeUpAudio)
    draft.effect._render()
    assert made_up.block_number > 0

    both = _read(core, _document(_shows("energy"), _shows("bands_matrix")))
    await core.drafts.change(draft.id, description=both)
    assert len(draft.effect.whole_effects) == 2
    assert _sources(draft.effect) == {made_up}

    await core.drafts.change(draft.id, sound=DraftSound.LIVE)
    assert _sources(draft.effect) == {live}
    blocks = made_up.block_number
    draft.effect._render()
    assert made_up.block_number == blocks


async def test_the_saved_effect_hears_the_real_sound(
    core: MagicMock, matrix: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = await _draft(core, DraftSound.TEST, _shows("energy"))
    before = _sources(draft.effect)

    def refuses(*_args: object, **_settings: object) -> None:
        raise LedFxError("no")

    with monkeypatch.context() as refused:
        refused.setattr(core.virtuals, "_start_effect", refuses)
        with pytest.raises(LedFxError):
            core.drafts.save(draft.id, name="Mine")
    assert _sources(draft.effect) == before
    core.drafts.save(draft.id, name="Ours")
    saved = matrix.active_effect
    assert isinstance(saved, BuiltEffect)
    [heard] = _sources(saved)
    assert not isinstance(heard, MadeUpAudio)


_THAT_HEAR = sorted(
    name
    for name, effect in EffectRegistry(fake_ledfx()).classes().items()
    if issubclass(effect, AudioReactiveEffect) and is_usable_as_layer(effect)
)


@pytest.mark.parametrize("effect_type", _THAT_HEAR)
async def test_every_effect_can_hear_the_made_up_beat(
    core: MagicMock,
    matrix: Virtual,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    effect_type: str,
) -> None:
    clock = _Clock()
    monkeypatch.setattr(timeit, "default_timer", clock)
    draft = await _draft(core, DraftSound.TEST, _shows(effect_type))
    shown = draft.effect.whole_effects["a"]
    assert isinstance(shown, AudioReactiveEffect)
    for _ in range(40):
        clock.now += 1 / 60
        if isinstance(shown, TemporalEffect):
            shown.step()
        draft.effect._render()
    assert draft.effect.failure is None
    assert shown.audio is not None
    assert shown._block_heard == shown.audio.block_number
    # One that fails as it hears a block is only logged.
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_what_follows_the_sound_moves_with_the_made_up_beat(
    core: MagicMock, matrix: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(timeit, "default_timer", clock)
    lit = {}
    for sound in DraftSound:
        draft = await _draft(core, sound, _shows("vumeter"))
        frames = []
        for _ in range(60):
            clock.now += 1 / 60
            frames.append(float(_next_frame(draft.effect).sum()))
        lit[sound] = np.ptp(frames)
        core.drafts.end(draft.id)
    assert lit[DraftSound.LIVE] == 0
    assert lit[DraftSound.TEST] > 0


# ---- from a draft to the saved effect ------------------------------------------------


async def test_after_a_save_they_run_on(core: MagicMock, matrix: Virtual) -> None:
    core.loop = asyncio.get_running_loop()
    description = _read(core, _document(_shows("smoke2d"), _shows("rainbow")))
    draft = await core.drafts.create(description, duration_s=60, virtual_id=MATRIX)
    running = dict(draft.effect.whole_effects)
    core.drafts.save(draft.id, name="Mine")
    saved = matrix.active_effect
    assert isinstance(saved, BuiltEffect)
    assert dict(saved.whole_effects) == running
    assert all(effect.is_active for effect in running.values())
    matrix.clear_active_effect()
    assert not any(effect.is_active for effect in running.values())


async def test_a_save_that_the_light_refuses_leaves_the_draft_as_it_was(
    core: MagicMock, matrix: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.loop = asyncio.get_running_loop()
    description = _read(core, _document(_shows("plasma2d"), _shows("noise2d")))
    draft = await core.drafts.create(description, duration_s=60, virtual_id=MATRIX)

    def refuses(*_args: object, **_settings: object) -> None:
        raise LedFxError("no")

    monkeypatch.setattr(core.virtuals, "_start_effect", refuses)
    with pytest.raises(LedFxError):
        core.drafts.save(draft.id, name="Mine")
    assert _next_frame(draft.effect).any()
    running = list(draft.effect.whole_effects.values())
    assert all(effect.is_active for effect in running)
    core.drafts.end(draft.id)
    assert not any(effect.is_active for effect in running)


def test_who_takes_over_runs_what_it_has_and_the_rest_ends(
    core: MagicMock, matrix: Virtual
) -> None:
    """As when the saved effect couldn't make one of them, or the draft went back to
    another version in between."""
    draft = _run(core, matrix, _shows("plasma2d"), _shows("smoke2d"))
    goes, stays = draft.whole_effects["a"], draft.whole_effects["b"]
    saved = BuiltEffect(core, {}, _version(core, _shows("plasma2d"), _shows("noise2d")))
    saved.take_over_from(draft)
    draft._run_whole_effects()  # late, for a version before
    matrix.set_effect(saved, transition=False)
    assert saved.whole_effects["a"] is goes
    assert goes.is_active
    assert not stays.is_active


@pytest.mark.parametrize("on_a_light", [True, False])
async def test_other_settings_in_a_draft_are_told_to_nobody(
    core: MagicMock,
    matrix: Virtual,
    caplog: pytest.LogCaptureFixture,
    *,
    on_a_light: bool,
) -> None:
    """The light's own effect is as it was. Without a light there is nothing to tell."""
    core.loop = asyncio.get_running_loop()
    draft = await core.drafts.create(
        _read(core, _document(_shows("plasma2d"))),
        duration_s=60,
        virtual_id=MATRIX if on_a_light else None,
        shape=Shape(64, 8),
    )
    core.events.fire_event.reset_mock()
    changed = _read(core, _document(_shows("plasma2d", brightness=0.5)))
    await core.drafts.change(draft.id, description=changed)
    assert draft.effect.whole_effects["a"].brightness == 0.5
    told = [call.args[0] for call in core.events.fire_event.call_args_list]
    assert not [event for event in told if isinstance(event, EffectUpdatedEvent)]
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_one_that_fades_out_takes_other_rows(
    core: MagicMock, matrix: Virtual, caplog: pytest.LogCaptureFixture
) -> None:
    matrix.replace_config(replace_model(matrix.config, transition_time=5))
    leaving = _run(core, matrix, _shows("plasma2d"))
    _next_frame(leaving)
    matrix.set_effect(BuiltEffect(core, {}, _version(core, _shows("noise2d"))))
    assert matrix.leaving_effect is leaving
    matrix.replace_config(replace_model(matrix.config, rows=2))
    assert _next_frame(leaving).any()
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


# ---- new colors for all lights ---------------------------------------------------


def _with_gradient_for_all(core: MagicMock, *, automatic: bool) -> object:
    core.virtuals.apply_global_config(
        GlobalEffectUpdate(gradient="#00ff00"), automatic=automatic
    )
    light = core.virtuals.get_or_raise(MATRIX)
    return light.active_effect.config.gradient


@pytest.mark.parametrize("source", ["auto", "manual", "album"])
@pytest.mark.parametrize("automatic", [True, False])
@pytest.mark.parametrize("is_dial", [True, False])
def test_the_colors_of_a_cover_leave_an_effect_in_a_layer_alone_as_by_itself(
    core: MagicMock, source: str, automatic: bool, is_dial: bool
) -> None:
    own = {"gradient": "#ff0000", "gradient_source": source}
    core.virtuals.set_effect(MATRIX, "gradient", cfg(own))
    by_itself = _with_gradient_for_all(core, automatic=automatic)

    dials = {"gradient": ("a", "gradient")}
    settings: dict[str, object] = {"gradient": "#ff0000"}
    if is_dial:  # the light says it, and not what was saved
        dials["source"] = ("a", "gradient_source")
        settings["source"] = source
        del own["gradient_source"]
    document = _with_dials(_document(_shows("gradient", **own)), **dials)
    _save_and_run(core, document, **settings)
    assert _with_gradient_for_all(core, automatic=automatic) == by_itself


def test_a_layer_that_keeps_its_gradient_says_nothing_of_another_one(
    core: MagicMock,
) -> None:
    """Also when its choice is called as the setting of LedFx's own effects is."""
    document = _with_dials(
        _document(_shows("gradient", gradient_source="manual"), _shows("gradient")),
        gradient_source=("a", "gradient_source"),
        gradient=("b", "gradient"),
    )
    _save_and_run(core, document)
    assert _with_gradient_for_all(core, automatic=True) == "#00ff00"


def _masked(image: Json, mask: Json, **dials: tuple[str, str]) -> Json:
    """One layer: a, where the mask m is bright."""
    inputs = {"image": "a", "mask": "m"}
    nodes: list[Json] = [
        {"id": "a", "type": "effect", "params": image},
        {"id": "m", "type": "effect", "params": mask},
        {"id": "top", "type": "layer", "inputs": inputs},
    ]
    return _with_dials({"version": 1, "nodes": nodes, "output": "top"}, **dials)


@pytest.mark.parametrize("automatic", [True, False])
def test_new_colors_for_all_leave_a_mask_alone(
    core: MagicMock, automatic: bool
) -> None:
    """As a Blender does. A black one would put out the light."""
    image, mask = (_shows("gradient", gradient=color) for color in ("#ff0000", "#fff"))
    document = _masked(image, mask, gradient=("m", "gradient"))
    _save_and_run(core, document)
    core.virtuals.apply_global_config(
        GlobalEffectUpdate(gradient="#000000"), automatic=automatic
    )
    light = core.virtuals.get_or_raise(MATRIX)
    assert light.active_effect.config.gradient == "#fff"


def test_new_colors_for_all_reach_what_a_mask_shows(core: MagicMock) -> None:
    document = _masked(
        _shows("gradient"), _shows("gradient"), gradient=("a", "gradient")
    )
    _save_and_run(core, document)
    assert _with_gradient_for_all(core, automatic=True) == "#00ff00"


# ---- a background ----------------------------------------------------------------


_WITH_A_BACKGROUND = [
    effect_type
    for effect_type, effect in EffectRegistry(fake_ledfx()).classes().items()
    if is_usable_as_layer(effect)
    and issubclass(effect, Twod)
    and "background_color" not in hidden_settings(effect)
]


@pytest.mark.parametrize("effect_type", _WITH_A_BACKGROUND)
@pytest.mark.parametrize("mode", ["additive", "overwrite"])
@pytest.mark.parametrize("brightness", [1.0, 0.6])
def test_a_matrix_effect_has_its_background_in_a_layer(
    core: MagicMock, matrix: Virtual, effect_type: str, mode: str, brightness: float
) -> None:
    """The same as by itself on that light."""
    settings: Json = {
        "background_color": "#402010",
        "background_brightness": 0.9,
        "background_mode": mode,
        "brightness": brightness,
    }
    built = _run(core, matrix, _shows(effect_type, **settings))
    shown = _next_frame(built)
    by_itself = built.whole_effects["a"].get_pixels()
    assert by_itself is not None
    # A picture has whole numbers.
    assert np.abs(shown - np.clip(by_itself, 0, 255)).max() <= 1
