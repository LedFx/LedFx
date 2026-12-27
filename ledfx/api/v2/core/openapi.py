"""Build the OpenAPI 3.2 document for /api/v2 from the bound route table."""

import re
from collections.abc import Sequence
from http import HTTPStatus
from typing import ClassVar

from pydantic import BaseModel, TypeAdapter
from pydantic.json_schema import JsonSchemaMode, JsonSchemaValue
from pydantic_core import to_jsonable_python

from ledfx.api.v2.core.app import V2_PREFIX
from ledfx.api.v2.core.binding import BoundRoute, BuildError
from ledfx.api.v2.core.component_schemas import (
    COMPONENT_REF,
    SchemaInput,
    check_component_names,
    component_schemas,
    summary_and_description,
)
from ledfx.api.v2.core.partial import partial_schema
from ledfx.api.v2.core.problem import Problem
from ledfx.configuration.fields import X_OMIT_DEFAULT
from ledfx.configuration.jsonshape import as_dict
from ledfx.configuration.schema import strip_backend_keys

OPENAPI_VERSION = "3.2.1"
_PROBLEM_REF = "#/components/schemas/Problem"
_PLACEHOLDER = re.compile(r"{([^}/]+)}")
_MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_CONTENT_LANGUAGE = {
    "description": "The language of the texts for people, such as de",
    "schema": {"type": "string"},
}
_NO_CONTENT = frozenset({204, 304})  # RFC 9110: these statuses never carry content
_DEFS_PREFIX = "#/$defs/"
_REF_PREFIX = "#/components/schemas/"


def build_openapi(routes: Sequence[BoundRoute], *, version: str) -> dict[str, object]:
    """The OpenAPI document for routes, deterministic for a given route table.
    Routes declared with in_schema=False are served but left out."""
    return _build(routes, version)[0]


def _build(
    routes: Sequence[BoundRoute], version: str
) -> tuple[dict[str, object], list[SchemaInput]]:
    routes = [r for r in routes if r.spec.in_schema]
    inputs: list[SchemaInput] = [
        ("problem", "serialization", TypeAdapter[object](Problem))
    ]
    for route in routes:
        op = route.operation_id
        if route.params_model is not None:
            for name, field in route.params_model.model_fields.items():
                adapter = TypeAdapter[object](field.rebuild_annotation())
                inputs.append((f"param:{op}:{name}", "validation", adapter))
        if route.body_adapter is not None and not route.body_is_patch:
            inputs.append((f"body:{op}", "validation", route.body_adapter))
        if route.patch_model is not None:
            # Built here so the name check below sees a PATCH body's models too.
            patch = TypeAdapter[object](route.patch_model)
            inputs.append((f"patch:{op}", "validation", patch))
        if route.return_adapter is not None:
            inputs.append((f"return:{op}", "serialization", route.return_adapter))
    schemas, components = component_schemas(inputs)

    paths: dict[str, dict[str, object]] = {}
    for route in routes:
        path = V2_PREFIX + route.spec.path
        paths.setdefault(path, {})[route.spec.method.lower()] = _operation(
            route, schemas, components
        )
    paths, components = _share_open_halves(paths, components)
    paths, components = _hide_request_defaults(paths, components)
    spec: dict[str, object] = {
        "openapi": OPENAPI_VERSION,
        "info": {
            "title": "LedFx API",
            "version": version,
            "description": "A later release can add to this API. Clients must ignore"
            " fields of a response that they do not know, and expect values that are"
            " not in an enum of a response here: new ones are additive. Requests are"
            " strict. The settings in a config belong to the type of the effect, the"
            " device or the integration, and not to this API: a release can add,"
            " rename or remove some, or change their limits, and carries over those"
            " that are stored. GET /api/v2/schemas has those of the running LedFx.",
        },
        "tags": [{"name": tag} for tag in sorted({r.spec.tag for r in routes})],
        "paths": paths,
        "components": {"schemas": components},
    }
    return as_dict(strip_backend_keys(spec)), inputs


