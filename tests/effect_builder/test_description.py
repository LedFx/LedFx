import copy
import json
import random
import re
from unittest.mock import ANY

import numpy as np
import pytest

from ledfx.configuration.fields import RUNTIME_CONTEXT, X_PERCENT_OF
from ledfx.effect_builder.description import (
    COMMON_SETTINGS,
    MAX_DIALS,
    MAX_NODES,
    MAX_PROBLEMS,
    Description,
    DescriptionRefused,
    Loc,
    read_description,
)
from ledfx.effect_builder.node_types import NODE_TYPES, Params, WavesParams
from ledfx.effect_builder.parameters import (
    X_CHOICE_HELP,
    X_LABELS,
    X_VARIES,
    ByFormula,
    Follow,
)
from ledfx.effect_builder.saved_type import SavedEffectConfig
from ledfx.effect_builder.sources import SOURCES
from ledfx.effects import Effect

Json = dict[str, object]


def _node(node_id: str, node_type: str = "solid", **parts: object) -> Json:
    return {"id": node_id, "type": node_type, **parts}


def _document(*nodes: Json, output: str | None = None, **parts: object) -> Json:
    return {"version": 1, "nodes": list(nodes), "output": output, **parts}


def _with_params(node_type: str, **params: object) -> Json:
    return _document(_node("a", node_type, params=params), output="a")


def _params(node_type: str, **params: object) -> Params:
    [node] = read_description(_with_params(node_type, **params)).drawn_nodes
    return node.params


def _problems(document: Json) -> list[tuple[Loc, str]]:
    with pytest.raises(DescriptionRefused) as refused:
        read_description(document)
    return [(problem.loc, problem.kind) for problem in refused.value.problems]


def _places(document: Json) -> list[Loc]:
    return [loc for loc, _kind in _problems(document)]


STACK = _document(
    _node("top", "layer", inputs={"below": "low", "image": "wave", "mask": "edge"}),
    _node("edge", "shape", params={"shape": "circle", "softness": 0.5}),
    _node(
        "wave",
        "waves",
        name="Waves",
        params={
            "width": {"follow": "bass", "from": 1, "to": 0.2, "value": 0.5},
            "brightness": {"formula": "0.2 + 0.8 * kick * (1 - x)"},
        },
    ),
    _node("low", "layer", inputs={"image": "blue"}),
    _node("blue", params={"color": "#000040"}),
    _node("spare", "noise"),
    output="top",
    dials=[
        {"id": "color", "node": "blue", "param": "color", "label": "Night"},
        {"id": "width", "node": "wave", "param": "width", "part": "to"},
    ],
)


# ---- what is read ----------------------------------------------------------


def test_nodes_are_drawn_after_their_inputs() -> None:
    drawn = [node.id for node in read_description(STACK).drawn_nodes]
    assert sorted(drawn) == ["blue", "edge", "low", "top", "wave"]
    assert drawn.index("blue") < drawn.index("low") < drawn.index("top")
    assert drawn.index("wave") < drawn.index("top")
    assert drawn.index("edge") < drawn.index("top")


def test_a_node_that_two_use_is_drawn_once() -> None:
    document = _document(
        _node("a"),
        _node("b", "layer", inputs={"image": "a", "mask": "a"}),
        output="b",
    )
    assert [node.id for node in read_description(document).drawn_nodes] == ["a", "b"]


def test_the_document_stays_as_it_was_sent() -> None:
    before = copy.deepcopy(STACK)
    description = read_description(STACK)
    assert json.dumps(description.document) == json.dumps(before)


def test_nothing_to_draw_is_fine() -> None:
    description = read_description(_document())
    assert description.drawn_nodes == ()
    assert description.output is None


def test_a_setting_can_follow_or_be_a_formula() -> None:
    params = _params(
        "waves",
        width={"follow": "bass", "from": 1, "to": 0.2},
        depth={"formula": "x * y"},
    )
    assert isinstance(params, WavesParams)
    width, depth = params.width, params.depth
    assert isinstance(width, Follow)
    assert (width.follow, width.from_, width.to) == ("bass", 1, 0.2)
    assert width.rise_ms is None
    assert isinstance(depth, ByFormula)
    half = np.float32(0.5)
    assert depth.formula.value({"x": half, "y": half}, 0, 1) == 0.25


