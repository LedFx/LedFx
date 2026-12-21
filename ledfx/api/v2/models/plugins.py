"""v2 plugin configs: strict, closed variants derived from the plugin models.

Stored configs and v1 keep the open, coercing plugin models; v2
validates against a variant built from each one on first use:
- the same field names, types, defaults and constraints;
- ``extra="forbid"`` and ``strict=True``;
- the type coercions (``coerce(int)``, ``coerce(float)``, ...) dropped, and
  the other before-validators (colours, gradients, fps) kept as
  after-validators, so they still check the strictly typed value;
- strings with no other bound capped at ``MAX_TEXT`` characters.

Nothing here runs at import: this module may load before the plugin
registries. The unions load the plugin registries themselves, the first time
pydantic needs their schema.
"""

import copy
import json
import operator
import types
from collections.abc import Callable, Container, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cache, partial, reduce
from typing import (
    TYPE_CHECKING,
    Annotated,
    Literal,
    NewType,
    Union,
    cast,
    get_args,
    get_origin,
)

from annotated_types import Ge, Le, MaxLen, MinLen
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    GetCoreSchemaHandler,
    ValidationError,
    create_model,
)
from pydantic.fields import FieldInfo
from pydantic.json_schema import SkipJsonSchema
from pydantic_core import (
    CoreSchema,
    PydanticCustomError,
    PydanticUndefined,
    core_schema,
)

from ledfx.api.v2.core.partial import PatchValidationError
from ledfx.api.v2.core.problem import validation_errors, validation_problem
from ledfx.configuration.fields import (
    RUNTIME_CONTEXT,
    Coercion,
    JsonExtra,
    OneOf,
    secret_fields,
)
from ledfx.configuration.plugin import PluginConfig
from ledfx.errors import Invalid
from ledfx.utils import BaseRegistry

PluginKind = Literal["effect", "device", "integration"]

# A class at runtime, and an alias of Annotated to a type checker.
_HIDDEN = cast("type", SkipJsonSchema)
_PREFIX: Mapping[PluginKind, str] = {
    "effect": "Effect",
    "device": "Device",
    "integration": "Integration",
}
_CONFIG = ConfigDict(extra="forbid", strict=True, frozen=True)
# coerce(<one of these>) converts a type; strict validation replaces it.
_TYPE_COERCIONS: tuple[object, ...] = (int, float, str, bool)
MAX_TEXT = 8192
MAX_PIXEL = 1_000_000
MAX_ROWS = 4096
NAME_LIMITS = (MinLen(1), MaxLen(128))
TypeId = Annotated[str, Field(min_length=1, max_length=128)]

_PORT = (Ge(1), Le(65535))
# The bounds v2 adds to the devices' settings, by name. They are at least as
# wide as what any device can use; the device's own model may be stricter.
_DEVICE_LIMITS: Mapping[str, Sequence[object]] = {
    "name": NAME_LIMITS,
    "ip_address": (MaxLen(253),),
    "port": _PORT,
    "udp_port": _PORT,
    "baudrate": (Le(10_000_000),),
    "refresh_rate": (Ge(1), Le(1000)),
    "center_offset": (Ge(-MAX_PIXEL), Le(MAX_PIXEL)),
    "pixel_count": (Le(MAX_PIXEL),),
    "pixels_per_device": (Le(MAX_PIXEL),),
    "panel_count": (Le(MAX_ROWS),),
    "rows": (Le(MAX_ROWS),),
    "matrix_width": (Ge(1), Le(MAX_ROWS)),
    "matrix_height": (Ge(1), Le(MAX_ROWS)),
    "universe": (Le(63999),),
    "universe_size": (Le(512),),
    "channel_offset": (Le(3 * MAX_PIXEL),),
    "starting_addr": (Le(MAX_PIXEL),),
    "openrgb_id": (Le(65535),),
}

# Keys the frontend writes into effect configs that no effect model declares.
# Where they come from:
# - ledfx/configuration/presets.py ignores "advanced", "diag" and
#   "gradient_name" when comparing presets; Effect.Config declares the first two;
# - ledfx/utils.py generate_default_config writes "gradient_name" into presets;
# - the frontend (src/) sends only schema keys, plus "gradient_name" through
#   presets.
UI_ONLY_KEYS: Mapping[str, object] = {
    "gradient_name": Annotated[str, MaxLen(MAX_TEXT)] | None
}


def _strict_metadata(metadata: Sequence[object]) -> list[object]:
    kept: list[object] = []
    for item in metadata:
        if isinstance(item, _HIDDEN):
            continue  # a secret v2 takes, so its schema shows it
        if isinstance(item, BeforeValidator):
            func = item.func
            if isinstance(func, Coercion) and func.target in _TYPE_COERCIONS:
                continue  # a type coercion: strict validation replaces it
            # A check: run it on the strictly typed value.
            item = AfterValidator(func)
        kept.append(item)
    return kept


