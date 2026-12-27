"""The OpenAPI builder, one rule per test, on a toy router."""

import json
import os
import subprocess
import sys
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient
from jsonschema import Draft202012Validator
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_serializer
from pydantic.json_schema import JsonDict

from ledfx.api.v2.core import app as app_module
from ledfx.api.v2.core.app import API_VERSION, OPENAPI_KEY, mount_v2
from ledfx.api.v2.core.binding import BuildError, bind
from ledfx.api.v2.core.openapi import build_openapi
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Binary, Router
from ledfx.configuration.fields import X_REQUIRED, FromSource
from ledfx.configuration.jsonshape import as_dict, as_list
from ledfx.errors import Unavailable
from tests.test_utilities.fake_ledfx import fake_ledfx

REPO = Path(__file__).resolve().parents[2]
ToyId = Annotated[str, StringConstraints(min_length=1, max_length=128)]
PROBLEM = {
    "content": {
        "application/problem+json": {"schema": {"$ref": "#/components/schemas/Problem"}}
    }
}


class Mode(StrEnum):
    SOLID = "solid"
    FADE = "fade"


class ToyConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pixel_count: int = Field(ge=1, le=4096)
    mode: Mode = Mode.SOLID


class ToyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=64)
    config: ToyConfig


class Toy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(max_length=128)
    name: str = Field(max_length=64)
    config: ToyConfig
    source: Annotated[str, FromSource("virtuals")] = ""
    legacy: int = Field(0, json_schema_extra={X_REQUIRED: True})


class Stamp(BaseModel):
    """Validates an int, serializes a string: two components."""

    model_config = ConfigDict(extra="forbid")
    at_ms: int = Field(ge=0, le=10**12)

    @field_serializer("at_ms")
    def _as_text(self, value: int) -> str:
        return str(value)


router = Router(tag="toys")


@router.get("/toys")
async def list_toys(
    sort: Literal["name", "id"], tag: list[str] | None = None, limit: int = 10
) -> list[Toy]:
    """List toys.

    In manager order, filtered by tag.
    """
    return []


@router.post("/toys", status=201)
async def create_toy(body: ToyCreate) -> Toy:
    """Create a toy."""
    raise NotImplementedError


@router.get("/toys/{toy_id}", errors=[Unavailable])
async def get_toy(toy_id: ToyId) -> Toy:
    raise NotImplementedError


@router.patch("/toys/{toy_id}")
async def update_toy(toy_id: ToyId, body: Partial[ToyCreate]) -> Toy:
    raise NotImplementedError


@router.delete("/toys/{toy_id}", status=204)
async def delete_toy(toy_id: ToyId) -> None:
    return None


@router.get("/toys/{toy_id}/photo", responses={200: Binary("image/png")})
async def get_photo(toy_id: ToyId, request: web.Request) -> web.Response:
    raise NotImplementedError


@router.put("/stamps")
async def put_stamp(body: Stamp) -> Stamp:
    return body


SPEC = build_openapi([bind(spec) for spec in router.routes], version="9.9.9")


def _op(path: str, method: str) -> dict[str, object]:
    return as_dict(as_dict(as_dict(SPEC["paths"]).get("/api/v2" + path)).get(method))


RED: JsonDict = {"default": "red"}


def _schemas(spec: dict[str, object] = SPEC) -> dict[str, object]:
    return as_dict(as_dict(spec["components"]).get("schemas"))


def _json_schema(entry: object) -> object:
    content = as_dict(as_dict(entry).get("content"))
    return as_dict(content.get("application/json")).get("schema")


def test_document_header() -> None:
    assert SPEC["openapi"] == "3.2.1"
    info = as_dict(SPEC["info"])
    assert (info["title"], info["version"]) == ("LedFx API", "9.9.9")
    promises = str(info["description"])
    assert "ignore fields of a response that they do not know" in promises
    assert "expect values that are not in an enum of a response" in promises
    assert SPEC["tags"] == [{"name": "toys"}]


def test_operations_are_named_and_described_by_their_handler() -> None:
    assert set(as_dict(SPEC["paths"])) == {
        "/api/v2/toys",
        "/api/v2/toys/{toy_id}",
        "/api/v2/toys/{toy_id}/photo",
        "/api/v2/stamps",
    }
    listing = _op("/toys", "get")
    assert listing["operationId"] == "list_toys"
    assert listing["tags"] == ["toys"]
    assert listing["summary"] == "List toys."
    assert listing["description"] == "In manager order, filtered by tag."
    create = _op("/toys", "post")
    assert create["summary"] == "Create a toy."
    assert "description" not in create
    assert "summary" not in _op("/toys/{toy_id}", "get")


