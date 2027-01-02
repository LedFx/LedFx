"""The effect type of a saved effect: its dials are settings like any other
effect's."""

import gc
from collections.abc import Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest
from pydantic import Field, ValidationError

from ledfx.configuration.fields import (
    PLAIN_COLORS_ONLY,
    RUNTIME_CONTEXT,
    VirtualId,
    palette_settings,
)
from ledfx.effect_builder.description import read_description
from ledfx.effect_builder.node_types import SolidParams, WavesParams
from ledfx.effect_builder.saved_type import SavedEffect, become, new_saved_type
from ledfx.effects import Effect
from ledfx.virtuals import Virtual
from tests.test_utilities.virtuals_core import running_core

Json = dict[str, object]
EFFECT_ID = "eff_0000000001"


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


@pytest.fixture
def strip(core: MagicMock) -> Virtual:
    return core.virtuals.get_or_raise(VirtualId("dj bird"))


def _document(node_type: str, params: Json, *dials: Json) -> Json:
    node: Json = {"id": "a", "type": node_type, "params": params}
    return {
        "version": 1,
        "nodes": [node],
        "output": "a",
        "dials": [{"id": dial["param"], "node": "a", **dial} for dial in dials],
    }


def _type(document: Json, name: str = "My effect") -> type[SavedEffect]:
    saved_type = new_saved_type(EFFECT_ID)
    become(saved_type, name, read_description(document))
    return saved_type


def _schema(saved_type: type[SavedEffect], setting: str) -> Json:
    return saved_type.config_model().model_json_schema()["properties"][setting]


def _run(
    core: MagicMock, virtual: Virtual, saved_type: type[SavedEffect], **settings: object
) -> SavedEffect:
    effect = saved_type(core, settings)
    effect.identify(EFFECT_ID, EFFECT_ID)
    virtual.set_effect(effect, transition=False)
    return effect


def _color(virtual: Virtual) -> list[float]:
    """Of the first pixel in the light's next frame."""
    with virtual.lock:
        frame = virtual.assemble_frame()
    assert frame is not None
    return frame[0].tolist()


# ---- the dials as settings -------------------------------------------------


def test_a_number_is_a_setting_with_its_range() -> None:
    dial: Json = {"param": "width", "label": "How wide"}
    saved_type = _type(_document("waves", {"width": 0.3}, dial))
    schema = _schema(saved_type, "width")
    assert schema["title"] == "How wide"
    of_the_node = WavesParams.model_json_schema()["properties"]["width"]
    assert schema["description"] == of_the_node["description"]
    assert (schema["default"], schema["minimum"], schema["maximum"]) == (0.3, 0.02, 4)
    assert "x-ledfx-varies" not in schema
    assert schema["x-ledfx-v2"] == {"x-ledfx-percent-of": 1}


def test_a_dial_without_a_label_has_the_title_of_the_nodes_setting() -> None:
    saved_type = _type(_document("solid", {}, {"param": "color"}))
    of_the_node = SolidParams.model_json_schema()["properties"]["color"]
    assert _schema(saved_type, "color")["title"] == of_the_node["title"]


def test_a_setting_that_the_document_leaves_out_has_its_own_default() -> None:
    saved_type = _type(_document("waves", {}, {"param": "width"}))
    assert _schema(saved_type, "width")["default"] == 0.5


def test_one_end_of_a_setting_that_follows() -> None:
    follow: Json = {"follow": "bass", "from": 0.2, "to": 0.9}
    saved_type = _type(
        _document(
            "waves",
            {"depth": follow},
            {"id": "quiet", "param": "depth", "part": "from"},
            {"id": "loud", "param": "depth", "part": "to"},
        )
    )
    assert _schema(saved_type, "quiet")["default"] == 0.2
    assert _schema(saved_type, "loud")["default"] == 0.9


