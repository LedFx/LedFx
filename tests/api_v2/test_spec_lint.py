"""Spec lint: closed request schemas, no empty schemas, bounded inputs, Problem errors.

Response schemas stay open on purpose: new response fields are additive. A
component that requests and responses share is open, and each request closes
it where it refers to it, with unevaluatedProperties: false beside the $ref.

Runs over the spec built with every plugin registry loaded, so later layers'
routes and plugin variants are linted as they land.
"""

import re
from collections.abc import Iterator
from functools import cache
from pathlib import Path

import openapi_spec_validator
import pytest

from ledfx.api.v2.core.registry import build_standalone_spec
from ledfx.configuration.jsonshape import as_dict, as_list

ALLOWLIST_PATH = Path(__file__).with_name("open_schema_allowlist.txt")
PROBLEM_REF = "#/components/schemas/Problem"
_ANNOTATIONS = frozenset(
    {
        "title",
        "description",
        "default",
        "examples",
        "deprecated",
        "readOnly",
        "writeOnly",
        "$comment",
    }
)
# JSON Schema 2020-12 applicators: one subschema, a list, or a map of them.
_ONE = (
    "items",
    "additionalProperties",
    "not",
    "if",
    "then",
    "else",
    "contains",
    "propertyNames",
    "unevaluatedItems",
    "unevaluatedProperties",
)
_MANY = ("anyOf", "oneOf", "allOf", "prefixItems")
_NAMED = ("properties", "patternProperties", "$defs", "dependentSchemas")
_METHODS = ("get", "put", "post", "delete", "patch")

Found = tuple[str, dict[str, object]]  # (JSON pointer, schema)


def _esc(key: str) -> str:
    return key.replace("~", "~0").replace("/", "~1")


def _walk(node: dict[str, object], pointer: str) -> Iterator[Found]:
    """node and every schema below it, with JSON pointers."""
    yield pointer, node
    children: list[Found] = []
    for key in _ONE:
        if isinstance(child := node.get(key), dict):
            children.append((f"{pointer}/{key}", as_dict(child)))
    for key in _MANY:
        for i, child in enumerate(as_list(node.get(key))):
            if isinstance(child, dict):
                children.append((f"{pointer}/{key}/{i}", as_dict(child)))
    for key in _NAMED:
        for name, child in as_dict(node.get(key)).items():
            if isinstance(child, dict):
                children.append((f"{pointer}/{key}/{_esc(name)}", as_dict(child)))
    for child_pointer, child in children:
        yield from _walk(child, child_pointer)


def _operations(spec: dict[str, object]) -> Iterator[Found]:
    for path, item in as_dict(spec.get("paths")).items():
        for method, operation in as_dict(item).items():
            if method in _METHODS:
                yield f"/paths/{_esc(path)}/{method}", as_dict(operation)


_PARAMETER = re.compile(r"/paths/[^/]+/[^/]+/parameters/")  # of a route, not a body


def _input_roots(spec: dict[str, object]) -> Iterator[Found]:
    for pointer, operation in _operations(spec):
        for i, param in enumerate(as_list(operation.get("parameters"))):
            yield (
                f"{pointer}/parameters/{i}/schema",
                as_dict(as_dict(param).get("schema")),
            )
        content = as_dict(as_dict(operation.get("requestBody")).get("content"))
        for media, entry in content.items():
            schema = as_dict(as_dict(entry).get("schema"))
            yield f"{pointer}/requestBody/content/{_esc(media)}/schema", schema


def _all_roots(spec: dict[str, object]) -> Iterator[Found]:
    yield from _input_roots(spec)
    for pointer, operation in _operations(spec):
        for code, response in as_dict(operation.get("responses")).items():
            for media, entry in as_dict(as_dict(response).get("content")).items():
                if "schema" in as_dict(entry):  # Binary content has no schema
                    schema = as_dict(as_dict(entry).get("schema"))
                    yield (
                        f"{pointer}/responses/{code}/content/{_esc(media)}/schema",
                        schema,
                    )
    for name, schema in _components(spec).items():
        yield f"/components/schemas/{_esc(name)}", as_dict(schema)


def _components(spec: dict[str, object]) -> dict[str, object]:
    return as_dict(as_dict(spec.get("components")).get("schemas"))