def _operation(
    route: BoundRoute,
    schemas: dict[tuple[str, JsonSchemaMode], JsonSchemaValue],
    components: dict[str, JsonSchemaValue],
) -> dict[str, object]:
    spec, op = route.spec, route.operation_id
    placeholders = _PLACEHOLDER.findall(spec.path)
    operation: dict[str, object] = {"operationId": op, "tags": [spec.tag]}
    operation.update(summary_and_description(spec.handler))

    parameters: list[dict[str, object]] = []
    if route.params_model is not None:
        for name, field in route.params_model.model_fields.items():
            schema = dict(schemas[(f"param:{op}:{name}", "validation")])
            in_path = name in placeholders
            if not in_path and not field.is_required():
                default = field.get_default(call_default_factory=True)
                schema["default"] = to_jsonable_python(default)
            param: dict[str, object] = {
                "name": name,
                "in": "path" if in_path else "query",
                "required": in_path or field.is_required(),
                "schema": schema,
            }
            if _is_array(schema):
                param["style"], param["explode"] = "form", True
            parameters.append(param)
    if parameters:
        operation["parameters"] = parameters

    body = _request_body(route, schemas, components)
    if body is not None:
        operation["requestBody"] = body

    responses: dict[str, object] = {}
    returns_none = route.return_type is None or route.return_type is type(None)
    if route.return_adapter is not None:
        answer: dict[str, object] = {
            "description": HTTPStatus(spec.status).phrase,
            "content": {
                "application/json": {
                    "schema": schemas[(f"return:{op}", "serialization")]
                }
            },
        }
        if spec.localised:
            answer["headers"] = {"Content-Language": _CONTENT_LANGUAGE}
        responses[str(spec.status)] = answer
    elif returns_none:  # bind() allows -> None only with status 204 or 202
        responses[str(spec.status)] = {"description": HTTPStatus(spec.status).phrase}
    for code, binary in spec.responses.items():
        entry: dict[str, object] = {"description": HTTPStatus(code).phrase}
        if code not in _NO_CONTENT:
            no_schema: dict[str, object] = {}  # Binary: any bytes of that media type
            entry["content"] = {binary.media_type: no_schema}
        responses[str(code)] = entry
    if spec.etag:
        responses["304"] = {"description": HTTPStatus.NOT_MODIFIED.phrase}
    # 403: the origin policy answers before any route runs. 422: also for a query
    # parameter that the route doesn't have
    problems = {403, 422, 500} | {error.status for error in spec.errors}
    if placeholders:
        problems.add(404)
    if spec.method.upper() in _MUTATING:
        # 413: the body is over the server's size limit. 415: any non-JSON body
        problems |= {400, 409, 413, 415}
    for code in problems:
        responses[str(code)] = {
            "description": HTTPStatus(code).phrase,
            "content": {"application/problem+json": {"schema": {"$ref": _PROBLEM_REF}}},
        }
    operation["responses"] = responses
    return operation


def _request_body(
    route: BoundRoute,
    schemas: dict[tuple[str, JsonSchemaMode], JsonSchemaValue],
    components: dict[str, JsonSchemaValue],
) -> dict[str, object] | None:
    if route.body_param is None:
        return None
    if route.patch_model is not None:
        schema = _add_partial(route.patch_model, components)
    else:
        schema = schemas[(f"body:{route.operation_id}", "validation")]
    return {
        "required": route.body_default is None,
        "content": {route.body_media_type: {"schema": schema}},
    }


def _add_partial(
    model: type[BaseModel], components: dict[str, JsonSchemaValue]
) -> JsonSchemaValue:
    """Register partial_schema(model) as <Name>Partial.

    A $def the partial schema leaves unchanged reuses the existing component
    (an enum, say, or the -Input half of a model pydantic split); only changed
    defs, and defs that refer to one, get a Partial copy.
    """
    raw: JsonSchemaValue = as_dict(_with_component_refs(partial_schema(model)))
    defs: dict[str, JsonSchemaValue] = raw.pop("$defs", {})
    root_name = model.__name__
    if set(raw) == {"$ref"}:  # a recursive model: the root is one of the defs
        root_name = raw["$ref"].removeprefix(_REF_PREFIX)
        raw = defs.pop(root_name)
    defs[root_name] = raw
    existing = {
        name: component
        for name in defs
        if name != root_name
        and (component := _request_component(name, components)) is not None
    }
    reused = {
        name: component
        for name, component in existing.items()
        if components[component] == _with_refs(defs[name], existing)
    }
    changed = set(defs) - set(reused)
    while grew := {
        name
        for name, value in defs.items()
        if name not in changed and not _refs(value).isdisjoint(changed)
    }:
        changed |= grew
    renamed = {other: f"{other}Partial" for other in changed} | {
        other: component for other, component in reused.items() if other not in changed
    }
    for name in changed:
        value = _with_refs(defs[name], renamed)
        if components.setdefault(f"{name}Partial", value) != value:
            raise BuildError(
                f"component name {name + 'Partial'!r} is used by two different schemas"
            )
    return {"$ref": COMPONENT_REF.format(model=f"{root_name}Partial")}


