"""PATCH bodies: Partial[M] binds a Patch[M], the manager applies it."""

import types
from collections.abc import Callable
from dataclasses import dataclass
from typing import (
    TYPE_CHECKING,
    Annotated,
    Generic,
    TypeVar,
    Union,
    get_args,
    get_origin,
)

from pydantic import BaseModel, ValidationError
from pydantic.fields import FieldInfo

from ledfx.api.v2.core.problem import (
    ProblemDetailError,
    ProblemError,
    json_body,
    not_permitted,
    validation_errors,
    validation_problem,
)
from ledfx.api.v2.core.stored import validate_stored
from ledfx.configuration.fields import RUNTIME_CONTEXT
from ledfx.configuration.schema import MarksMadeTitles
from ledfx.messages import Message

M = TypeVar("M", bound=BaseModel)


@dataclass(frozen=True)
class _PartialOf:
    """Annotated metadata: this parameter is a PATCH body for model."""

    model: type[BaseModel]


@dataclass(frozen=True)
class SentWhole:
    """Annotated metadata of a field of M: what a PATCH sends for it takes the place of
    what is stored, and merges into nothing."""


class PatchValidationError(ProblemError):
    """Patch.apply failed. A changed field is the client's error (422, errors
    under "body"); an unchanged stored field that no longer validates is a
    409 conflict naming it (stored_field)."""

    def __init__(
        self, errors: list[ProblemDetailError], stored_field: str | None
    ) -> None:
        self.stored_field = stored_field
        if errors:
            capped = validation_problem(errors)
            super().__init__(
                capped.status,
                capped.suffix,
                capped.told,
                capped.errors,
            )
        else:
            super().__init__(
                409,
                "conflict",
                Message(
                    "stored_setting_not_valid",
                    "Stored field '{setting}' is invalid",
                    setting=str(stored_field),
                ),
            )


class Patch(Generic[M]):
    """A PATCH body: the raw JSON object and the leaf paths it changes."""

    def __init__(
        self,
        model: type[M],
        data: dict[str, object],
        changed: frozenset[tuple[str, ...]],
    ) -> None:
        self.model = model
        self.data = data
        self.changed = changed

    @classmethod
    def parse(cls, model: type[M], raw: bytes) -> "Patch[M]":
        """Parse a body; unknown keys (at any depth) are a 422."""
        data = json_body(raw)
        if not isinstance(data, dict):
            raise validation_problem(
                [
                    ProblemDetailError(
                        loc=["body"], msg="Input should be an object", type="model_type"
                    )
                ]
            )
        errors: list[ProblemDetailError] = []
        changed: set[tuple[str, ...]] = set()
        _walk(model, data, (), errors, changed)
        if errors:
            raise validation_problem(errors)
        return cls(model, data, frozenset(changed))

    def apply(self, current: BaseModel, *, view: type[BaseModel] | None = None) -> M:
        """current merged with this patch, validated strictly as M. current is
        never modified.

        view is M without the request bounds. With it, an unchanged stored
        field that breaks a bound (or a rule between fields) is kept as it is,
        and only a stored field of the wrong type is a 409; a changed field is
        always held to M. In that case the result is built from the view's
        objects without M's checks: callers may read it and model_dump() it,
        nothing more."""
        base: dict[str, object] = current.model_dump(mode="json")
        # Objects that replace a stored non-object (None) are the client's whole.
        replaced: set[tuple[str, ...]] = set()
        merged = _merge(self.model, base, self.data, (), replaced)
        changed = self.changed | replaced
        # FromSource checks only the fields named here, like devices'
        # update_config: every key on a changed path.
        fields = frozenset(key for path in changed for key in path)
        context = {**RUNTIME_CONTEXT, "fields": fields}
        try:
            return validate_stored(self.model, merged, context)
        except ValidationError as err:
            failure = self._error(err, changed)
            if failure.errors or view is None:
                raise failure from None
        # Only unchanged stored fields failed M: they may break a bound.
        try:
            kept = validate_stored(view, merged, context)
        except ValidationError as err:
            raise self._error(err, changed) from None
        return self.model.model_construct(**dict(kept))

    def _error(
        self, err: ValidationError, changed: frozenset[tuple[str, ...]]
    ) -> PatchValidationError:
        errors: list[ProblemDetailError] = []
        stored_field: str | None = None
        for error in validation_errors(err):
            loc = tuple(error.loc)
            if any(_overlaps(loc, path) for path in changed):
                error.loc.insert(0, "body")
                errors.append(error)
            elif stored_field is None:
                stored_field = ".".join(map(str, loc)) or self.model.__name__
        return PatchValidationError(errors, stored_field)