def _is_text(annotation: object) -> bool:
    """str, str | None, or a NewType of str (the typed ids)."""
    if get_origin(annotation) is Annotated:
        return _is_text(get_args(annotation)[0])
    if get_origin(annotation) in (Union, types.UnionType):
        members = [m for m in get_args(annotation) if m is not type(None)]
        return len(members) == 1 and _is_text(members[0])
    while isinstance(annotation, NewType):
        annotation = annotation.__supertype__
    return annotation is str


def _unbounded_text(info: FieldInfo, metadata: Sequence[object]) -> bool:
    bounded = (MaxLen, OneOf, JsonExtra)
    return _is_text(info.annotation) and not any(
        isinstance(m, bounded) for m in metadata
    )


def _hidden_fields(model: type[BaseModel]) -> set[str]:
    """The settings LedFx finds out itself (a WLED's LED count), which the plugin
    leaves out of its schema."""
    return {
        name
        for name, info in model.model_fields.items()
        if any(isinstance(m, _HIDDEN) for m in info.metadata)
    }


def _model(name: str, fields: Mapping[str, tuple[object, object]]) -> type[BaseModel]:
    # create_model's overloads can't take fields built at runtime
    build = cast("Callable[..., type[BaseModel]]", create_model)
    return build(name, __config__=_CONFIG, __module__=__name__, **fields)


def strict_variant(
    model: type[BaseModel],
    name: str,
    *,
    extra_fields: Mapping[str, object] | None = None,
    limits: Mapping[str, Sequence[object]] | None = None,
    leave_out: Container[str] = (),
    limit_text: bool = True,
) -> type[BaseModel]:
    """model as a strict, closed model called name.

    extra_fields adds optional fields (None by default); limits adds
    constraints (annotated_types) to the named fields; the fields in leave_out
    are left out. limit_text caps a text without a bound of its own at
    MAX_TEXT, for requests."""
    fields: dict[str, tuple[object, object]] = {}
    for field_name, info in model.model_fields.items():
        if field_name in leave_out:
            continue
        # The limits first: pydantic puts one that follows a validator only in
        # the check, not in the schema.
        metadata = [
            *(limits or {}).get(field_name, ()),
            *_strict_metadata(info.metadata),
        ]
        if limit_text and _unbounded_text(info, metadata):
            metadata.insert(0, MaxLen(MAX_TEXT))
        variant = copy.copy(info)
        variant.metadata = metadata
        fields[field_name] = (info.annotation, variant)
    for key, annotation in (extra_fields or {}).items():
        fields.setdefault(key, (annotation, None))
    return _model(name, fields)


@cache
def plugin_variant(
    kind: PluginKind, type_id: str, model: type[PluginConfig]
) -> type[BaseModel]:
    """The v2 variant of a plugin's config model, for requests:
    EffectConfig_<type_id>, DeviceConfig_<type_id> or
    IntegrationConfig_<type_id>. It takes a secret, and nothing else that LedFx
    finds out itself."""
    return strict_variant(
        model,
        f"{_PREFIX[kind]}Config_{type_id}",
        extra_fields=UI_ONLY_KEYS if kind == "effect" else None,
        limits=_DEVICE_LIMITS if kind == "device" else None,
        leave_out=_hidden_fields(model) - secret_fields(model),
    )


@cache
def _plugin_view(
    kind: PluginKind, type_id: str, model: type[PluginConfig]
) -> type[BaseModel]:
    """The v2 variant of a plugin's config model, for answers: without its
    secrets, and without the bounds of a request, so that a stored value beyond
    them is shown as it is. An effect has neither: one variant does for both."""
    if kind == "effect":
        return plugin_variant(kind, type_id, model)
    return strict_variant(
        model,
        f"{_PREFIX[kind]}ConfigView_{type_id}",
        leave_out=_hidden_fields(model) | secret_fields(model),
        limit_text=False,
    )


class UnknownPlugin(BaseModel):
    """A stored plugin whose type is not registered (its module is gone or
    failed to load). Shown as stored; it cannot run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: str
    config: dict[str, object]
    available: Literal[False] = False


def _registry(kind: PluginKind) -> Mapping[str, type[BaseRegistry]]:
    from ledfx.api.v2.core.registry import load_plugin_registries
    from ledfx.devices import Device
    from ledfx.effects import Effect
    from ledfx.integrations import Integration

    load_plugin_registries()  # idempotent: imports the plugin modules once
    base = {"effect": Effect, "device": Device, "integration": Integration}[kind]
    return base.registry()


@cache
def variants(kind: PluginKind) -> Mapping[str, type[BaseModel]]:
    """Every registered plugin's v2 variant, by type id (sorted)."""
    registry = _registry(kind)
    return {
        type_id: plugin_variant(kind, type_id, registry[type_id].config_model())
        for type_id in sorted(registry)
    }