def _with_component_refs(node: object) -> object:
    """node, whose refs name components in place of $defs."""
    if isinstance(node, dict):
        return {key: _with_component_refs(value) for key, value in node.items()}
    if isinstance(node, list):
        return [_with_component_refs(value) for value in node]
    if isinstance(node, str) and node.startswith(_DEFS_PREFIX):
        return _REF_PREFIX + node.removeprefix(_DEFS_PREFIX)
    return node


def _with_refs(schema: JsonSchemaValue, renamed: dict[str, str]) -> JsonSchemaValue:
    """schema with each $ref to a key of renamed pointed at its value, and
    each discriminator mapping target with it. Only those change (a string
    default equal to a ref stays), and each is looked up once (a value is
    never renamed again)."""

    def rewrite(node: object) -> object:
        if isinstance(node, dict):
            return {key: rewrite_entry(key, value) for key, value in node.items()}
        if isinstance(node, list):
            return [rewrite(value) for value in node]
        return node

    def rewrite_entry(key: str, value: object) -> object:
        if key == "$ref":
            return _renamed_ref(value, renamed)
        if key == "discriminator" and isinstance(value, dict):
            mapping = value.get("mapping")
            if isinstance(mapping, dict):
                targets = {
                    tag: _renamed_ref(ref, renamed) for tag, ref in mapping.items()
                }
                return {**value, "mapping": targets}
        return rewrite(value)

    return as_dict(rewrite(schema))


def _renamed_ref(ref: object, renamed: dict[str, str]) -> object:
    if isinstance(ref, str) and ref.startswith(_REF_PREFIX):
        name = ref.removeprefix(_REF_PREFIX)
        if name in renamed:
            return _REF_PREFIX + renamed[name]
    return ref


def _refs(schema: object) -> set[str]:
    """The component names schema's $refs point at."""
    if isinstance(schema, dict):
        found = {
            ref.removeprefix(_REF_PREFIX)
            for key, ref in schema.items()
            if key == "$ref" and isinstance(ref, str) and ref.startswith(_REF_PREFIX)
        }
        return found.union(*(_refs(value) for value in schema.values()))
    if isinstance(schema, list):
        return set().union(*(_refs(value) for value in schema))
    return set()


def _request_component(name: str, components: dict[str, JsonSchemaValue]) -> str | None:
    """The component of a request's def named name: name itself, or name-Input
    when pydantic split the model because a response serializes it
    differently. None when there is neither. The complete copy that partial_schema
    calls <name>__item may be the same as name."""
    name = name.removesuffix("__item")
    for component in (name, f"{name}-Input"):
        if component in components:
            return component
    return None


def _share_open_halves(
    paths: dict[str, dict[str, object]], components: dict[str, JsonSchemaValue]
) -> tuple[dict[str, dict[str, object]], dict[str, JsonSchemaValue]]:
    """paths and components with one component per model that pydantic split
    only because responses are open (#2039).

    Such a model's X-Input is X-Output plus "additionalProperties": false.
    They become one open component, X: a response refers to it as it is,
    and a request closes it where it refers to it, with
    "unevaluatedProperties": false beside the $ref (OpenAPI 3.2 is JSON
    Schema 2020-12, where that sees the properties the $ref declares). A
    model keeps both halves when another schema already has the name X (a
    PATCH body's partial copy, say).
    """
    shared = {
        name.removesuffix(_SPLIT_INPUT)
        for name, schema in components.items()
        if name.endswith(_SPLIT_INPUT)
        and name.removesuffix(_SPLIT_INPUT) not in components
        and _closed_copy_of(schema, components.get(_output_half(name)))
    }
    halves = _SharedHalves(shared)
    merged: dict[str, JsonSchemaValue] = {}
    for name, schema in components.items():
        model = halves.model_of(name)
        if model is None:
            merged[name] = halves.rewrite(schema)
        elif name.endswith(_SPLIT_INPUT):
            merged[model] = halves.rewrite(components[_output_half(name)])
    rewritten = {path: halves.rewrite(item) for path, item in paths.items()}
    return rewritten, merged