if TYPE_CHECKING:
    # Type checkers see what the handler receives.
    Partial = Patch
else:

    class Partial:
        """Partial[M] as a handler annotation: the body is a Patch[M]."""

        def __class_getitem__(cls, model: type[BaseModel]) -> object:
            return Annotated[Patch[model], _PartialOf(model)]


def partial_model(annotation: object) -> type[BaseModel] | None:
    """M for a Partial[M] annotation, else None."""
    if get_origin(annotation) is Annotated:
        for meta in get_args(annotation)[1:]:
            if isinstance(meta, _PartialOf):
                return meta.model
    return None


_REF = "#/$defs/"
_SCHEMA_MAPS = ("properties", "patternProperties", "$defs")
_SCHEMA_LISTS = ("anyOf", "oneOf", "allOf")
_SCHEMAS = ("additionalProperties", "not", "if", "then", "else")


def _with_mapping(
    discriminator: dict[str, object], renamed: Callable[[str], str]
) -> dict[str, object]:
    """A discriminator whose mapping names renamed refs. A property that is called
    discriminator has no mapping, and stays as it is."""
    mapping = discriminator.get("mapping")
    if not isinstance(mapping, dict):
        return discriminator
    targets = {tag: renamed(ref) for tag, ref in mapping.items()}
    return {**discriminator, "mapping": targets}


def partial_schema(model: type[BaseModel]) -> dict[str, object]:
    """M's validation schema with "required" removed from every object that
    merges, so any subset of fields is a valid body. Array items, one of a
    union with a discriminator, and a field of M that is SentWhole replace
    wholesale (_merge), so each keeps "required"; a $def used both ways gets a
    second, complete copy named <name>__item."""
    schema = model.model_json_schema(schema_generator=MarksMadeTitles)
    defs = schema.pop("$defs", {})
    sent_whole = {
        name: schema["properties"].pop(name)
        for name, field in model.model_fields.items()
        if _is_sent_whole(field)
    }
    needed: dict[tuple[str, bool], object] = {}
    todo: list[tuple[str, bool]] = []

    def walk(node: object, whole: bool) -> object:
        if not isinstance(node, dict):
            return node
        out: dict[str, object] = {}
        for key, value in node.items():
            if key == "required" and isinstance(value, list):
                if whole:
                    out[key] = value
            elif key == "$ref" and isinstance(value, str) and value.startswith(_REF):
                name = value[len(_REF) :]
                if (name, whole) not in needed:
                    needed[(name, whole)] = None
                    todo.append((name, whole))
                out[key] = f"{_REF}{name}__item" if whole else value
            elif key in _SCHEMA_MAPS and isinstance(value, dict):
                out[key] = {k: walk(v, whole) for k, v in value.items()}
            elif key == "discriminator" and isinstance(value, dict):
                # It names the same copies as oneOf beside it.
                out[key] = _with_mapping(value, lambda ref: f"{ref}__item")
            elif key in ("items", "prefixItems"):
                out[key] = (
                    [walk(v, True) for v in value]
                    if isinstance(value, list)
                    else walk(value, True)
                )
            elif key in _SCHEMA_LISTS and isinstance(value, list):
                out[key] = [walk(v, whole or "discriminator" in node) for v in value]
            elif key in _SCHEMAS:
                out[key] = walk(value, whole)
            else:
                out[key] = value
        return out

    result = walk(schema, False)
    assert isinstance(result, dict)
    for name, node in sent_whole.items():
        result["properties"][name] = walk(node, True)
    while todo:
        name, whole = todo.pop()
        needed[(name, whole)] = walk(defs[name], whole)
    # A $def used only inside items needs no suffix.
    merged_names = {name for name, whole in needed if not whole}
    renamed = {
        f"{_REF}{name}__item": f"{_REF}{name}"
        for name, whole in needed
        if whole and name not in merged_names
    }

    def rename(node: object) -> object:
        if isinstance(node, dict):
            out = {
                k: renamed.get(v, v)
                if k == "$ref" and isinstance(v, str)
                else rename(v)
                for k, v in node.items()
            }
            if isinstance(union := out.get("discriminator"), dict):
                out["discriminator"] = _with_mapping(
                    union, lambda ref: renamed.get(ref, ref)
                )
            return out
        if isinstance(node, list):
            return [rename(v) for v in node]
        return node

    if needed:
        result["$defs"] = {
            (name if not whole or name not in merged_names else f"{name}__item"): node
            for (name, whole), node in sorted(needed.items())
        }
    renamed_result = rename(result)
    assert isinstance(renamed_result, dict)
    return renamed_result