def test_dials_are_read() -> None:
    color, width = read_description(STACK).dials
    assert (color.id, color.node, color.param, color.part) == (
        "color",
        "blue",
        "color",
        None,
    )
    assert width.part == "to"


@pytest.mark.parametrize("node_type", NODE_TYPES)
def test_every_type_has_defaults(node_type: str) -> None:
    inputs = {"image": "b"} if node_type == "layer" else dict[str, object]()
    document = _document(_node("a", node_type, inputs=inputs), _node("b"), output="a")
    params = read_description(document).drawn_nodes[-1].params
    # The defaults pass the checks of what is sent.
    NODE_TYPES[node_type].params.model_validate(params.model_dump())


# ---- what is refused, and where --------------------------------------------


def test_all_problems_are_found_at_once() -> None:
    document = _document(
        _node("a", "waves", params={"width": 99, "speed": {"follow": "bas"}}),
        _node("a", "solid", params={"brightness": {"formula": "bas + 2 ** 99"}}),
        _node("b", "wavs"),
        _node(
            "c",
            "layer",
            inputs={"image": "gone", "below": "c"},
            params={"mode": "mix", "extra": 1},
        ),
        _node("d d"),
        output="nowhere",
        dials=[{"id": "blur", "node": "e", "param": "color"}],
    )
    assert sorted(_places(document), key=str) == sorted(
        [
            ("nodes", 0, "params", "width"),
            ("nodes", 0, "params", "speed", "follow"),
            ("nodes", 0, "params", "speed", "from"),
            ("nodes", 0, "params", "speed", "to"),
            ("nodes", 1, "id"),
            ("nodes", 1, "params", "brightness", "formula", 0),
            ("nodes", 1, "params", "brightness", "formula", 8),
            ("nodes", 2, "type"),
            ("nodes", 3, "inputs", "image"),
            ("nodes", 3, "inputs", "below"),
            ("nodes", 3, "params", "mode"),
            ("nodes", 3, "params", "extra"),
            ("nodes", 4, "id"),
            ("output",),
            ("dials", 0, "id"),
            ("dials", 0, "node"),
        ],
        key=str,
    )


def test_a_problem_has_the_key_and_the_values_of_its_sentence() -> None:
    document = _document(
        _node("a", "wavs"),
        _node("b", "waves", params={"width": 99, "color": "clr_gone000000"}),
    )
    with pytest.raises(DescriptionRefused) as refused:
        read_description(document)
    told = {p.loc[-1]: (p.kind, dict(p.params)) for p in refused.value.problems}
    assert told["type"] == ("node_type_unknown", {"type": "wavs"})
    assert told["width"][0] == "less_than_equal"
    assert told["width"][1].keys() == {"le"}


def test_a_node_with_problems_can_still_be_named() -> None:
    document = _document(
        _node("a", params={"color": "nonsense"}),
        {"id": "b", "type": "solid", "extra": 1},
        _node("c", "layer", inputs={"image": "a", "mask": "b"}),
        output="c",
    )
    assert _places(document) == [("nodes", 0, "params", "color"), ("nodes", 1, "extra")]


@pytest.mark.parametrize(
    "document",
    [
        {},
        {"version": 1},
        {"version": 1, "nodes": {}, "output": None},
        {"version": "1", "nodes": [], "output": None},
        {"version": 0, "nodes": [], "output": None},
        {"version": True, "nodes": [], "output": None},
        {"version": 1, "nodes": [], "output": None, "extra": 1},
        {"version": 1, "nodes": [None], "output": None},
        {"version": 1, "nodes": [[]], "output": None},
        {"version": 1, "nodes": [], "output": None, "dials": [3]},
    ],
)
def test_other_shapes_are_refused(document: Json) -> None:
    assert _problems(document)


def test_a_newer_version_is_refused_as_that_alone() -> None:
    document: Json = {"version": 2, "nodes": "in some new form"}
    assert _problems(document) == [(("version",), "effect_too_new")]


def test_a_circle_is_found_once() -> None:
    document = _document(
        _node("a", "layer", inputs={"image": "s", "below": "b"}),
        _node("b", "layer", inputs={"image": "s", "below": "c"}),
        _node("c", "layer", inputs={"image": "s", "below": "b"}),
        _node("s"),
        output="a",
    )
    assert _problems(document) == [
        (("nodes", 2, "inputs", "below"), "node_needs_itself")
    ]