def test_query_parameters() -> None:
    assert _op("/toys", "get")["parameters"] == [
        {
            "name": "sort",
            "in": "query",
            "required": True,
            "schema": {"enum": ["name", "id"], "type": "string"},
        },
        {
            "name": "tag",
            "in": "query",
            "required": False,
            "schema": {
                "anyOf": [
                    {"type": "array", "items": {"type": "string"}},
                    {"type": "null"},
                ],
                "default": None,
            },
            "style": "form",
            "explode": True,
        },
        {
            "name": "limit",
            "in": "query",
            "required": False,
            "schema": {"type": "integer", "default": 10},
        },
    ]


def test_path_parameters_are_required() -> None:
    assert _op("/toys/{toy_id}", "get")["parameters"] == [
        {
            "name": "toy_id",
            "in": "path",
            "required": True,
            "schema": {"type": "string", "minLength": 1, "maxLength": 128},
        }
    ]


def test_json_body_references_its_component() -> None:
    assert _op("/toys", "post")["requestBody"] == {
        "required": True,
        "content": {
            "application/json": {"schema": {"$ref": "#/components/schemas/ToyCreate"}}
        },
    }


def test_patch_body_is_the_partial_schema() -> None:
    body = as_dict(_op("/toys/{toy_id}", "patch")["requestBody"])
    assert _json_schema(body) == {"$ref": "#/components/schemas/ToyCreatePartial"}
    partial = as_dict(_schemas()["ToyCreatePartial"])
    assert "required" not in partial
    config = as_dict(as_dict(partial["properties"])["config"])
    assert config == {"$ref": "#/components/schemas/ToyConfigPartial"}
    assert "required" not in as_dict(_schemas()["ToyConfigPartial"])
    # the full models keep theirs
    assert as_dict(_schemas()["ToyConfig"])["required"] == ["pixel_count"]


def test_success_responses() -> None:
    created = as_dict(_op("/toys", "post")["responses"])["201"]
    assert _json_schema(created) == {"$ref": "#/components/schemas/Toy"}
    listed = as_dict(_op("/toys", "get")["responses"])["200"]
    assert _json_schema(listed) == {
        "type": "array",
        "items": {"$ref": "#/components/schemas/Toy"},
    }
    deleted = as_dict(_op("/toys/{toy_id}", "delete")["responses"])["204"]
    assert deleted == {"description": "No Content"}
    photo = as_dict(_op("/toys/{toy_id}/photo", "get")["responses"])["200"]
    assert photo == {"description": "OK", "content": {"image/png": {}}}


@pytest.mark.parametrize(
    ("path", "method", "codes"),
    [
        ("/toys", "get", {"200", "403", "422", "500"}),
        ("/toys", "post", {"201", "400", "403", "409", "413", "415", "422", "500"}),
        ("/toys/{toy_id}", "get", {"200", "403", "404", "422", "500", "503"}),
        (
            "/toys/{toy_id}",
            "patch",
            {"200", "400", "403", "404", "409", "413", "415", "422", "500"},
        ),
        (
            "/toys/{toy_id}",
            "delete",
            {"204", "400", "403", "404", "409", "413", "415", "422", "500"},
        ),
        ("/toys/{toy_id}/photo", "get", {"200", "403", "404", "422", "500"}),
        ("/stamps", "put", {"200", "400", "403", "409", "413", "415", "422", "500"}),
    ],
)
def test_error_responses_are_problems(path: str, method: str, codes: set[str]) -> None:
    responses = as_dict(_op(path, method)["responses"])
    assert set(responses) == codes
    for code, response in responses.items():
        if code >= "400":
            assert as_dict(response)["content"] == PROBLEM["content"], code


def test_problem_component_is_always_present() -> None:
    empty = build_openapi([], version="0")
    assert {"Problem", "ProblemDetailError"} <= set(_schemas(empty))
    assert empty["paths"] == {}
    assert empty["tags"] == []