def test_choices_switches_whole_numbers_and_colors() -> None:
    names = ("color_by", "bands", "mirrored", "gradient")
    dials: list[Json] = [{"param": name} for name in names]
    saved_type = _type(_document("spectrum", {}, *dials))
    assert _schema(saved_type, "color_by")["enum"] == ["place", "level"]
    assert _schema(saved_type, "bands")["type"] == "integer"
    assert _schema(saved_type, "bands")["maximum"] == 128
    assert "x-ledfx-varies" not in _schema(saved_type, "bands")
    with pytest.raises(ValidationError):
        saved_type.config_model().model_validate({"bands": 200}, context={"runtime": 1})
    assert _schema(saved_type, "mirrored")["type"] == "boolean"
    assert _schema(saved_type, "gradient")["format"] == "gradient"
    assert "gradient" in palette_settings(saved_type.config_model())


def test_a_text_and_its_font() -> None:
    dials: list[Json] = [{"param": "text"}, {"param": "font"}]
    model = (saved_type := _type(_document("text", {}, *dials))).config_model()
    assert _schema(saved_type, "text")["maxLength"] == 200
    assert "Roboto Black" in _schema(saved_type, "font")["enum"]  # type: ignore[operator]
    runtime = {"runtime": 1}
    assert model.model_validate({"text": "Hello"}, context=runtime)
    with pytest.raises(ValidationError) as refused:
        model.model_validate({"text": "Hel\nlo"}, context=runtime)
    [error] = refused.value.errors()
    assert (error["loc"], error["type"]) == (("text",), "one_line")


def test_a_setting_inside_an_effect_that_makes_its_own_default() -> None:
    """As an extension's effect can have."""

    class Config(Effect.Config):
        words: list[str] = Field(default_factory=list)

    shown = {"type": "mine", "config": {"words": ["one"]}}
    dial: Json = {"id": "said", "param": "effect", "setting": "words"}
    document = _document("effect", {"effect": shown}, dial)
    saved_type = new_saved_type(EFFECT_ID)
    description = read_description(
        document, lambda _, sent: Config.model_validate(sent)
    )
    become(saved_type, "Mine", description)
    assert saved_type.config_model()().as_dict()["said"] == ["one"]


def test_the_common_settings_are_there_too() -> None:
    model = _type(_document("solid", {})).config_model()
    assert model.model_fields.keys() == Effect.Config.model_fields.keys()


def test_it_is_not_registered() -> None:
    before = dict(Effect.registry())
    saved_type = _type(_document("solid", {}))
    assert Effect.registry() == before
    assert saved_type not in Effect.registry().values()
    assert SavedEffect not in Effect.registry().values()


# ---- settings that no longer fit -------------------------------------------


@pytest.mark.parametrize(
    ("stored", "taken"),
    [(99, 4), (-1, 0.02), (2, 2), ("wide", 0.3), (float("nan"), 0.3), (None, 0.3)],
)
def test_a_stored_dial_that_no_longer_fits_is_mended(
    stored: object, taken: float
) -> None:
    """A number goes to the nearest end of the range, and anything else to the
    default."""
    model = _type(
        _document("waves", {"width": 0.3}, {"param": "width"}, {"param": "speed"})
    ).config_model()
    config = model.model_validate({"width": stored, "speed": 2, "brightness": 0.5})
    assert dict(config)["width"] == taken
    assert dict(config)["speed"] == 2
    assert config.brightness == 0.5


def test_a_stored_dial_that_is_gone_is_left_out() -> None:
    model = _type(_document("waves", {}, {"param": "width"})).config_model()
    assert "speed" not in model.model_validate({"width": 1, "speed": 2}).as_dict()


@pytest.mark.parametrize("context", [RUNTIME_CONTEXT, PLAIN_COLORS_ONLY])
def test_what_a_client_sends_must_fit(context: Json) -> None:
    model = _type(_document("waves", {}, {"param": "width"})).config_model()
    with pytest.raises(ValidationError) as refused:
        model.model_validate({"width": 99}, context=context)
    assert [error["loc"] for error in refused.value.errors()] == [("width",)]


def test_a_common_setting_must_always_fit() -> None:
    model = _type(_document("waves", {}, {"param": "width"})).config_model()
    with pytest.raises(ValidationError) as refused:
        model.model_validate({"width": 99, "brightness": 7})
    assert [error["loc"] for error in refused.value.errors()] == [("brightness",)]