def _hide_request_defaults(
    paths: dict[str, dict[str, object]], components: dict[str, JsonSchemaValue]
) -> tuple[dict[str, dict[str, object]], dict[str, JsonSchemaValue]]:
    """paths and components without the defaults of what a request may leave out.

    openapi-typescript takes a property with a default for one that is always
    there, also in a request, so its client would have to send every setting. In
    an answer such a property is always there: where an answer refers to a
    component that requests use too, "required" beside the $ref says so. Not so
    for one that an answer leaves out while it is None (X_OMIT_DEFAULT): its
    default is left out everywhere.
    """
    components = {
        name: _without_omitted_defaults(schema) for name, schema in components.items()
    }
    operations = [as_dict(op) for item in paths.values() for op in item.values()]
    bodies = [op["requestBody"] for op in operations if "requestBody" in op]
    in_requests = _reachable(bodies, components)
    always_answered = {
        name: _with_a_value(components[name])
        for name in in_requests
        if _without_defaults(components[name]) != components[name]
    }
    shown = {
        name: _without_defaults(schema)
        if name in in_requests
        else as_dict(_with_required(schema, always_answered))
        for name, schema in components.items()
    }
    for operation in operations:
        operation["responses"] = _with_required(operation["responses"], always_answered)
    return paths, shown


def _without_omitted_defaults(schema: JsonSchemaValue) -> JsonSchemaValue:
    """schema without the defaults of the properties an answer leaves out while
    they are None."""
    if "properties" not in schema:
        return schema
    properties = {
        name: {key: value for key, value in prop.items() if key != "default"}
        if prop.get(X_OMIT_DEFAULT)
        else prop
        for name, prop in schema["properties"].items()
    }
    return {**schema, "properties": properties}


def _reachable(roots: object, components: dict[str, JsonSchemaValue]) -> set[str]:
    """The components that roots refer to, directly or through others."""
    found: set[str] = set()
    todo = _refs(roots)
    while todo:
        name = todo.pop()
        found.add(name)
        todo |= _refs(components[name]) - found
    return found


def _with_a_value(schema: JsonSchemaValue) -> list[str]:
    """The properties an answer always has: the required, and those with a default."""
    required = schema.get("required", [])
    return [
        name
        for name, prop in as_dict(schema.get("properties")).items()
        if name in required or "default" in as_dict(prop)
    ]


def _without_defaults(schema: JsonSchemaValue) -> JsonSchemaValue:
    """schema without the "default" of any schema in it. A property that is
    itself named default stays."""
    out: JsonSchemaValue = {}
    for key, value in schema.items():
        if key == "properties":
            out[key] = {name: _without_defaults(prop) for name, prop in value.items()}
        elif key in ("anyOf", "oneOf", "allOf"):
            out[key] = [_without_defaults(branch) for branch in value]
        elif key in ("items", "additionalProperties") and isinstance(value, dict):
            out[key] = _without_defaults(value)
        elif key != "default":
            out[key] = value
    return out


def _with_required(node: object, required: dict[str, list[str]]) -> object:
    """node, saying at each $ref to a key of required which properties are there."""
    if isinstance(node, list):
        return [_with_required(value, required) for value in node]
    if not isinstance(node, dict):
        return node
    ref = node.get("$ref")
    if isinstance(ref, str):
        name = ref.removeprefix(_REF_PREFIX)
        if name in required:
            return {"type": "object", "allOf": [node], "required": required[name]}
    return {key: _with_required(value, required) for key, value in node.items()}


_SPLIT_INPUT = "-Input"
_SPLIT_OUTPUT = "-Output"


def _output_half(input_name: str) -> str:
    return input_name.removesuffix(_SPLIT_INPUT) + _SPLIT_OUTPUT


def _closed_copy_of(request: JsonSchemaValue, response: JsonSchemaValue | None) -> bool:
    """Is request exactly response with "additionalProperties": false added?"""
    if response is None or request.get("additionalProperties") is not False:
        return False
    return {k: v for k, v in request.items() if k != "additionalProperties"} == response