@cache
def _views(kind: PluginKind) -> Mapping[str, type[BaseModel]]:
    """Every registered plugin's settings as v2 shows them, by type id."""
    registry = _registry(kind)
    return {
        type_id: _plugin_view(kind, type_id, registry[type_id].config_model())
        for type_id in variants(kind)
    }


def secrets_set(config: PluginConfig) -> list[str]:
    """The names of config's secrets that have a value. Answers have these in
    place of the values."""
    return sorted(name for name in secret_fields(type(config)) if getattr(config, name))


def registered_variant(
    kind: PluginKind, type_id: str, *, at: tuple[str | int, ...] = ("body",)
) -> type[BaseModel]:
    """The v2 settings model of a registered plugin type; Invalid (422 at the
    type of what the request has at at) for any other."""
    variant = variants(kind).get(type_id)
    if variant is None:
        raise Invalid(f"Unknown {kind} type: {type_id}", loc=(*at, "type"))
    return variant


def _subscript(form: object, key: object) -> object:
    """form[key] for a typing form: Literal[value] with a runtime value is not
    a static type, so the checker is told it is a plain subscript."""
    return cast("Mapping[object, object]", form)[key]


def _literal(value: str) -> object:
    return _subscript(Literal, value)


def _union(members: Sequence[type[BaseModel]]) -> object:
    return reduce(operator.or_, members)


@cache
def state_models(kind: PluginKind) -> Mapping[str, type[BaseModel]]:
    """{type: <Kind>State_<type>}: a model of {type, config} per plugin, for
    answers."""
    return {
        type_id: _model(
            f"{_PREFIX[kind]}State_{type_id}",
            {"type": (_literal(type_id), ...), "config": (view, ...)},
        )
        for type_id, view in _views(kind).items()
    }


@cache
def state_union(kind: PluginKind) -> object:
    """The <Kind>State_<type> models as one union, discriminated by type."""
    union = _union(list(state_models(kind).values()))
    return _subscript(Annotated, (union, Field(discriminator="type")))


@cache
def config_union(kind: PluginKind) -> object:
    """Any <Kind>Config_<type> (no discriminator: configs have no type)."""
    return _union(list(variants(kind).values()))


@cache
def partial_variant(variant: type[BaseModel]) -> type[BaseModel]:
    """variant with every field optional: the same annotations and checks (so
    null stays refused), no null branch in the schema (as Partial[M]). A
    variant with no required field already takes any subset, and is reused
    rather than copied (#2025)."""
    if not any(info.is_required() for info in variant.model_fields.values()):
        return variant
    fields: dict[str, tuple[object, object]] = {}
    for name, info in variant.model_fields.items():
        optional = copy.copy(info)
        # A default_factory, which the schema leaves out: what is not sent
        # keeps its value, and a TypeScript client made from the spec would
        # have to send every setting that shows a default.
        optional.default = PydanticUndefined
        optional.default_factory = lambda: None
        fields[name] = (info.annotation, optional)
    return _model(f"{variant.__name__}_Partial", fields)


@cache
def config_partial_union(kind: PluginKind) -> object:
    """Any subset of the settings of any plugin of this kind (documents a
    PATCH)."""
    return _union([partial_variant(v) for v in variants(kind).values()])


def shown_config(
    kind: PluginKind, type_id: str, config: Mapping[str, object]
) -> BaseModel:
    """The settings of a plugin of a registered type as v2 shows them. Built
    without validation, so an odd stored value is shown as it is rather than
    failing the request; keys its schema does not have are left out, and so are
    secrets."""
    view = _views(kind)[type_id]
    declared = {k: v for k, v in config.items() if k in view.model_fields}
    return view.model_construct(_fields_set=None, **declared)


def effect_state(type_id: str, config: Mapping[str, object]) -> BaseModel:
    """A stored or running effect as v2 shows it: EffectState_<type>, or
    UnknownPlugin when the type is not registered (see shown_config)."""
    model = state_models("effect").get(type_id)
    if model is None:
        return UnknownPlugin(type=type_id, config=dict(config))
    return model.model_construct(
        type=type_id, config=shown_config("effect", type_id, config)
    )


# Pydantic error types for a value outside a bound, as opposed to the wrong type.
_BOUNDS = frozenset(
    {
        "greater_than",
        "greater_than_equal",
        "less_than",
        "less_than_equal",
        "multiple_of",
        "too_short",
        "too_long",
        "string_too_short",
        "string_too_long",
        "string_pattern_mismatch",
        "finite_number",
    }
)


