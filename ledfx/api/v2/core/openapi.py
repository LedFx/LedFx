"""Build the OpenAPI 3.1 document for /api/v2 from the bound route table."""

import inspect
import json
import re
from collections.abc import Iterable, Sequence
from http import HTTPStatus
from typing import ClassVar

from pydantic import BaseModel, TypeAdapter
from pydantic.json_schema import (
    GenerateJsonSchema,
    JsonSchemaMode,
    JsonSchemaValue,
)
from pydantic_core import core_schema, to_jsonable_python
from typing_extensions import override

from ledfx.api.v2.core.app import V2_PREFIX
from ledfx.api.v2.core.binding import BoundRoute, BuildError
from ledfx.api.v2.core.partial import partial_schema
from ledfx.api.v2.core.problem import Problem
from ledfx.configuration.jsonshape import as_dict
from ledfx.configuration.schema import strip_backend_keys

OPENAPI_VERSION = "3.1.0"
_REF = "#/components/schemas/{model}"
_PROBLEM_REF = "#/components/schemas/Problem"
_PLACEHOLDER = re.compile(r"{([^}/]+)}")
_MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_NO_CONTENT = frozenset({204, 304})  # RFC 9110: these statuses never carry content
# Core-schema node types that become named components. A tuple, not a set:
# some nodes' "type" values are dicts, which a set lookup cannot hash.
_NAMED = ("model", "dataclass", "typed-dict", "enum")

_Input = tuple[str, JsonSchemaMode, TypeAdapter[object]]
_REF_PREFIX = "#/components/schemas/"


class _OpenResponses(GenerateJsonSchema):
    """Response schemas stay open: a client that validates a response must not
    reject a field added later. Request schemas stay closed."""

    def _open(self, schema: JsonSchemaValue) -> JsonSchemaValue:
        if self.mode == "serialization" and schema.get("additionalProperties") is False:
            del schema["additionalProperties"]
        return schema

    @override
    def model_schema(self, schema: core_schema.ModelSchema) -> JsonSchemaValue:
        return self._open(super().model_schema(schema))

    @override
    def dataclass_schema(self, schema: core_schema.DataclassSchema) -> JsonSchemaValue:
        return self._open(super().dataclass_schema(schema))

    @override
    def typed_dict_schema(self, schema: core_schema.TypedDictSchema) -> JsonSchemaValue:
        return self._open(super().typed_dict_schema(schema))


def build_openapi(routes: Sequence[BoundRoute], *, version: str) -> dict[str, object]:
    """The OpenAPI document for routes, deterministic for a given route table.
    Routes declared with in_schema=False are served but left out."""
    return _build(routes, version)[0]


def _build(
    routes: Sequence[BoundRoute], version: str
) -> tuple[dict[str, object], list[_Input]]:
    routes = [r for r in routes if r.spec.in_schema]
    inputs: list[_Input] = [("problem", "serialization", TypeAdapter[object](Problem))]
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
    schemas, defs = TypeAdapter.json_schemas(
        inputs, ref_template=_REF, schema_generator=_OpenResponses
    )
    # After json_schemas, which builds every adapter: one over a defer_build
    # model holds a mock core_schema (not a dict) until then.
    _check_component_names(adapter for _, _, adapter in inputs)
    components: dict[str, JsonSchemaValue] = dict(defs.get("$defs", {}))

    paths: dict[str, dict[str, object]] = {}
    for route in routes:
        path = V2_PREFIX + route.spec.path
        paths.setdefault(path, {})[route.spec.method.lower()] = _operation(
            route, schemas, components
        )
    paths, components = _share_open_halves(paths, components)
    spec: dict[str, object] = {
        "openapi": OPENAPI_VERSION,
        "info": {
            "title": "LedFx API",
            "version": version,
            "description": "Clients must ignore unknown fields in responses:"
            " new response fields are additive. Requests are strict.",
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
    summary, _, description = (inspect.getdoc(spec.handler) or "").partition("\n")
    if summary:
        operation["summary"] = summary.strip()
    if description.strip():
        operation["description"] = description.strip()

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
        responses[str(spec.status)] = {
            "description": HTTPStatus(spec.status).phrase,
            "content": {
                "application/json": {
                    "schema": schemas[(f"return:{op}", "serialization")]
                }
            },
        }
    elif returns_none:  # bind() allows -> None only with status 204 or 202
        responses[str(spec.status)] = {"description": HTTPStatus(spec.status).phrase}
    for code, binary in spec.responses.items():
        entry: dict[str, object] = {"description": HTTPStatus(code).phrase}
        if code not in _NO_CONTENT:
            no_schema: dict[str, object] = {}  # Binary: any bytes of that media type
            entry["content"] = {binary.media_type: no_schema}
        responses[str(code)] = entry
    json_body = route.body_param is not None
    # 403: the origin policy answers before any route runs
    problems = {403, 500} | {error.status for error in spec.errors}
    if parameters or json_body:
        problems.add(422)
    if placeholders:
        problems.add(404)
    if spec.method.upper() in _MUTATING:
        problems |= {409, 415}  # 415: any non-JSON body on an unsafe method
    if json_body:
        problems |= {400, 413}  # 413: the body is over the server's size limit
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
    return {"required": True, "content": {"application/json": {"schema": schema}}}


def _add_partial(
    model: type[BaseModel], components: dict[str, JsonSchemaValue]
) -> JsonSchemaValue:
    """Register partial_schema(model) as <Name>Partial.

    A $def the partial schema leaves unchanged reuses the existing component
    (an enum, say, or the -Input half of a model pydantic split); only changed
    defs, and defs that refer to one, get a Partial copy.
    """
    raw = json.loads(json.dumps(partial_schema(model)).replace("#/$defs/", _REF_PREFIX))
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
    return {"$ref": _REF.format(model=f"{root_name}Partial")}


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
    differently. None when there is neither."""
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
    "unevaluatedProperties": false beside the $ref (OpenAPI 3.1 is JSON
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
        _check_component_names((a for _, _, a in inputs), self.names)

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
    _check_component_names((a for _, _, a in inputs), dict(base.names))
    for name, value in _components(spec).items():
        if base.components.get(name, value) != value:
            # One model can differ only by schema mode (an open response in
            # the built-ins, a closed request here); only a combined build
            # names those apart, and it raises on a real clash.
            build_openapi([*builtins, *extra], version=version)
            return


def _check_component_names(
    adapters: Iterable[TypeAdapter[object]], seen: dict[str, type] | None = None
) -> None:
    """pydantic silently renames colliding components, so refuse them.
    seen carries the names already taken (and receives the new ones)."""
    seen = {} if seen is None else seen

    def walk(node: object) -> None:
        if isinstance(node, dict):
            cls = node.get("cls")
            if node.get("type") in _NAMED and isinstance(cls, type):
                other = seen.setdefault(cls.__name__, cls)
                if other is not cls:
                    raise BuildError(
                        f"component name {cls.__name__!r} is used by"
                        f" {_qualname(other)} and {_qualname(cls)}"
                    )
            for value in node.values():
                walk(value)
        elif isinstance(node, (list, tuple)):
            for value in node:
                walk(value)

    for adapter in adapters:
        walk(adapter.core_schema)


def _qualname(cls: type) -> str:
    return f"{cls.__module__}.{cls.__qualname__}"