def test_models_that_serialize_differently_get_input_and_output_components() -> None:
    assert {"Stamp-Input", "Stamp-Output"} <= set(_schemas())
    assert "Stamp" not in _schemas()
    stamp = _op("/stamps", "put")
    body = as_dict(stamp["requestBody"])
    assert _json_schema(body) == {"$ref": "#/components/schemas/Stamp-Input"}
    ok = as_dict(stamp["responses"])["200"]
    assert _json_schema(ok) == {"$ref": "#/components/schemas/Stamp-Output"}


def test_backend_keys_are_stripped_and_markers_kept() -> None:
    assert X_REQUIRED not in json.dumps(SPEC)
    source = as_dict(as_dict(as_dict(_schemas()["Toy"])["properties"])["source"])
    assert source["x-ledfx-enum-source"] == "virtuals"


def test_two_models_with_one_component_name_are_refused() -> None:
    class A:
        class Item(BaseModel):
            # Deferred: its adapter holds a mock core schema until built.
            model_config = ConfigDict(defer_build=True)
            x: int

    class B:
        class Item(BaseModel):
            y: int

    clash = Router(tag="clash")

    @clash.post("/clash")
    async def clash_items(body: A.Item) -> B.Item:
        raise NotImplementedError

    with pytest.raises(BuildError, match="'Item'"):
        build_openapi([bind(spec) for spec in clash.routes], version="0")