def _is_sent_whole(field: FieldInfo) -> bool:
    return any(isinstance(meta, SentWhole) for meta in field.metadata)


def aliased_field(model: type[BaseModel]) -> str | None:
    """ "Model.field" for the first field, here or in a nested model, that
    declares an alias, else None. Patch walks and merges by field name, so
    Partial[M] cannot take aliases."""
    seen: set[type[BaseModel]] = set()
    todo = [model]
    while todo:
        current = todo.pop()
        if current in seen:
            continue
        seen.add(current)
        for name, field in current.model_fields.items():
            if field.alias or field.validation_alias or field.serialization_alias:
                return f"{current.__name__}.{name}"
            if (nested := _model_of(field.annotation)) is not None:
                todo.append(nested)
    return None


def _model_of(annotation: object) -> type[BaseModel] | None:
    """The model a field holds (through Annotated and | None), else None."""
    while get_origin(annotation) is Annotated:
        annotation = get_args(annotation)[0]
    if get_origin(annotation) in (Union, types.UnionType):
        members = [a for a in get_args(annotation) if a is not type(None)]
        return _model_of(members[0]) if len(members) == 1 else None
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    return None


def _walk(
    model: type[BaseModel],
    data: dict[str, object],
    prefix: tuple[str, ...],
    errors: list[ProblemDetailError],
    changed: set[tuple[str, ...]],
) -> None:
    for key, value in data.items():
        path = (*prefix, key)
        field = model.model_fields.get(key)
        if field is None:
            errors.append(not_permitted("body", *path))
            continue
        nested = _model_of(field.annotation)
        if nested is not None and isinstance(value, dict):
            _walk(nested, value, path, errors, changed)
        else:
            changed.add(path)
            if field.discriminator is not None and isinstance(value, dict):
                # All of it is new, so FromSource checks each field in it.
                changed.update((*path, name) for name in value)


def _merge(
    model: type[BaseModel] | None,
    base: dict[str, object],
    patch: dict[str, object],
    prefix: tuple[str, ...],
    replaced: set[tuple[str, ...]],
) -> dict[str, object]:
    """Objects merge recursively; arrays, scalars and null replace, and so does
    one of a union with a discriminator: the fields of another don't fit it. An
    object landing on a non-object, or on a field that is SentWhole, is recorded in
    replaced. model is that of base, or None for an object without one."""
    merged = dict(base)
    for key, value in patch.items():
        old = merged.get(key)
        field = model.model_fields.get(key) if model is not None else None
        if field is not None and field.discriminator is not None:
            merged[key] = value
        elif (
            isinstance(value, dict)
            and isinstance(old, dict)
            and not (field is not None and _is_sent_whole(field))
        ):
            nested = _model_of(field.annotation) if field is not None else None
            merged[key] = _merge(nested, old, value, (*prefix, key), replaced)
        else:
            if isinstance(value, dict):
                replaced.add((*prefix, key))
            merged[key] = value
    return merged


def _overlaps(loc: tuple[str | int, ...], path: tuple[str, ...]) -> bool:
    """An error at loc concerns path if either is a prefix of the other."""
    n = min(len(loc), len(path))
    return loc[:n] == path[:n]