def test_a_circle_is_found_beside_wrong_settings() -> None:
    document = _document(
        _node("a", "layer", inputs={"image": "a"}, params={"opacity": 2}), output="a"
    )
    assert _places(document) == [
        ("nodes", 0, "params", "opacity"),
        ("nodes", 0, "inputs", "image"),
    ]


def test_many_ways_to_a_node_take_no_time() -> None:
    """Each layer uses the one below twice, so there are 2 ** 62 ways down."""
    layers = [
        _node(f"n{i}", "layer", inputs={"image": f"n{i - 1}", "below": f"n{i - 1}"})
        for i in range(1, MAX_NODES)
    ]
    document = _document(_node("n0"), *layers, output=f"n{MAX_NODES - 1}")
    assert len(read_description(document).drawn_nodes) == MAX_NODES


@pytest.mark.parametrize(
    ("value", "place"),
    [
        (-0.1, ()),
        (1.1, ()),
        ("0.5", ()),
        (True, ()),
        (None, ()),
        (float("nan"), ()),
        (float("inf"), ()),
        ([], ()),
        ({}, ()),
        ({"follow": "bass", "from": 0, "to": 2}, ("to",)),
        ({"follow": "bass", "from": -1, "to": 1}, ("from",)),
        ({"follow": "bass", "from": 0, "to": 1, "value": 2}, ("value",)),
        ({"follow": "bass", "from": 0, "to": 1, "rise_ms": -1}, ("rise_ms",)),
        ({"follow": "bass", "from": 0, "to": 1, "fall_ms": 10_001}, ("fall_ms",)),
        ({"follow": "bass", "from_": 0, "from": 0, "to": 1}, ("from_",)),
        ({"follow": "bass", "from": 0, "to": 1, "formula": "1"}, ("formula",)),
        ({"formula": "1", "value": -1}, ("value",)),
        ({"formula": 1}, ("formula",)),
        ({"formula": ""}, ("formula", 0)),
        ({"formula": "x + z"}, ("formula", 4)),
    ],
)
def test_a_number_that_is_wrong(value: object, place: Loc) -> None:
    [loc] = _places(_with_params("solid", brightness=value))
    assert loc == ("nodes", 0, "params", "brightness", *place)


@pytest.mark.parametrize("name", ["x", "y"])
def test_one_number_for_the_whole_light_knows_no_pixels(name: str) -> None:
    [(loc, kind)] = _problems(
        _with_params("waves", width={"formula": f"1 + {name} * t"})
    )
    assert loc == ("nodes", 0, "params", "width", "formula", 4)
    assert kind == "formula_name_not_here"


@pytest.mark.parametrize("value", [{"follow": "bass", "from": 0, "to": 0.1}, {}])
def test_some_settings_are_plain_only(value: object) -> None:
    [(loc, kind)] = _problems(_with_params("sparks", size=value))
    assert loc == ("nodes", 0, "params", "size")
    assert kind == "not_a_plain_value"


def test_braces_in_a_formula_are_told_as_they_are() -> None:
    with pytest.raises(DescriptionRefused) as refused:
        read_description(_with_params("solid", brightness={"formula": "{reason}"}))
    [problem] = refused.value.problems
    assert problem.kind == "formula_character_not_allowed"
    assert problem.params == {"character": "{"}


def test_a_palette_id_must_exist_only_in_a_request() -> None:
    from ledfx.configuration.fields import (
        EnumSource,
        LiveIds,
        get_enum_source,
        register_enum_source,
    )

    before = get_enum_source("colors")
    register_enum_source(
        "colors", EnumSource(options=list, validate=LiveIds("color", list))
    )
    try:
        document = _with_params("solid", color="col_abcdefghjk")
        assert read_description(document).drawn_nodes
        with pytest.raises(DescriptionRefused) as refused:
            read_description(document, context=RUNTIME_CONTEXT)
    finally:
        register_enum_source("colors", before or EnumSource(options=list))
    [problem] = refused.value.problems
    assert problem.loc == ("nodes", 0, "params", "color")