def _inputs(spec: dict[str, object]) -> Iterator[tuple[str, dict[str, object], bool]]:
    """Every request-input schema, following $refs, with whether the $ref that
    reached it closed it: a site {"$ref": ..., "unevaluatedProperties": false}
    closes the component's top-level object, as a response shares it open.
    Each component is walked once per way it is reached."""
    seen: set[tuple[str, bool]] = set()
    stack: list[tuple[str, dict[str, object], bool]] = [
        (pointer, schema, False) for pointer, schema in _input_roots(spec)
    ]
    while stack:
        root, schema, closed_by_ref = stack.pop()
        for pointer, node in _walk(schema, root):
            ref = node.get("$ref")
            closes = node.get("unevaluatedProperties") is False
            if isinstance(ref, str) and (ref, closes) not in seen:
                seen.add((ref, closes))
                name = ref.removeprefix("#/components/schemas/")
                target = as_dict(_components(spec).get(name))
                stack.append((f"/components/schemas/{_esc(name)}", target, closes))
            yield pointer, node, closed_by_ref and pointer == root


def _types(node: dict[str, object]) -> set[object]:
    kind = node.get("type")
    return set(as_list(kind)) if isinstance(kind, list) else {kind}


def _unbounded(node: dict[str, object]) -> str | None:
    if "enum" in node or "const" in node:
        return None
    types, keys = _types(node), node.keys()
    low, high = {"minimum", "exclusiveMinimum"}, {"maximum", "exclusiveMaximum"}
    if types & {"integer", "number"} and not (low & keys and high & keys):
        return "number without a lower and an upper bound"
    if "string" in types and not {"maxLength", "pattern", "format"} & keys:
        return "string without maxLength, pattern, enum, const or format"
    if "array" in types and "maxItems" not in keys:
        return "array without maxItems"
    return None


def _made_of(node: dict[str, object]) -> Iterator[str]:
    """The components a client must know to know the type of node: those it names
    itself, in a union or as list items. What an object holds can wait."""
    if isinstance(ref := node.get("$ref"), str):
        yield ref.removeprefix("#/components/schemas/")
    parts = [part for key in _MANY for part in as_list(node.get(key))]
    for part in (*parts, node.get("items")):
        if isinstance(part, dict):
            yield from _made_of(as_dict(part))


def _made_of_itself(name: str, components: dict[str, object]) -> bool:
    seen: set[str] = set()
    todo = [name]
    while todo:
        for part in _made_of(as_dict(components.get(todo.pop()))):
            if part == name:
                return True
            if part not in seen:
                seen.add(part)
                todo.append(part)
    return False


def _always_there(schema: dict[str, object], spec: dict[str, object]) -> set[object]:
    """The properties that schema requires: itself, through $ref or in allOf."""
    required = set(as_list(schema.get("required")))
    if isinstance(ref := schema.get("$ref"), str):
        name = ref.removeprefix("#/components/schemas/")
        required |= _always_there(as_dict(_components(spec).get(name)), spec)
    for part in as_list(schema.get("allOf")):
        required |= _always_there(as_dict(part), spec)
    return required


def _tag_that_may_be_left_out(
    node: dict[str, object], spec: dict[str, object]
) -> object | None:
    """The discriminator's property when a branch can be without it and nothing
    says which branch that is."""
    discriminator = as_dict(node.get("discriminator"))
    tag = discriminator.get("propertyName")
    if tag is None or "defaultMapping" in discriminator:
        return None
    branches = [*as_list(node.get("oneOf")), *as_list(node.get("anyOf"))]
    if all(tag in _always_there(as_dict(branch), spec) for branch in branches):
        return None
    return tag


def lint(spec: dict[str, object], allow: frozenset[str]) -> list[str]:
    """Every rule violation in spec, as 'pointer: reason' lines."""
    found: set[str] = set()
    for root, schema in _all_roots(spec):
        for pointer, node in _walk(schema, root):
            if pointer in allow:
                continue
            if all(key in _ANNOTATIONS or key.startswith("x-") for key in node):
                found.add(f"{pointer}: empty schema")
            if tag := _tag_that_may_be_left_out(node, spec):
                found.add(
                    f"{pointer}: {tag} may be left out, so the discriminator needs a "
                    "defaultMapping (OpenAPI 3.2)"
                )
    for pointer, node, closed_by_ref in _inputs(spec):
        if pointer in allow:
            continue
        if "default" in node and not _PARAMETER.match(pointer):
            found.add(
                f"{pointer}: default in a request body (openapi-typescript's "
                "client would have to send it)"
            )
        closed = closed_by_ref or node.get("additionalProperties") is False
        if ("object" in _types(node) or "properties" in node) and not closed:
            found.add(f"{pointer}: open object (additionalProperties is not false)")
        elif why := _unbounded(node):
            found.add(f"{pointer}: {why}")
    components = _components(spec)
    for name in components:
        if _made_of_itself(name, components):
            found.add(
                f"/components/schemas/{_esc(name)}: made of itself, with no object "
                "between (openapi-typescript's output doesn't compile: TS2502)"
            )
    for pointer, operation in _operations(spec):
        for code, response in as_dict(operation.get("responses")).items():
            if code.startswith(("4", "5")):
                content = as_dict(as_dict(response).get("content"))
                schema = as_dict(
                    as_dict(content.get("application/problem+json")).get("schema")
                )
                if schema.get("$ref") != PROBLEM_REF:
                    found.add(f"{pointer}/responses/{code}: not a Problem")
    return sorted(found)


