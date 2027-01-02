"""v2 plugin configs: strict, closed variants derived from the plugin models.

Stored configs and v1 keep the open, coercing plugin models; v2
validates against a variant built from each one on first use:
- the same field names, types, defaults and constraints;
- ``extra="forbid"`` and ``strict=True``;
- the type coercions (``coerce(int)``, ``coerce(float)``, ...) dropped, and
  the other before-validators (colors, gradients, fps) kept as
  after-validators, so they still check the strictly typed value;
- strings with no other bound capped at ``MAX_TEXT`` characters.

Nothing here runs at import: this module may load before the plugin
registries. The unions load the plugin registries themselves, the first time
pydantic needs their schema.
"""

import copy
import operator
import types
from collections.abc import Callable, Container, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cache, partial, reduce
from typing import (
    TYPE_CHECKING,
    Annotated,
    Literal,
    NewType,
    Protocol,
    Self,
    Union,
    cast,
    get_args,
    get_origin,
)
from weakref import WeakKeyDictionary

from annotated_types import Ge, Le, MaxLen, MinLen
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    GetCoreSchemaHandler,
    GetJsonSchemaHandler,
    ValidationError,
    create_model,
)
from pydantic.fields import FieldInfo
from pydantic.json_schema import JsonSchemaValue, SkipJsonSchema
from pydantic_core import (
    CoreSchema,
    PydanticCustomError,
    PydanticUndefined,
    core_schema,
)
from typing_extensions import TypeAliasType, TypeForm

from ledfx.api.v2.core.message import as_params
from ledfx.api.v2.core.partial import PatchValidationError
from ledfx.api.v2.core.problem import (
    ProblemDetailError,
    validation_errors,
    validation_problem,
)
from ledfx.api.v2.core.stored import validate_stored
from ledfx.api.v2.models.names import NAME_RULES
from ledfx.configuration.fields import (
    REQUIRED_WHEN_ERROR,
    RUNTIME_CONTEXT,
    Coercion,
    JsonExtra,
    OneOf,
    RequiredWhen,
    secret_fields,
)
from ledfx.configuration.models import HUB_SETTINGS, EffectPart
from ledfx.configuration.plugin import PluginConfig
from ledfx.devices.addresses import empty_text_as_no_host, host_as_typed
from ledfx.effects.utils.words import font_now
from ledfx.errors import Invalid, unknown_type
from ledfx.ids import IdKind, id_pattern
from ledfx.left_out_secrets import secrets_to_send_again
from ledfx.utilities.security_utils import address_without_login, is_host
from ledfx.utils import BaseRegistry

if TYPE_CHECKING:
    from ledfx.effects import EffectRegistry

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
TypeId = Annotated[str, Field(min_length=1, max_length=128)]


def _host_alone(address: str) -> str:
    """A login in the address would be a secret; a port or a scheme there never
    works."""
    if not is_host(address):
        raise PydanticCustomError(
            "not_a_host",
            "must be a host name or an IP address, and nothing else: the port has a "
            "setting of its own",
        )
    return address