# ---- on a light ------------------------------------------------------------


def test_the_dials_change_what_it_draws(core: MagicMock, strip: Virtual) -> None:
    saved_type = _type(_document("solid", {}, {"param": "color"}))
    effect = _run(core, strip, saved_type, color="#ff0000")
    assert _color(strip) == [255, 0, 0]
    effect.update_config({"color": "#0000ff"})
    assert _color(strip) == [0, 0, 255]
    assert effect.name == "My effect"


def test_both_ends_of_a_setting_that_follows(core: MagicMock, strip: Virtual) -> None:
    """Without sound it is at from. to stays as it was set."""
    follow: Json = {"follow": "bass", "from": 0, "to": 1}
    saved_type = _type(
        _document(
            "solid",
            {"brightness": follow},
            {"id": "quiet", "param": "brightness", "part": "from"},
            {"id": "loud", "param": "brightness", "part": "to"},
        )
    )
    effect = _run(core, strip, saved_type, quiet=0.2, loud=0.6)
    assert _color(strip) == pytest.approx([51, 51, 51])
    node = effect.running.description.nodes[0]
    setting = node.params.model_dump()["brightness"]
    assert (setting["from_"], setting["to"]) == (0.2, 0.6)


def test_brightness_is_the_whole_effects(core: MagicMock, strip: Virtual) -> None:
    _run(core, strip, _type(_document("solid", {})), brightness=0.5)
    assert _color(strip) == [127.5, 127.5, 127.5]


def test_a_changed_dial_keeps_the_time_and_the_pace(
    core: MagicMock, strip: Virtual
) -> None:
    saved_type = _type(_document("waves", {}, {"param": "width"}))
    effect = _run(core, strip, saved_type)
    _color(strip)
    memory, pace = effect._memory, effect._pace
    effect.update_config({"width": 1})
    _color(strip)
    assert effect._memory is memory
    assert effect._pace is pace


def test_the_colors_of_the_palette(core: MagicMock, strip: Virtual) -> None:
    """One is a dial, the other in the document itself."""
    red = core.palette.colors.create("Red one", "#ff0000").id
    dial_type = _type(_document("solid", {}, {"param": "color"}))
    _run(core, strip, dial_type, color=red)
    assert _color(strip) == [255, 0, 0]

    effect = _run(core, strip, _type(_document("solid", {"color": red})))
    assert _color(strip) == [255, 0, 0]
    assert effect.uses_palette_entry(red)
    assert not effect.uses_palette_entry("col_abcdefghjk")
    core.palette.colors.update(red, value="#00ff00")
    assert _color(strip) == [0, 255, 0]


def test_a_type_that_becomes_another_effect_keeps_what_runs(
    core: MagicMock, strip: Virtual
) -> None:
    dials: list[Json] = [{"param": "color"}, {"id": "level", "param": "brightness"}]
    saved_type = _type(_document("solid", {}, *dials))
    effect = _run(core, strip, saved_type, color="#ff0000", level=0.4)
    _color(strip)
    memory = effect._memory

    become(
        saved_type,
        "Renamed",
        read_description(_document("solid", {"color": "#00ff00"}, dials[1])),
    )
    effect.update_config({})
    assert effect.name == "Renamed"
    np.testing.assert_allclose(_color(strip), [0, 102, 0], rtol=1e-6)
    assert effect._memory is memory


def test_the_settings_class_in_use_is_not_taken_for_garbage() -> None:
    """A stored value that no longer fits is refused inside, and what that leaves
    behind must not count as the last user of the class. It did with pydantic
    2.13 and a wrap validator."""
    color = _document("solid", {}, {"id": "a", "param": "color"})
    saved_type = _type(color)
    gc.collect()  # so that the type is old and its next settings class is young
    width = _document("waves", {}, {"id": "a", "param": "width"})
    change = become(saved_type, "My effect", read_description(width))
    assert change.fitting({"a": "#ff0000"}) == {}
    del change
    gc.collect(0)
    assert saved_type.config_model().model_validate({}).as_dict()["a"] == 0.5