@pytest.mark.parametrize(
    ("dial", "place"),
    [
        ({"id": "a", "node": "wave", "param": "nothing"}, "param"),
        ({"id": "a", "node": "gone", "param": "width"}, "node"),
        ({"id": "a", "node": "wave", "param": "depth"}, "param"),
        ({"id": "a", "node": "wave", "param": "width"}, "part"),
        ({"id": "a", "node": "wave", "param": "speed", "part": "to"}, "part"),
        ({"id": "A", "node": "wave", "param": "speed"}, "id"),
        ({"id": "brightness", "node": "wave", "param": "speed"}, "id"),
        ({"id": "taken", "node": "wave", "param": "speed"}, "id"),
        ({"id": "a", "node": "wave", "param": "gradient"}, "param"),
    ],
)
def test_a_dial_that_is_wrong(dial: Json, place: str) -> None:
    params = {
        "width": {"follow": "bass", "from": 1, "to": 0.2},
        "depth": {"formula": "x"},
    }
    document = _document(
        _node("wave", "waves", params=params),
        output="wave",
        dials=[{"id": "taken", "node": "wave", "param": "gradient"}, dial],
    )
    assert _places(document) == [("dials", 1, place)]


def test_both_ends_of_a_setting_can_be_dials() -> None:
    width = {"follow": "bass", "from": 1, "to": 0.2}
    dials = [
        {"id": part, "node": "wave", "param": "width", "part": part}
        for part in ("from", "to")
    ]
    wave = _node("wave", "waves", params={"width": width})
    read = read_description(_document(wave, output="wave", dials=dials)).dials
    assert [dial.part for dial in read] == ["from", "to"]


def test_there_are_limits() -> None:
    nodes = [_node(f"n{index}") for index in range(MAX_NODES + 1)]
    read_description(_document(*nodes[:-1]))
    assert _places(_document(*nodes)) == [("nodes",)]

    dials = [
        {"id": f"d{index}", "node": f"n{index}", "param": "color"}
        for index in range(MAX_DIALS + 1)
    ]
    read_description(_document(*nodes[:-1], dials=dials[:-1]))
    assert _places(_document(*nodes[:-1], dials=dials)) == [("dials",)]


def test_only_the_first_problems_are_told() -> None:
    bad = {"formula": "+".join(["bas"] * 50)}
    nodes = [_node(f"n{i}", params={"brightness": bad}) for i in range(MAX_NODES)]
    assert len(_problems(_document(*nodes))) == MAX_PROBLEMS


def test_a_setting_that_is_left_out_can_be_a_dial() -> None:
    dial = {"id": "speed", "node": "a", "param": "speed"}
    document = _document(_node("a", "waves"), output="a", dials=[dial])
    [read] = read_description(document).dials
    assert read.param == "speed"


def test_a_layer_needs_an_image() -> None:
    assert _problems(_document(_node("a", "layer"), output="a")) == [
        (("nodes", 0, "inputs", "image"), "missing")
    ]


def test_what_a_layer_leaves_out() -> None:
    document = _document(
        _node("a"), _node("b", "layer", inputs={"image": "a"}), output="b"
    )
    _image, layer = read_description(document).drawn_nodes
    left_out = {
        "mode": "normal",
        "opacity": 1,
        "invert_mask": False,
        "mask_cutoff": 1,
        "hidden": False,
    }
    assert layer.params.model_dump() == left_out
    schemas = _schemas()
    assert {name: schemas[f"layer.{name}"]["default"] for name in left_out} == left_out


# ---- random documents ------------------------------------------------------

_JUNK: tuple[object, ...] = (
    None,
    True,
    -1,
    1e308,
    float("nan"),
    "",
    "top",
    "\ud800",
    [],
    {},
    {"follow": "kick"},
    {"formula": "("},
    {"formula": None},
    {"id": "top"},
    [[]],
)


def _break_something(value: object, rng: random.Random) -> object:
    """value with one place in it, chosen at random, changed or gone."""
    if isinstance(value, dict) and value and rng.random() < 0.85:
        key = rng.choice(list(value))
        if rng.random() < 0.15:
            return {name: part for name, part in value.items() if name != key}
        return {**value, key: _break_something(value[key], rng)}
    if isinstance(value, list) and value and rng.random() < 0.85:
        index = rng.randrange(len(value))
        return [
            _break_something(part, rng) if place == index else part
            for place, part in enumerate(value)
        ]
    return rng.choice(_JUNK)