def load_allowlist() -> frozenset[str]:
    """Pointers from the allowlist: one 'pointer<TAB>reason' per line, # comments."""
    lines = ALLOWLIST_PATH.read_text(encoding="utf-8").splitlines()
    entries = [line for line in lines if line.strip() and not line.startswith("#")]
    for entry in entries:
        pointer, _, reason = entry.partition("\t")
        assert pointer.startswith("/") and reason.strip(), (
            f"bad allowlist line: {entry!r}"
        )
    return frozenset(entry.partition("\t")[0] for entry in entries)


@cache
def _spec() -> dict[str, object]:
    return build_standalone_spec()


def test_spec_passes_the_lint() -> None:
    assert lint(_spec(), load_allowlist()) == []


def test_spec_is_valid_openapi() -> None:
    openapi_spec_validator.validate(_spec())


def test_operation_summaries_are_complete_sentences() -> None:
    # The summary is a route docstring's first line: a sentence wrapped onto
    # the next line leaves a fragment here and the rest in the description.
    paths = as_dict(_spec()["paths"])
    fragments = [
        f"{method.upper()} {path}: {as_dict(operation).get('summary')!r}"
        for path, operations in paths.items()
        for method, operation in as_dict(operations).items()
        if not str(as_dict(operation).get("summary", "")).endswith(".")
    ]
    assert fragments == []


def _toy(
    schema: dict[str, object], *, response: dict[str, object] | None = None
) -> dict[str, object]:
    """A one-route spec whose request body is schema."""
    problem = {"application/problem+json": {"schema": {"$ref": PROBLEM_REF}}}
    responses = {"500": response or {"description": "x", "content": problem}}
    body = {"content": {"application/json": {"schema": schema}}}
    return {"paths": {"/t": {"post": {"requestBody": body, "responses": responses}}}}


BODY = "/paths/~1t/post/requestBody/content/application~1json/schema"


@pytest.mark.parametrize(
    ("schema", "expected"),
    [
        ({"title": "Anything"}, f"{BODY}: empty schema"),
        (
            {"type": "object", "properties": {}},
            f"{BODY}: open object (additionalProperties is not false)",
        ),
        (
            {"type": "integer", "minimum": 0},
            f"{BODY}: number without a lower and an upper bound",
        ),
        (
            {"type": "string"},
            f"{BODY}: string without maxLength, pattern, enum, const or format",
        ),
        (
            {"type": "array", "items": {"type": "boolean"}},
            f"{BODY}: array without maxItems",
        ),
        (
            {"type": "boolean", "default": True},
            (
                f"{BODY}: default in a request body (openapi-typescript's client "
                "would have to send it)"
            ),
        ),
    ],
)
def test_each_rule_fires(schema: dict[str, object], expected: str) -> None:
    assert lint(_toy(schema), frozenset()) == [expected]
    assert lint(_toy(schema), frozenset({BODY})) == []


def test_a_body_property_named_parameters_may_have_no_default() -> None:
    inner: dict[str, object] = {
        "type": "object",
        "properties": {"flag": {"type": "boolean", "default": True}},
        "additionalProperties": False,
    }
    body: dict[str, object] = {
        "type": "object",
        "properties": {"parameters": inner},
        "additionalProperties": False,
    }
    [found] = lint(_toy(body), frozenset())
    assert "/parameters/" in found
    assert "default in a request body" in found


def test_a_parameter_of_a_route_may_have_a_default() -> None:
    spec: dict[str, object] = {
        "paths": {
            "/t": {
                "get": {
                    "parameters": [{"schema": {"type": "boolean", "default": True}}]
                }
            }
        }
    }
    assert lint(spec, frozenset()) == []


