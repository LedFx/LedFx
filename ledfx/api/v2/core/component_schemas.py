"""What an API document takes from Python: the named schemas (components) of
pydantic types, and the texts of docstrings. What LedFx sends stays open and
what it takes stays closed."""

import inspect
from collections.abc import Iterable

from pydantic import TypeAdapter
from pydantic.json_schema import JsonSchemaMode, JsonSchemaValue
from pydantic_core import core_schema
from typing_extensions import override

from ledfx.api.v2.core.binding import BuildError
from ledfx.configuration.schema import MarksMadeTitles

COMPONENT_REF = "#/components/schemas/{model}"
# Core-schema node types that become named components. A tuple, not a set:
# some nodes' "type" values are dicts, which a set lookup cannot hash.
_NAMED = ("model", "dataclass", "typed-dict", "enum")

# A name of the caller's choice, validation (taken) or serialization (sent),
# and the type.
SchemaInput = tuple[str, JsonSchemaMode, TypeAdapter[object]]


class _OpenResponses(MarksMadeTitles):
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


def summary_and_description(documented: object) -> dict[str, str]:
    """The first line of a docstring, and the rest of it, where there are any."""
    summary, _, description = (inspect.getdoc(documented) or "").partition("\n")
    texts = {"summary": summary.strip(), "description": description.strip()}
    return {name: text for name, text in texts.items() if text}


def component_schemas(
    inputs: list[SchemaInput],
) -> tuple[
    dict[tuple[str, JsonSchemaMode], JsonSchemaValue], dict[str, JsonSchemaValue]
]:
    """(the schema of each input, by its name and mode, the components they
    refer to). Raises BuildError when two types share a component name."""
    schemas, defs = TypeAdapter.json_schemas(
        inputs, ref_template=COMPONENT_REF, schema_generator=_OpenResponses
    )
    # After json_schemas, which builds every adapter: one over a defer_build
    # model holds a mock core_schema (not a dict) until then.
    check_component_names(adapter for _, _, adapter in inputs)
    return schemas, dict(defs.get("$defs", {}))


def check_component_names(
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