_PORT = (Ge(1), Le(65535))
# The bounds v2 adds to the devices' settings, by name. They are at least as
# wide as what any device can use; the device's own model may be stricter.
_DEVICE_LIMITS: Mapping[str, Sequence[object]] = {
    "name": NAME_RULES,
    "ip_address": (MaxLen(253), BeforeValidator(host_as_typed)),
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
_INTEGRATION_LIMITS: Mapping[str, Sequence[object]] = {
    "name": NAME_RULES,
    "ip_address": (
        MaxLen(253),
        BeforeValidator(host_as_typed),
        AfterValidator(_host_alone),
    ),
    "port": _PORT,
    # The first part of every MQTT topic. A stored one may be empty (it is by
    # default in v1), and is kept until it is changed.
    "topic": (MinLen(1),),
}
_LIMITS: Mapping[PluginKind, Mapping[str, Sequence[object]]] = {
    "effect": {},
    "device": _DEVICE_LIMITS,
    "integration": _INTEGRATION_LIMITS,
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
            if func in (empty_text_as_no_host, font_now):
                kept.append(item)  # "" stays a way to say null, and an old font works
                continue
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


def _empty_for_null(value: str | None) -> str:
    return "" if value is None else value


def _has_unusable_default(info: FieldInfo, limits: Sequence[object]) -> bool:
    """Whether the default is an empty text that limits refuse, or that is no
    name."""
    return info.default == "" and (
        limits is NAME_RULES or any(isinstance(limit, MinLen) for limit in limits)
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
    limits: Mapping[str, Sequence[object]] | None = None,
    leave_out: Container[str] = (),
    limit_text: bool = True,
) -> type[BaseModel]:
    """model as a strict, closed model called name.

    limits adds constraints (annotated_types) to the named fields, and a field
    whose default they refuse is required; the fields in leave_out are left out.
    A secret takes null, which clears it. limit_text caps a text without a bound
    of its own at MAX_TEXT, for requests."""
    fields: dict[str, tuple[object, object]] = {}
    secrets = secret_fields(model)
    for field_name, info in model.model_fields.items():
        if field_name in leave_out:
            continue
        # The limits first: pydantic puts one that follows a validator only in
        # the check, not in the schema.
        field_limits = (limits or {}).get(field_name, ())
        metadata = [*field_limits, *_strict_metadata(info.metadata)]
        if limit_text and _unbounded_text(info, metadata):
            metadata.insert(0, MaxLen(MAX_TEXT))
        annotation: object = info.annotation
        if field_name in secrets and annotation is str:
            annotation = str | None
            metadata.append(AfterValidator(_empty_for_null))
        variant = copy.copy(info)
        variant.metadata = metadata
        if _has_unusable_default(info, field_limits):
            variant.default = PydanticUndefined
        if any(isinstance(item, RequiredWhen) for item in metadata):
            variant.validate_default = True  # leaving it out is refused too
        fields[field_name] = (annotation, variant)
    return _model(name, fields)


def settings_of_hub(kind: PluginKind, type_id: str) -> frozenset[str]:
    """The settings that a device's bridge or server has for it. v2 shows them there,
    and has none of them in the device's config."""
    return HUB_SETTINGS.get(type_id, frozenset()) if kind == "device" else frozenset()


@cache
def plugin_variant(
    kind: PluginKind, type_id: str, model: type[PluginConfig]
) -> type[BaseModel]:
    """The v2 variant of a plugin's config model, for requests:
    EffectConfig_<type_id>, DeviceConfig_<type_id> or
    IntegrationConfig_<type_id>. It takes a secret, and nothing else that LedFx
    finds out itself or that a hub has."""
    return strict_variant(
        model,
        f"{_PREFIX[kind]}Config_{type_id}",
        limits=_LIMITS[kind],
        leave_out=(_hidden_fields(model) - secret_fields(model))
        | settings_of_hub(kind, type_id),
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
        leave_out=_hidden_fields(model)
        | secret_fields(model)
        | settings_of_hub(kind, type_id),
        limit_text=False,
    )


class UnknownPlugin(BaseModel):
    """A stored plugin whose type is not registered (its module is gone or
    failed to load). Shown as stored; it cannot run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: str
    config: dict[str, object]
    available: Literal[False] = False


class SavedEffectSettings(BaseModel):
    """The settings of a saved effect: brightness, flip, mirror and its dials.
    GET /schemas/effect/{its id} says which."""

    model_config = ConfigDict(extra="allow", frozen=True)


class SavedEffectState(BaseModel):
    """An effect that people built, by the id it is saved under."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Annotated[str, Field(pattern=id_pattern(IdKind.SAVED_EFFECT))]
    config: SavedEffectSettings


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


def secrets_of(kind: PluginKind, type_id: str, model: type[PluginConfig]) -> list[str]:
    """The names of a plugin's secrets, without those that a hub has."""
    return sorted(secret_fields(model) - settings_of_hub(kind, type_id))


def secrets_set(kind: PluginKind, type_id: str, config: PluginConfig) -> list[str]:
    """The names of config's secrets that have a value. Answers have these in
    place of the values."""
    names = secrets_of(kind, type_id, type(config))
    return [name for name in names if getattr(config, name)]


def registered_variant(
    kind: PluginKind, type_id: str, *, at: tuple[str | int, ...] = ("body",)
) -> type[BaseModel]:
    """The v2 settings model of a registered plugin type; Invalid (422 at the
    type of what the request has at at) for any other."""
    variant = variants(kind).get(type_id)
    if variant is None:
        raise Invalid(unknown_type(kind, type_id), loc=(*at, "type"))
    return variant


# Weak: a saved effect gets a new model with each change.
_SAVED_VARIANTS: WeakKeyDictionary[type[BaseModel], type[BaseModel]] = (
    WeakKeyDictionary()
)


def effect_variant(
    type_id: str, effects: "EffectRegistry", *, at: tuple[str | int, ...] = ("body",)
) -> type[BaseModel]:
    """registered_variant for an effect type, also a saved one."""
    saved = effects.saved_type(type_id)
    if saved is None:
        return registered_variant("effect", type_id, at=at)
    model = saved.config_model()
    variant = _SAVED_VARIANTS.get(model)
    if variant is None:
        variant = strict_variant(model, f"EffectConfig_{type_id}")
        _SAVED_VARIANTS[model] = variant
    return variant


def _subscript(form: object, key: object) -> TypeForm[object]:
    """form[key] for a typing form: Literal[value] with a runtime value is not
    a static type, so the checker is told it is a plain subscript."""
    return cast("Mapping[object, TypeForm[object]]", form)[key]


def literal_of(value: str) -> TypeForm[object]:
    return _subscript(Literal, value)


def _union(members: Sequence[type[BaseModel]]) -> TypeForm[object]:
    return reduce(operator.or_, members)


@cache  # every answer with an effect asks, and _registry reads the disk
def _parts_of(kind: PluginKind, type_id: str) -> Sequence[str]:
    """The names of what an effect of this type can run itself."""
    from ledfx.effects import Effect

    plugin = _registry(kind)[type_id]
    return tuple(plugin.PARTS) if issubclass(plugin, Effect) else ()


@cache
def _states_without_parts(kind: PluginKind) -> Mapping[str, type[BaseModel]]:
    return {
        type_id: _model(
            f"{_PREFIX[kind]}State_{type_id}",
            {"type": (literal_of(type_id), ...), "config": (view, ...)},
        )
        for type_id, view in _views(kind).items()
        if not _parts_of(kind, type_id)
    }


@cache
def _part_state() -> TypeForm[object]:
    """Any effect that another one can run itself: one without parts."""
    built_in = _union(list(_states_without_parts("effect").values()))
    by_type = _subscript(Annotated, (built_in, Field(discriminator="type")))
    members = (by_type, SavedEffectState, UnknownPlugin)
    # A name for the union, so that the document has it once.
    named = cast("Callable[[str, object], TypeForm[object]]", TypeAliasType)
    return named("EffectPartState", _subscript(Union, members))


@cache
def _parts_view(type_id: str) -> type[BaseModel]:
    """The parts of an effect as v2 shows them: each by its name, null where no effect
    is chosen."""
    part = _subscript(Union, (_part_state(), None))
    names = _parts_of("effect", type_id)
    return _model(f"EffectParts_{type_id}", {name: (part, ...) for name in names})


@cache
def state_models(kind: PluginKind) -> Mapping[str, type[BaseModel]]:
    """{type: <Kind>State_<type>}: a model of {type, config} per plugin, for
    answers. An effect that can run others itself has parts too."""
    plain = _states_without_parts(kind)
    return {
        type_id: plain[type_id]
        if type_id in plain
        else _model(
            f"{_PREFIX[kind]}State_{type_id}",
            {
                "type": (literal_of(type_id), ...),
                "config": (view, ...),
                "parts": (_parts_view(type_id), ...),
            },
        )
        for type_id, view in _views(kind).items()
    }


class StoredPlugin(Protocol):
    """An entry of config.json: a DeviceEntry or an IntegrationEntry."""

    @property
    def id(self) -> str: ...

    type: str
    config: dict[str, object]


class PluginNotLoaded(BaseModel):
    """What v2 shows of a stored device or integration that LedFx could not
    load."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    name: str
    type: str
    available: Literal[False]

    @classmethod
    def of(cls, entry: StoredPlugin) -> Self:
        return cls(
            id=entry.id, name=shown_name(entry), type=entry.type, available=False
        )


def shown_name(entry: StoredPlugin) -> str:
    """The name in an entry, whose settings may be anything."""
    name = entry.config.get("name")
    return name if isinstance(name, str) else entry.id


def _refers_to(shared: type[BaseModel]) -> type:
    """A base for a model that also derives from shared: the JSON Schema of an
    answer then has a reference to shared in place of its fields, so that a
    client has a name for what the models have in common."""
    # handler makes a reference only of a schema inside the one it gets.
    to_refer_to = core_schema.chain_schema([shared.__pydantic_core_schema__])

    class RefersToShared:
        @classmethod
        def __get_pydantic_json_schema__(
            cls, schema: CoreSchema, handler: GetJsonSchemaHandler
        ) -> JsonSchemaValue:
            reference = handler(schema)
            own = handler.resolve_ref_schema(reference)
            if own.get("additionalProperties") is False:
                return reference  # closed: it has to name every field itself
            theirs = shared.model_fields
            own["allOf"] = [handler(to_refer_to)]
            own["properties"] = {
                name: prop
                for name, prop in own["properties"].items()
                if name not in theirs
            }
            own["required"] = [name for name in own["required"] if name not in theirs]
            return reference

    return RefersToShared


@cache
def loaded_models(
    kind: PluginKind, shared: type[BaseModel]
) -> Mapping[str, type[BaseModel]]:
    """{type: <Kind>_<type>}: a model per plugin with its type, its config and
    the fields of shared, which every loaded one of this kind has."""
    # create_model's overloads take no base that isn't a model
    build = cast("Callable[..., type[BaseModel]]", create_model)
    return {
        type_id: build(
            f"{_PREFIX[kind]}_{type_id}",
            __base__=(_refers_to(shared), state, shared),
            __module__=__name__,
        )
        for type_id, state in state_models(kind).items()
    }


def loaded_or_not(
    kind: PluginKind, shared: type[BaseModel], not_loaded: type[PluginNotLoaded]
) -> TypeForm[object]:
    """Any of loaded_models(kind, shared), discriminated by type, or
    not_loaded."""
    loaded = _union(list(loaded_models(kind, shared).values()))
    by_type = _subscript(Annotated, (loaded, Field(discriminator="type")))
    return _subscript(Union, (by_type, not_loaded))


@cache
def state_union(kind: PluginKind) -> TypeForm[object]:
    """The <Kind>State_<type> models as one union, discriminated by type."""
    union = _union(list(state_models(kind).values()))
    return _subscript(Annotated, (union, Field(discriminator="type")))


def _effect_state_union() -> TypeForm[object]:
    return _subscript(Union, (state_union("effect"), SavedEffectState))


def _effect_part_state() -> TypeForm[object]:
    return _part_state()


def _effect_config_union() -> TypeForm[object]:
    return _subscript(Union, (config_union("effect"), SavedEffectSettings))


def _effect_config_partial_union() -> TypeForm[object]:
    return _subscript(Union, (config_partial_union("effect"), SavedEffectSettings))


@cache
def config_union(kind: PluginKind) -> TypeForm[object]:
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
        if optional.is_required():
            optional.default = None
        fields[name] = (info.annotation, optional)
    return _model(f"{variant.__name__}_Partial", fields)


@cache
def config_partial_union(kind: PluginKind) -> TypeForm[object]:
    """Any subset of the settings of any plugin of this kind (documents a
    PATCH)."""
    return _union([partial_variant(v) for v in variants(kind).values()])


def shown_config(
    kind: PluginKind, type_id: str, config: Mapping[str, object]
) -> BaseModel:
    """The settings of a plugin of a registered type as v2 shows them. Built
    without validation, so an odd stored value is shown as it is rather than
    failing the request; keys its schema does not have are left out, and so are
    secrets. An integration's address is its host alone, as v1 stores one with a
    login in it: empty when the two can't be told apart."""
    view = _views(kind)[type_id]
    declared = {k: v for k, v in config.items() if k in view.model_fields}
    if kind == "integration" and "ip_address" in declared:
        declared["ip_address"] = address_without_login(str(declared["ip_address"]))
    return view.model_construct(_fields_set=None, **declared)


def effect_state(
    type_id: str,
    config: Mapping[str, object],
    effects: "EffectRegistry",
    parts: Mapping[str, EffectPart] | None = None,
) -> BaseModel:
    """A stored or running effect as v2 shows it: EffectState_<type>,
    SavedEffectState, or UnknownPlugin when there is no such type (see
    shown_config). parts are those it runs itself."""
    saved = effects.saved_type(type_id)
    if saved is not None:
        settings = effects.fitting(type_id, config)
        fields = saved.config_model().model_fields
        shown = {name: settings[name] for name in fields if name in settings}
        return SavedEffectState(
            type=type_id, config=SavedEffectSettings.model_validate(shown)
        )
    model = state_models("effect").get(type_id)
    if model is None:
        return UnknownPlugin(type=type_id, config=dict(config))
    shown = shown_config("effect", type_id, config)
    names = _parts_of("effect", type_id)
    if not names:
        return model.model_construct(type=type_id, config=shown)
    states = {
        name: effect_state(part.type, part.config, effects)
        for name, part in (parts or {}).items()
    }
    of_all = _parts_view(type_id).model_construct(
        _fields_set=None, **{name: states.get(name) for name in names}
    )
    return model.model_construct(type=type_id, config=shown, parts=of_all)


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
        "not_a_host",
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
    validated (colors normalised). A failing sent setting is the client's
    error (422 at its place in the config, which the request has at at), and so is
    one that a sent setting makes necessary. A stored setting of the wrong type is
    a 409; one outside its bounds is kept as it is (the response shows it)."""
    # A sent setting that names a virtual (blender's mask) must name one that
    # exists; a stored one is not checked again.
    context = {**RUNTIME_CONTEXT, "fields": frozenset(sent)}
    try:
        valid = validate_stored(variant, config, context)
    except ValidationError as err:
        errors = validation_errors(err, prefix=at)
        name_at = len(at)
        # The stored settings go together, so one that is missing now is missing
        # because of what was sent.
        made_necessary = {
            e["loc"][0] for e in err.errors() if e["type"] == REQUIRED_WHEN_ERROR
        }
        mine = [
            e
            for e in errors
            if len(e.loc) <= name_at
            or e.loc[name_at] in sent
            or e.loc[name_at] in made_necessary
        ]
        if mine:
            raise PatchValidationError(mine, None) from None
        wrong = [e for e in errors if e.type not in _BOUNDS]
        if wrong:
            stored = ".".join(str(part) for part in wrong[0].loc[1:])
            raise PatchValidationError([], stored) from None
        # Only stored settings are out of bounds: check the rest without them,
        # also without one the variant requires, such as a device's name. The
        # rest cannot fail on a sent key (those are in mine above); a failure
        # is stored.
        beyond = {e.loc[name_at] for e in errors}
        rest = {name: value for name, value in config.items() if name not in beyond}
        try:
            valid = validate_stored(partial_variant(variant), rest, context)
        except ValidationError:
            stored = ".".join(str(part) for part in errors[0].loc[1:])
            raise PatchValidationError([], stored) from None
    values = valid.model_dump()
    # The dump leaves out some settings that are null.
    return {name: values.get(name) for name in sent}


class EffectPartBody(BaseModel):
    """An effect that another one is to run itself. Settings left out take their
    defaults."""

    model_config = ConfigDict(extra="forbid", frozen=True, defer_build=True)

    type: TypeId
    config: "EffectConfigBody | None" = None
    available: bool = Field(
        True, description="Ignored. An effect whose type is gone answers false"
    )


def checked_part(
    sent: EffectPartBody,
    name: str,
    of_type: str,
    effects: "EffectRegistry",
    *,
    at: tuple[str | int, ...] = ("body",),
) -> EffectPart:
    """sent for the part name of an effect of of_type, checked as effect settings are;
    the request has it at at."""
    variant = effect_variant(sent.type, effects, at=at)
    settings = sent.config or {}
    config = checked_config(variant, settings, settings, at=(*at, "config"))
    part = EffectPart(type=sent.type, config=config)
    return effects.checked_part(of_type, name, part, at=at)


@cache
def _effect_parts_body() -> TypeForm[object]:
    """Closed, so with the parts that any effect can have."""
    names = {
        name: None
        for of_type in variants("effect")
        for name in _parts_of("effect", of_type)
    }
    each = (_subscript(Union, (EffectPartBody, None)), None)
    model = _model("EffectPartsBody", dict.fromkeys(names, each))
    return cast("TypeForm[object]", model)


def checked_parts(
    sent: "EffectPartsBody | None",
    of_type: str,
    effects: "EffectRegistry",
    *,
    at: tuple[str | int, ...] = ("body", "parts"),
) -> dict[str, EffectPart]:
    """checked_part for each one that isn't null."""
    return {
        name: checked_part(part, name, of_type, effects, at=(*at, name))
        for name, part in sent_parts(sent).items()
    }


def sent_parts(sent: "EffectPartsBody | None") -> dict[str, EffectPartBody]:
    """Those that aren't null, by name."""
    return {
        name: part for name, part in (sent or ()) if isinstance(part, EffectPartBody)
    }


def checked_new_config(
    variant: type[BaseModel], sent: Mapping[str, object]
) -> dict[str, object]:
    """checked_config for a new plugin: all its settings, the defaults
    included. One that must be sent and is not is the client's error too."""
    return checked_config(
        variant, sent, {**dict.fromkeys(variant.model_fields), **sent}
    )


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


def refuse_settings_of_hub(type_id: str, sent: Mapping[str, object]) -> None:
    """A device type that v2 once gave an address and a login of its own: a 422 at
    each of them that says where they are now."""
    errors = [
        ProblemDetailError(
            loc=["body", "config", name],
            msg="The bridge or server has this for the device: hub_id names it",
            type="setting_of_hub",
        )
        for name in sorted(settings_of_hub("device", type_id) & sent.keys())
    ]
    if errors:
        raise validation_problem(errors)


def check_secrets_came_along(
    stored: PluginConfig, changes: Mapping[str, object]
) -> None:
    """Refuse a change of an integration's address, or one that switches TLS off,
    without its secrets: a 422 at each. Not for devices: a Hue bridge gets new
    addresses from the router, and would have to be paired again each time."""
    errors = [
        ProblemDetailError(
            loc=["body", "config", name],
            msg=str(why),
            type=why.key,
            params=as_params(why.values),
        )
        for name, why in secrets_to_send_again(stored, changes).items()
    ]
    if errors:
        raise validation_problem(errors)


@contextmanager
def plugin_checks_config() -> Generator[None, None, None]:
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
class ObjectDocumentedAs:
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

    def __get_pydantic_json_schema__(
        self, schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        """The same in an answer as in a request."""
        assert schema["type"] == "function-plain"
        documented = schema["json_schema_input_schema"]
        shown = core_schema.plain_serializer_function_ser_schema(
            _json_object, return_schema=documented
        )
        return handler(
            core_schema.no_info_plain_validator_function(
                _json_object, json_schema_input_schema=documented, serialization=shown
            )
        )


if TYPE_CHECKING:
    EffectState = BaseModel
    EffectPartState = BaseModel
    EffectPartsBody = BaseModel
    EffectConfigBody = dict[str, object]
    EffectConfigPatchBody = dict[str, object]
    DeviceConfigBody = dict[str, object]
    IntegrationConfigBody = dict[str, object]
    IntegrationConfigPatchBody = dict[str, object]
else:
    EffectState = Annotated[object, Lazy(_effect_state_union)]
    EffectPartState = Annotated[object, Lazy(_effect_part_state)]
    EffectPartsBody = Annotated[
        object,
        Lazy(_effect_parts_body),
        Field(
            description="Effects that this one runs itself, each in the place of a "
            "setting that names a virtual (parts of GET /schemas/effect/{type}). "
            "There is none for a name that is null or left out"
        ),
    ]
    EffectConfigBody = Annotated[
        dict[str, object], ObjectDocumentedAs(_effect_config_union)
    ]
    EffectConfigPatchBody = Annotated[
        dict[str, object], ObjectDocumentedAs(_effect_config_partial_union)
    ]
    # Also when adding a device: which settings it needs then depends on what
    # the device tells LedFx itself (a WLED needs an address only).
    DeviceConfigBody = Annotated[
        dict[str, object], ObjectDocumentedAs(partial(config_partial_union, "device"))
    ]
    IntegrationConfigBody = Annotated[
        dict[str, object], ObjectDocumentedAs(partial(config_union, "integration"))
    ]
    IntegrationConfigPatchBody = Annotated[
        dict[str, object],
        ObjectDocumentedAs(partial(config_partial_union, "integration")),
    ]

PartName = Annotated[
    str,
    Field(
        min_length=1,
        max_length=64,
        description="What the effect calls it, such as mask",
    ),
]