class _SharedHalves:
    """Rewrites refs to either half of a shared model to the one component."""

    def __init__(self, models: set[str]) -> None:
        self._models = models

    def model_of(self, name: str) -> str | None:
        """The shared model name is a half of, else None."""
        for suffix in (_SPLIT_INPUT, _SPLIT_OUTPUT):
            model = name.removesuffix(suffix)
            if model != name and model in self._models:
                return model
        return None

    def rewrite(self, node: JsonSchemaValue) -> JsonSchemaValue:
        return as_dict(self._rewrite(node))

    def _rewrite(self, node: object) -> object:
        if isinstance(node, list):
            return [self._rewrite(value) for value in node]
        if not isinstance(node, dict):
            return node
        out: dict[str, object] = {}
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                out[key] = self._shared_ref(value)
                if self._is_request_half(value):
                    out["unevaluatedProperties"] = False
            elif key == "discriminator" and isinstance(value, dict):
                out[key] = self._discriminator(value)
            else:
                out[key] = self._rewrite(value)
        return out

    def _shared_ref(self, ref: str) -> str:
        model = self.model_of(ref.removeprefix(_REF_PREFIX))
        return ref if model is None else _REF_PREFIX + model

    def _is_request_half(self, ref: str) -> bool:
        name = ref.removeprefix(_REF_PREFIX)
        return name.endswith(_SPLIT_INPUT) and self.model_of(name) is not None

    def _discriminator(self, discriminator: dict[str, object]) -> object:
        """A discriminator object with its mapping targets renamed, or a
        property named discriminator, rewritten like any other schema."""
        rewritten = self._rewrite(discriminator)
        mapping = discriminator.get("mapping")
        if not isinstance(rewritten, dict) or not isinstance(mapping, dict):
            return rewritten
        targets = {
            tag: self._shared_ref(ref) if isinstance(ref, str) else ref
            for tag, ref in mapping.items()
        }
        return {**rewritten, "mapping": targets}


def _is_array(schema: JsonSchemaValue) -> bool:
    branches = [schema, *schema.get("anyOf", [])]
    return any(isinstance(b, dict) and b.get("type") == "array" for b in branches)


class _Builtins:
    """The built-in routes' components and component-name table, built once
    per route table (their RouteSpecs are module-level, so the key is stable)."""

    _CACHE: ClassVar[dict[tuple[int, ...], "_Builtins"]] = {}

    def __init__(self, routes: Sequence[BoundRoute], version: str) -> None:
        self.specs = [r.spec for r in routes]  # keeps the ids in the key alive
        spec, inputs = _build(routes, version)
        self.components = _components(spec)
        self.names: dict[str, type] = {}
        check_component_names((a for _, _, a in inputs), self.names)

    @classmethod
    def of(cls, routes: Sequence[BoundRoute], version: str) -> "_Builtins":
        key = tuple(id(r.spec) for r in routes)
        if key not in cls._CACHE:
            cls._CACHE[key] = cls(routes, version)
        return cls._CACHE[key]


def _components(spec: dict[str, object]) -> dict[str, object]:
    return as_dict(as_dict(spec["components"])["schemas"])


_SPECS: dict[tuple[int, ...], tuple[list[object], dict[str, object]]] = {}


def mounted_spec(routes: Sequence[BoundRoute], *, version: str) -> dict[str, object]:
    """build_openapi for a mounted route table, built once per process: every
    mount of the same RouteSpecs (a test suite mounts hundreds) shares it.
    Callers must not mutate the result."""
    key = tuple(id(r.spec) for r in routes)
    if key not in _SPECS:  # the specs ride along so their ids stay unique
        _SPECS[key] = ([r.spec for r in routes], build_openapi(routes, version=version))
    return _SPECS[key][1]


def check_builtins(routes: Sequence[BoundRoute], *, version: str) -> None:
    """Build the built-ins' components (once per route table); raises on a clash."""
    _Builtins.of(routes, version)


def check_extension(
    builtins: Sequence[BoundRoute], extra: Sequence[BoundRoute], *, version: str
) -> None:
    """Raise what build_openapi(builtins + extra) would raise, without
    rebuilding the built-ins' schemas: extra alone is built, then its
    component names are checked against the built-ins'."""
    base = _Builtins.of(builtins, version)
    spec, inputs = _build(extra, version)
    check_component_names((a for _, _, a in inputs), dict(base.names))
    for name, value in _components(spec).items():
        if base.components.get(name, value) != value:
            # One model can differ only by schema mode (an open response in
            # the built-ins, a closed request here); only a combined build
            # names those apart, and it raises on a real clash.
            build_openapi([*builtins, *extra], version=version)
            return