def _leads_somewhere(loc: Loc, document: object) -> bool:
    """Whether loc is a place in document, or one that is missing in it. In a
    formula, it is a character."""
    for part in loc:
        if document is None:
            return True
        if isinstance(document, str):
            return isinstance(part, int) and 0 <= part <= len(document)
        if isinstance(document, list):
            if not isinstance(part, int) or part >= len(document):
                return False
            document = document[part]
        elif isinstance(document, dict):
            document = document.get(str(part))
        else:
            return False
    return True


@pytest.mark.parametrize("seed", range(20))
def test_a_broken_document_is_read_or_refused_with_places(seed: int) -> None:
    rng = random.Random(seed)
    refusals = 0
    for _ in range(100):
        document: object = STACK
        for _change in range(rng.randint(1, 4)):
            document = _break_something(document, rng)
        if not isinstance(document, dict):
            continue
        try:
            assert isinstance(read_description(document), Description)
        except DescriptionRefused as refused:
            refusals += 1
            assert refused.problems
            for problem in refused.problems:
                assert problem.message
                assert _leads_somewhere(problem.loc, document), (problem, document)
    assert refusals > 30


# ---- what a client makes its forms from ------------------------------------


def _schemas() -> dict[str, dict[str, object]]:
    return {
        f"{type_id}.{name}": setting
        for type_id, node_type in NODE_TYPES.items()
        for name, setting in node_type.params.model_json_schema()["properties"].items()
    }


def test_every_setting_has_a_title_and_help() -> None:
    for name, schema in _schemas().items():
        assert schema["title"], name
        assert schema["description"], name
        assert "default" in schema, name


def test_a_number_says_its_range_and_how_far_it_varies() -> None:
    assert _schemas()["waves.width"] == {
        "type": "number",
        "minimum": 0.02,
        "maximum": 4,
        "default": 0.5,
        "title": ANY,
        "description": ANY,
        X_VARIES: "time",
        X_PERCENT_OF: 1,
    }
    varies = {name: schema.get(X_VARIES) for name, schema in _schemas().items()}
    assert varies["solid.brightness"] == "pixel"
    assert varies["sparks.size"] == "never"
    assert varies["solid.color"] is None


def test_every_choice_has_a_label_and_help_where_it_needs_it() -> None:
    choices = {name: s for name, s in _schemas().items() if "enum" in s}
    assert set(choices) == {
        "layer.mode",
        "picture.fit",
        "shape.shape",
        "sparks.on",
        "spectrum.color_by",
        "steps.beats",
        "text.font",
    }
    # A number of beats says all there is to say.
    assert X_CHOICE_HELP not in choices["steps.beats"]
    for name, schema in choices.items():
        values, labels = schema["enum"], schema[X_LABELS]
        assert isinstance(values, list)
        assert isinstance(labels, dict)
        assert values
        assert sorted(values) == sorted(labels)
        if name != "steps.beats":
            explained = schema[X_CHOICE_HELP]
            assert isinstance(explained, dict)
            assert sorted(values) == sorted(explained)


def test_the_common_settings_are_those_of_every_effect() -> None:
    assert COMMON_SETTINGS == set(Effect.Config.model_fields)


@pytest.mark.parametrize(
    "name", ["model_config", "model_dump", "as_dict", "copy", "model_post_init"]
)
def test_a_dial_cannot_have_a_name_that_ledfx_uses(name: str) -> None:
    dial = {"id": name, "node": "a", "param": "brightness"}
    document = _document(_node("a"), output="a", dials=[dial])
    assert _places(document) == [("dials", 0, "id")]


def test_no_dial_can_hide_a_part_of_the_settings_class() -> None:
    names = [n for n in dir(SavedEffectConfig) if re.fullmatch("[a-z][a-z0-9_]*", n)]
    assert "model_validate" in names
    for name in names:
        dial = {"id": name, "node": "a", "param": "brightness"}
        document = _document(_node("a"), output="a", dials=[dial])
        assert _places(document) == [("dials", 0, "id")], name


def test_every_source_has_words_for_people() -> None:
    assert SOURCES
    for source in SOURCES.values():
        assert source.label
        assert source.help
