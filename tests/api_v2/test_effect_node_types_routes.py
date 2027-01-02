"""GET /effect-node-types: all that a client needs to show the settings of a layer."""

from typing import TypedDict, get_args
from unittest.mock import ANY

import pytest

from ledfx.effect_builder.description import read_description
from ledfx.effect_builder.node_types import NODE_TYPES, BlendMode
from ledfx.effect_builder.sources import SOURCES, SourceKind, SourceName
from tests.api_v2.virtuals_client import Client

Json = dict[str, object]
PATH = "/api/v2/effect-node-types"


class SchemaJson(TypedDict):
    title: str
    type: str
    properties: dict[str, Json]


class InputJson(TypedDict):
    id: str
    name: str
    help: str
    required: bool


class NodeJson(TypedDict):
    type: str
    name: str
    help: str
    suits: str
    inputs: list[InputJson]
    schema: SchemaJson


class SourceJson(TypedDict):
    id: str
    name: str
    help: str
    kind: str
    rise_ms: float
    fall_ms: float


async def _nodes(client: Client) -> dict[str, NodeJson]:
    answer = await (await client.get(PATH)).json()
    return {node["type"]: node for node in answer["nodes"]}


async def test_where_the_speed_can_be_below_0(v2_client: Client) -> None:
    speeds = {
        type_id: node["schema"]["properties"]["speed"]
        for type_id, node in (await _nodes(v2_client)).items()
        if "speed" in node["schema"]["properties"]
    }
    both_ways = {t: s for t, s in speeds.items() if s["minimum"] == -5}
    assert set(both_ways) == {"gradient", "waves", "bars", "text", "picture"}


async def test_every_type_is_there_in_order(v2_client: Client) -> None:
    nodes = await _nodes(v2_client)
    assert list(nodes) == list(NODE_TYPES)
    for type_id, node in nodes.items():
        settings = NODE_TYPES[type_id].params.model_fields
        assert list(node["schema"]["properties"]) == list(settings)
        assert node["name"]
        assert node["help"]
        assert node["suits"] == NODE_TYPES[type_id].suits
        assert (node["schema"]["title"], node["schema"]["type"]) == (
            node["name"],
            "object",
        )


async def test_every_setting_can_be_shown(v2_client: Client) -> None:
    for node in (await _nodes(v2_client)).values():
        assert "description" not in node["schema"]
        for name, setting in node["schema"]["properties"].items():
            where = f"{node['type']}.{name}"
            assert {"title", "description", "default"} <= setting.keys(), where
            if node["type"] == "effect":
                continue  # which one, and its settings are those of its own schema
            assert "type" in setting, where
            if setting["type"] in ("number", "integer"):
                assert {"minimum", "maximum", "x-ledfx-varies"} <= setting.keys(), where
            if "enum" in setting:
                choices = setting["enum"]
                assert isinstance(choices, list)
                labels = setting["x-ledfx-labels"]
                assert isinstance(labels, dict)
                assert set(labels) == set(choices), where


@pytest.mark.parametrize("node_type", NODE_TYPES)
async def test_the_defaults_are_what_a_layer_without_settings_draws_with(
    v2_client: Client, node_type: str
) -> None:
    node = (await _nodes(v2_client))[node_type]
    properties = node["schema"]["properties"]
    bare: Json = {"id": "a", "type": node_type}
    if node["inputs"]:
        bare["inputs"] = {"image": "image"}
    image: Json = {"id": "image", "type": "solid"}
    full = {**bare, "params": {name: p["default"] for name, p in properties.items()}}
    [left_out, sent] = [
        read_description({"version": 1, "nodes": [image, node], "output": "a"})
        for node in (bare, full)
    ]
    assert sent.nodes == left_out.nodes


async def test_a_number_that_can_vary_is_shown_as_a_plain_one(
    v2_client: Client,
) -> None:
    nodes = await _nodes(v2_client)
    assert nodes["waves"]["schema"]["properties"]["width"] == {
        "type": "number",
        "title": ANY,
        "description": ANY,
        "default": 0.5,
        "minimum": 0.02,
        "maximum": 4,
        "x-ledfx-varies": "time",
        "x-ledfx-percent-of": 1,
    }
    sparks = nodes["sparks"]["schema"]["properties"]
    assert "x-ledfx-percent-of" not in sparks["fade_ms"]
    assert sparks["size"]["x-ledfx-varies"] == "never"
    assert sparks["brightness"]["x-ledfx-varies"] == "pixel"


async def test_a_type_says_which_images_it_uses(v2_client: Client) -> None:
    nodes = await _nodes(v2_client)
    assert nodes["waves"]["inputs"] == []
    inputs = nodes["layer"]["inputs"]
    assert [(i["id"], i["required"]) for i in inputs] == [
        ("image", True),
        ("below", False),
        ("mask", False),
    ]
    assert all(i["name"] and i["help"] for i in inputs)
    mode = nodes["layer"]["schema"]["properties"]["mode"]
    assert mode["enum"] == list(get_args(BlendMode))


async def test_the_sources_have_the_times_a_follow_gets(v2_client: Client) -> None:
    sources: list[SourceJson] = (await (await v2_client.get(PATH)).json())["sources"]
    assert [source["id"] for source in sources] == list(get_args(SourceName))
    for source in sources:
        known = next(s for name, s in SOURCES.items() if name == source["id"])
        assert source == {
            "id": source["id"],
            "name": known.label,
            "help": known.help,
            "kind": known.kind,
            "rise_ms": known.rise_ms,
            "fall_ms": known.fall_ms,
        }
        assert source["kind"] in set(SourceKind)