def checked_config(
    variant: type[BaseModel],
    config: Mapping[str, object],
    sent: Mapping[str, object],
    *,
    at: tuple[str | int, ...] = ("body", "config"),
) -> dict[str, object]:
    """Validate config strictly as variant; return the sent settings, as
    validated (colours normalised). A failing sent setting is the client's
    error (422 at its place in the config, which the request has at at). A stored setting of the wrong type is a
    409; one outside its bounds is kept as it is (the response shows it)."""
    # A sent setting that names a virtual (blender's mask) must name one that
    # exists; a stored one is not checked again.
    context = {**RUNTIME_CONTEXT, "fields": frozenset(sent)}
    try:
        valid = variant.model_validate_json(
            json.dumps(config), strict=True, context=context
        )
    except ValidationError as err:
        errors = validation_errors(err, prefix=at)
        name_at = len(at)
        mine = [e for e in errors if len(e.loc) <= name_at or e.loc[name_at] in sent]
        if mine:
            raise PatchValidationError(mine, None) from None
        wrong = [e for e in errors if e.type not in _BOUNDS]
        if wrong:
            stored = ".".join(str(part) for part in wrong[0].loc[1:])
            raise PatchValidationError([], stored) from None
        # Only stored settings are out of bounds: check the rest without them,
        # also without one the variant requires, such as a device's name. No
        # variant has a rule between settings, so the rest cannot fail on a
        # sent key (those are in mine above); a failure is stored.
        beyond = {e.loc[name_at] for e in errors}
        rest = {name: value for name, value in config.items() if name not in beyond}
        try:
            valid = partial_variant(variant).model_validate_json(
                json.dumps(rest), strict=True, context=context
            )
        except ValidationError:
            stored = ".".join(str(part) for part in errors[0].loc[1:])
            raise PatchValidationError([], stored) from None
    values = valid.model_dump()
    # The dump leaves out some settings that are null.
    return {name: values.get(name) for name in sent}


def checked_change(
    variant: type[BaseModel], stored: PluginConfig, sent: Mapping[str, object]
) -> dict[str, object]:
    """checked_config for a change to a plugin's stored settings."""
    declared = {
        name: value
        for name, value in stored.as_dict(mode="json").items()
        if name in variant.model_fields
    }
    return checked_config(variant, {**declared, **sent}, sent)


@contextmanager
def plugin_checks_config() -> Iterator[None]:
    """Hand a checked config to the plugin inside this. Its own model knows more
    than the variant (what a missing setting means, settings that exclude each
    other), so what it refuses is the client's error too: a 422 at
    body.config."""
    try:
        yield
    except ValidationError as err:
        errors = validation_errors(err, prefix=("body", "config"))
        raise validation_problem(errors) from None


@dataclass(frozen=True)
class Lazy:
    """Annotated metadata: the schema of build(), made when pydantic first
    needs it (models using it set defer_build=True), not at import."""

    build: Callable[[], object]

    def __get_pydantic_core_schema__(
        self, source: object, handler: GetCoreSchemaHandler
    ) -> CoreSchema:
        return handler.generate_schema(self.build())


def _json_object(value: object) -> object:
    if not isinstance(value, dict):
        raise PydanticCustomError("model_type", "Input should be an object")
    return value


@dataclass(frozen=True)
class _ObjectDocumentedAs:
    """Annotated metadata: accept any JSON object, document build()'s schema.

    For a config whose model depends on a sibling field (the effect type): the
    handler validates it against that model, so errors name the real fields."""

    build: Callable[[], object]

    def __get_pydantic_core_schema__(
        self, source: object, handler: GetCoreSchemaHandler
    ) -> CoreSchema:
        return core_schema.no_info_plain_validator_function(
            _json_object,
            json_schema_input_schema=handler.generate_schema(self.build()),
        )


if TYPE_CHECKING:
    EffectState = BaseModel
    EffectConfigBody = dict[str, object]
    EffectConfigPatchBody = dict[str, object]
    DeviceConfigBody = dict[str, object]
else:
    EffectState = Annotated[object, Lazy(partial(state_union, "effect"))]
    EffectConfigBody = Annotated[
        dict[str, object], _ObjectDocumentedAs(partial(config_union, "effect"))
    ]
    EffectConfigPatchBody = Annotated[
        dict[str, object], _ObjectDocumentedAs(partial(config_partial_union, "effect"))
    ]
    # Also when adding a device: which settings it needs then depends on what
    # the device tells LedFx itself (a WLED needs an address only).
    DeviceConfigBody = Annotated[
        dict[str, object], _ObjectDocumentedAs(partial(config_partial_union, "device"))
    ]