@pytest.mark.parametrize(
    ("cat", "default", "complaints"),
    [
        ({"required": ["kind"]}, {}, 0),
        ({"allOf": [{"required": ["kind"]}]}, {}, 0),
        ({}, {}, 1),
        ({}, {"defaultMapping": "#/components/schemas/Cat"}, 0),
    ],
)
def test_a_tag_that_may_be_left_out_needs_a_default_mapping(
    cat: dict[str, object], default: dict[str, str], complaints: int
) -> None:
    kind = {"type": "string", "enum": ["cat", "dog"]}
    pet = {"type": "object", "properties": {"kind": kind}}
    closed: dict[str, object] = {**pet, "additionalProperties": False}
    spec = _toy(
        {
            "oneOf": [
                {"$ref": "#/components/schemas/Cat"},
                {"$ref": "#/components/schemas/Dog"},
            ],
            "discriminator": {"propertyName": "kind", **default},
        }
    )
    spec["components"] = {
        "schemas": {"Cat": {**closed, **cat}, "Dog": {**closed, "required": ["kind"]}}
    }
    found = lint(spec, frozenset())
    assert len(found) == complaints
    assert all("kind may be left out" in line for line in found)


def test_bounds_are_checked_through_refs() -> None:
    spec = _toy({"$ref": "#/components/schemas/N"})
    spec["components"] = {"schemas": {"N": {"type": "number", "maximum": 1}}}
    assert lint(spec, frozenset()) == [
        "/components/schemas/N: number without a lower and an upper bound"
    ]


def test_bounded_inputs_pass() -> None:
    bounded: dict[str, object] = {"type": "string", "maxLength": 3}
    assert lint(_toy(bounded), frozenset()) == []


def test_error_responses_must_be_problems() -> None:
    spec = _toy({"type": "boolean"}, response={"description": "x"})
    assert lint(spec, frozenset()) == ["/paths/~1t/post/responses/500: not a Problem"]


OPEN: dict[str, object] = {"type": "object", "properties": {}}


def test_a_ref_site_can_close_an_open_component() -> None:
    spec = _toy({"$ref": "#/components/schemas/O", "unevaluatedProperties": False})
    spec["components"] = {"schemas": {"O": OPEN}}
    assert lint(spec, frozenset()) == []


def test_an_open_component_reached_through_a_plain_ref_is_open() -> None:
    closed: dict[str, object] = {
        "$ref": "#/components/schemas/O",
        "unevaluatedProperties": False,
    }
    plain: dict[str, object] = {"$ref": "#/components/schemas/O"}
    spec = _toy({"anyOf": [closed, plain]})
    spec["components"] = {"schemas": {"O": OPEN}}
    assert lint(spec, frozenset()) == [
        "/components/schemas/O: open object (additionalProperties is not false)"
    ]


def test_a_ref_site_closes_only_the_top_level_object() -> None:
    nested: dict[str, object] = {"type": "object", "properties": {"inner": OPEN}}
    spec = _toy({"$ref": "#/components/schemas/O", "unevaluatedProperties": False})
    spec["components"] = {"schemas": {"O": nested}}
    inner = "/components/schemas/O/properties/inner"
    assert lint(spec, frozenset()) == [
        f"{inner}: open object (additionalProperties is not false)"
    ]


def _refers_to(name: str) -> dict[str, object]:
    return {"$ref": f"#/components/schemas/{name}"}


def test_a_component_may_hold_itself_only_inside_an_object() -> None:
    a_list: dict[str, object] = {"type": "array", "items": _refers_to("Other")}
    a_map: dict[str, object] = {
        "type": "object",
        "additionalProperties": _refers_to("Map"),
    }
    spec = _toy({"type": "boolean"})
    spec["components"] = {
        "schemas": {
            "List": {"anyOf": [{"type": "string"}, a_list]},
            "Other": _refers_to("List"),
            "Map": {"anyOf": [{"type": "string"}, a_map]},
        }
    }
    broken = [line.partition(":")[0] for line in lint(spec, frozenset())]
    assert broken == ["/components/schemas/List", "/components/schemas/Other"]


def test_response_objects_may_stay_open() -> None:
    spec = _toy({"type": "boolean"})
    open_object: dict[str, object] = {"type": "object", "properties": {}}
    responses = as_dict(as_dict(as_dict(spec["paths"])["/t"])["post"])["responses"]
    as_dict(responses)["200"] = {
        "description": "x",
        "content": {"application/json": {"schema": open_object}},
    }
    assert lint(spec, frozenset()) == []