def test_an_extension_whose_component_clashes_is_skipped(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A clashing extension router is logged and skipped."""

    class SystemInfo(BaseModel):  # the name of the built-in GET /system model
        model_config = ConfigDict(extra="forbid")
        other: int

    clash = Router(tag="clash")

    @clash.get("/clash")
    async def get_clash() -> SystemInfo:
        raise NotImplementedError

    builtins, _ = app_module.discover_routers()
    monkeypatch.setattr(app_module, "discover_routers", lambda: (builtins, [clash]))
    app = web.Application()
    mount_v2(app, fake_ledfx())
    assert "Skipping v2 extension router 'clash'" in caplog.text
    assert "/api/v2/clash" not in as_dict(app[OPENAPI_KEY].spec["paths"])
    assert "/api/v2/system" in as_dict(app[OPENAPI_KEY].spec["paths"])


def test_an_extension_taking_a_builtin_response_model_as_a_body_is_mounted(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The built-ins answer with SystemInfo (an open response schema); an
    extension taking it as a request body gets a closed one. A combined build
    names them apart, so this is no clash and the extension is mounted."""
    from ledfx.api.v2.models.system import SystemInfo

    echo = Router(tag="echo")

    @echo.post("/echo", status=204)
    async def post_echo(body: SystemInfo) -> None:
        raise NotImplementedError

    builtins, _ = app_module.discover_routers()
    monkeypatch.setattr(app_module, "discover_routers", lambda: (builtins, [echo]))
    app = web.Application()
    mount_v2(app, fake_ledfx())
    assert "Skipping v2 extension router" not in caplog.text
    assert "/api/v2/echo" in as_dict(app[OPENAPI_KEY].spec["paths"])


SNIPPETS = {
    "toy": "from tests.api_v2.test_openapi import SPEC as spec",
    "standalone": (
        "from ledfx.api.v2.core.registry import build_standalone_spec\n"
        "spec = build_standalone_spec()"
    ),
}


@pytest.mark.timeout(120)
@pytest.mark.parametrize("snippet", list(SNIPPETS.values()), ids=list(SNIPPETS))
def test_spec_is_stable_across_hash_seeds(snippet: str) -> None:
    code = f"import json, sys\n{snippet}\nsys.stdout.write(json.dumps(spec, sort_keys=True))"
    outputs = [
        subprocess.run(
            [sys.executable, "-c", code],
            cwd=REPO,
            env={**os.environ, "PYTHONHASHSEED": seed},
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        ).stdout
        for seed in ("0", "1")
    ]
    assert outputs[0]
    assert outputs[0] == outputs[1]


async def test_mount_stores_the_spec(
    v2_client: TestClient[web.Request, web.Application],
) -> None:
    spec = v2_client.app[OPENAPI_KEY].spec
    assert "/api/v2/system" in as_dict(spec["paths"])
    assert as_dict(spec["info"])["version"] == API_VERSION


def test_a_model_split_only_by_openness_is_one_component() -> None:
    schemas = _schemas()
    assert "ToyConfig" in schemas
    assert not {"ToyConfig-Input", "ToyConfig-Output"} & set(schemas)
    assert "additionalProperties" not in as_dict(schemas["ToyConfig"])
    in_request = as_dict(as_dict(schemas["ToyCreate"])["properties"])["config"]
    assert in_request == {
        "$ref": "#/components/schemas/ToyConfig",
        "unevaluatedProperties": False,
    }
    in_response = as_dict(as_dict(schemas["Toy"])["properties"])["config"]
    assert as_dict(in_response)["allOf"] == [{"$ref": "#/components/schemas/ToyConfig"}]


def test_a_request_shows_no_default_and_an_answer_says_what_it_always_has() -> None:
    schemas = _schemas()
    properties = as_dict(as_dict(schemas["ToyConfig"])["properties"])
    assert properties["mode"] == {"$ref": "#/components/schemas/Mode"}
    assert as_dict(schemas["ToyConfig"])["required"] == ["pixel_count"]
    in_response = as_dict(as_dict(schemas["Toy"])["properties"])["config"]
    assert as_dict(in_response)["required"] == ["pixel_count", "mode"]
    # Only answers have this one, so it keeps its default.
    source = as_dict(as_dict(schemas["Toy"])["properties"])["source"]
    assert as_dict(source)["default"] == ""


def test_defaults_inside_a_union_and_a_list_are_hidden_too() -> None:
    class Dot(BaseModel):
        model_config = ConfigDict(extra="forbid")
        size: Annotated[int, Field(ge=1)] | Annotated[str, Field(max_length=9)] = 1
        colors: list[Annotated[str, Field(max_length=9, json_schema_extra=RED)]] = []
        name: Annotated[str, Field(json_schema_extra=RED)] | None = None

    dots = Router(tag="dots")

    @dots.put("/dot")
    async def put_dot(body: Dot) -> Dot:
        return body

    spec = build_openapi([bind(route) for route in dots.routes], version="1")
    assert "default" not in json.dumps(_schemas(spec)["Dot"])
    # The answer is the request's own model, and has every setting.
    put = as_dict(as_dict(as_dict(spec["paths"])["/api/v2/dot"])["put"])
    answer = as_dict(_json_schema(as_dict(put["responses"])["200"]))
    assert answer["required"] == ["size", "colors", "name"]


def test_a_request_field_named_default_stays() -> None:
    class Rule(BaseModel):
        model_config = ConfigDict(extra="forbid")
        default: int = Field(3, ge=0, le=9)

    rules = Router(tag="rules")

    @rules.put("/rule", status=204)
    async def put_rule(body: Rule) -> None:
        return None

    spec = build_openapi([bind(route) for route in rules.routes], version="1")
    properties = as_dict(as_dict(_schemas(spec)["Rule"])["properties"])
    assert as_dict(properties["default"])["maximum"] == 9
    assert "default" not in as_dict(properties["default"])


def _dangling_refs(spec: dict[str, object]) -> list[str]:
    """Every $ref in spec that names no component."""
    names = set(_schemas(spec))
    text = json.dumps(spec)
    prefix = '"$ref": "#/components/schemas/'
    refs = {part.split('"', 1)[0] for part in text.split(prefix)[1:]}
    return sorted(refs - names)


def test_a_model_is_not_shared_under_a_name_another_schema_has() -> None:
    class Part(BaseModel):
        model_config = ConfigDict(extra="forbid")
        x: int

    class PartPartial(BaseModel):
        """Named like Part's partial copy; split only because responses are open."""

        model_config = ConfigDict(extra="forbid")
        y: int

    class Holder(BaseModel):
        model_config = ConfigDict(extra="forbid")
        part: Part
        items: list[PartPartial] = []

    holders = Router(tag="holders")

    @holders.patch("/holders/{holder_id}")
    async def update_holder(holder_id: ToyId, body: Partial[Holder]) -> Holder:
        raise NotImplementedError

    spec = _spec_for(holders)
    schemas = _schemas(spec)
    # PartPartial is Part's partial copy; the model of that name keeps both halves.
    assert "required" not in as_dict(schemas["PartPartial"])
    assert as_dict(schemas["PartPartial-Input"])["required"] == ["y"]
    assert "PartPartial-Output" in schemas
    assert _dangling_refs(spec) == []


def test_a_field_named_discriminator_is_rewritten_like_any_other() -> None:
    class Leaf(BaseModel):
        model_config = ConfigDict(extra="forbid")
        x: int

    class Box(BaseModel):
        model_config = ConfigDict(extra="forbid")
        discriminator: Leaf

    boxes = Router(tag="boxes")

    @boxes.post("/boxes")
    async def create_box(body: Box) -> Box:
        raise NotImplementedError

    spec = _spec_for(boxes)
    box = as_dict(_schemas(spec)["Box-Input"])
    assert as_dict(box["properties"])["discriminator"] == {
        "$ref": "#/components/schemas/Leaf",
        "unevaluatedProperties": False,
    }
    assert _dangling_refs(spec) == []


def _validator(schema: object) -> Draft202012Validator:
    """schema as JSON Schema 2020-12, its $refs resolved in SPEC."""
    return Draft202012Validator({**as_dict(schema), "components": SPEC["components"]})


def test_a_shared_component_keeps_requests_strict_and_responses_open() -> None:
    created = _op("/toys", "post")
    request = _validator(_json_schema(created["requestBody"]))
    response = _validator(_json_schema(as_dict(created["responses"])["201"]))
    config = {"pixel_count": 1}
    extra = {"pixel_count": 1, "mode": "solid", "glow": True}

    assert request.is_valid({"name": "a", "config": config})
    assert not request.is_valid({"name": "a", "config": extra})
    assert response.is_valid({"id": "t", "name": "a", "config": extra, "glow": 1})
    assert not response.is_valid({"id": "t", "name": "a", "config": config})


def test_response_schemas_are_open_and_request_schemas_closed() -> None:
    schemas = _schemas()
    assert "additionalProperties" not in as_dict(schemas["Toy"])
    assert "additionalProperties" not in as_dict(schemas["Problem"])
    assert as_dict(schemas["ToyCreate"])["additionalProperties"] is False
    assert as_dict(schemas["ToyCreatePartial"])["additionalProperties"] is False


def test_a_partial_reuses_defs_it_leaves_unchanged() -> None:
    assert "Mode" in _schemas()
    assert "ModePartial" not in _schemas()
    config = as_dict(_schemas()["ToyConfigPartial"])
    mode = as_dict(as_dict(config["properties"])["mode"])
    assert '#/components/schemas/Mode"' in json.dumps(mode)


def _spec_for(router: Router) -> dict[str, object]:
    return build_openapi([bind(spec) for spec in router.routes], version="0")


def test_a_partial_reuses_an_unchanged_def_split_into_input_and_output() -> None:
    class StampPair(BaseModel):
        model_config = ConfigDict(extra="forbid")
        first: Stamp
        second: Stamp

    class StampLog(BaseModel):
        model_config = ConfigDict(extra="forbid")
        pairs: list[StampPair] = []

    logs = Router(tag="logs")

    @logs.patch("/logs/{log_id}")
    async def update_log(log_id: ToyId, body: Partial[StampLog]) -> StampLog:
        raise NotImplementedError

    schemas = _schemas(_spec_for(logs))
    # Array items keep "required", so the partial leaves StampPair (and the
    # Stamp in it) unchanged: they are the request's components, not copies.
    assert {"StampPair-Input", "Stamp-Input", "Stamp-Output"} <= set(schemas)
    assert not {"StampPairPartial", "StampPartial"} & set(schemas)
    partial = as_dict(schemas["StampLogPartial"])
    pairs = as_dict(as_dict(partial["properties"])["pairs"])
    assert pairs["items"] == {"$ref": "#/components/schemas/StampPair-Input"}


def test_a_partial_rewrites_only_refs_and_each_ref_once() -> None:
    class Part(BaseModel):
        model_config = ConfigDict(extra="forbid")
        x: int

    class PartPartial(BaseModel):
        """Named like Part's partial copy, and split into -Input/-Output."""

        model_config = ConfigDict(extra="forbid")
        y: int

        @field_serializer("y")
        def _as_text(self, value: int) -> str:
            return str(value)

    class Holder(BaseModel):
        model_config = ConfigDict(extra="forbid")
        part: Part
        items: list[PartPartial] = []
        note: str = Field("", examples=["#/components/schemas/PartPartial"])

    holders = Router(tag="holders")

    @holders.patch("/holders/{holder_id}")
    async def update_holder(holder_id: ToyId, body: Partial[Holder]) -> Holder:
        raise NotImplementedError

    schemas = _schemas(_spec_for(holders))
    properties = as_dict(as_dict(schemas["HolderPartial"])["properties"])
    # Part becomes PartPartial; that ref is not then taken for the split model.
    assert properties["part"] == {"$ref": "#/components/schemas/PartPartial"}
    assert "required" not in as_dict(schemas["PartPartial"])
    items = as_dict(properties["items"])
    assert items["items"] == {"$ref": "#/components/schemas/PartPartial-Input"}
    # A string that looks like a ref is a value, not a ref.
    note = as_dict(properties["note"])
    assert note["examples"] == ["#/components/schemas/PartPartial"]


def test_the_mapping_of_a_union_in_a_partial_names_what_one_of_names() -> None:
    """Whole, also where a kind of the union is merged elsewhere in the body."""

    class Cat(BaseModel):
        model_config = ConfigDict(extra="forbid")
        kind: Literal["cat"]
        lives: int

    class Dog(BaseModel):
        model_config = ConfigDict(extra="forbid")
        kind: Literal["dog"]
        tricks: int

    class Envelope(BaseModel):
        model_config = ConfigDict(extra="forbid")
        pet: Annotated[Cat | Dog, Field(discriminator="kind")]
        merged: Cat

    envelopes = Router(tag="envelopes")

    @envelopes.patch("/envelopes/{envelope_id}")
    async def update_envelope(envelope_id: ToyId, body: Partial[Envelope]) -> Envelope:
        raise NotImplementedError

    schemas = _schemas(_spec_for(envelopes))
    properties = as_dict(as_dict(schemas["EnvelopePartial"])["properties"])
    pet, merged = as_dict(properties["pet"]), as_dict(properties["merged"])
    mapping = as_dict(as_dict(pet["discriminator"])["mapping"])
    assert [as_dict(one)["$ref"] for one in as_list(pet["oneOf"])] == [
        mapping["cat"],
        mapping["dog"],
    ]
    for kind, field in (("cat", "lives"), ("dog", "tricks")):
        whole = as_dict(schemas[str(mapping[kind]).rsplit("/", 1)[-1]])
        assert whole["required"] == ["kind", field]
    assert merged["$ref"] not in mapping.values()
    assert "required" not in as_dict(schemas[str(merged["$ref"]).rsplit("/", 1)[-1]])


def test_two_models_with_one_name_in_a_patch_body_are_refused() -> None:
    class A:
        class Item(BaseModel):
            x: int = 0

    class B:
        class Item(BaseModel):
            y: int = 0

    class Holder(BaseModel):
        a: A.Item = A.Item()
        b: B.Item = B.Item()

    clash = Router(tag="clash")

    @clash.patch("/h/{h_id}", status=204)
    async def patch_h(h_id: str, body: Partial[Holder]) -> None:
        return None

    with pytest.raises(BuildError, match="'Item'"):
        _spec_for(clash)


def test_a_recursive_model_under_partial_builds() -> None:
    class Node(BaseModel):
        name: str = ""
        children: list["Node"] = []

    rec = Router(tag="rec")

    @rec.patch("/nodes/{node_id}")
    async def patch_node(node_id: str, body: Partial[Node]) -> Node:
        raise NotImplementedError

    schemas = _schemas(_spec_for(rec))
    schema = as_dict(schemas["NodePartial"])
    assert "required" not in schema
    # Array items replace wholesale, so children are whole Nodes, as another
    # request sends them: the component that recurses into itself.
    item = "#/components/schemas/Node-Input"
    assert item in json.dumps(schema)
    assert item in json.dumps(schemas["Node-Input"])


def test_a_clash_between_builtins_is_not_blamed_on_extensions(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    class A:
        class Item(BaseModel):
            x: int

    class B:
        class Item(BaseModel):
            y: int

    one, two, ext = Router(tag="one"), Router(tag="two"), Router(tag="ext")

    @one.get("/one")
    async def get_one() -> A.Item:
        raise NotImplementedError

    @two.get("/two")
    async def get_two() -> B.Item:
        raise NotImplementedError

    @ext.get("/ext")
    async def get_ext() -> int:
        return 1

    monkeypatch.setattr(app_module, "discover_routers", lambda: ([one, two], [ext]))
    with pytest.raises(BuildError, match="'Item'"):
        mount_v2(web.Application(), fake_ledfx())
    assert "Skipping" not in caplog.text
