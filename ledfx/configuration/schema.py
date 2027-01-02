"""JSON Schema export for config models, plus the legacy /api/schema shape."""

import logging
from collections.abc import Iterable, Mapping, Sequence
from functools import cache
from typing import Literal

from pydantic import BaseModel, TypeAdapter
from pydantic.json_schema import GenerateJsonSchema, JsonSchemaValue
from typing_extensions import override

from ledfx.configuration.fields import (
    BACKEND_ONLY_KEYS,
    X_LABELS,
    X_LEGACY,
    X_LEGACY_SOURCE,
    X_OMIT_DEFAULT,
    X_REQUIRED,
    X_REQUIRED_WHEN,
    X_V2,
    get_enum_source,
)
from ledfx.configuration.jsonshape import as_dict as _obj
from ledfx.configuration.jsonshape import as_list as _items
from ledfx.configuration.labels import labels_for
from ledfx.configuration.models import (
    AudioConfig,
    LedFxConfig,
    MelbankConfig,
    MelbanksConfig,
    VirtualConfig,
    WledPreferences,
)
from ledfx.utils import MadeTitle, RegistryObject, generate_title, plain_title

_LOGGER = logging.getLogger(__name__)
DRAFT = "https://json-schema.org/draft/2020-12/schema"
# v1 chooses the audio input by its index, and v2 by its id, which stays the same
# when the input is plugged in again. Only v1's visualisation_update events heed the
# four preview settings, and only v2's previews preview_max_fps. v1 is frozen, so it
# gets no new settings. In v2 LedFx chooses by itself how a virtual's segments are
# sent (complex_segments), and now_playing_enabled is local_players of /now-playing.
# Only v1's find_lifx waits for lifx_discovery_timeout. scan_on_startup does nothing.
# Each shows only its own.
V1_ONLY_SETTINGS = (
    "audio_device",
    "complex_segments",
    "transmission_mode",
    "visualisation_fps",
    "visualisation_maxlen",
    "ui_brightness_boost",
    "now_playing_enabled",
    "lifx_discovery_timeout",
    "scan_on_startup",
)
# Saved effects came with v2: their setting, and its type among the "$defs".
V2_ONLY_SETTINGS = (
    "audio_device_id",
    "preview_max_fps",
    "crash_reports",
    "check_for_updates",
    "find_devices",
    "ignored_found",
    "IgnoredFind",
    "control_mappings",
    "hardware_id",
    "let_go",
    "beat_hold_s",
    "effect_definitions",
    "EffectDefinition",
    # v1 knows a Blender by the lights that it mixes.
    "parts",
    "EffectPart",
    # v1 shows a device with the settings that its hub has.
    "hubs",
    "hub_id",
    "HubEntry",
    "HubLogin",
    # v1 shows them as the triggers of a Spotify integration.
    "song_moments",
    "SongMoment",
    # v1 knows a Sendspin or Snapcast server by its id.
    "server_name",
)


def without_v2_settings(section: Mapping[str, object]) -> dict[str, object]:
    """What v1 shows of the settings in a section."""
    return {
        name: value for name, value in section.items() if name not in V2_ONLY_SETTINGS
    }


# v2 has if and then in place of X_REQUIRED_WHEN (_with_conditions).
_NOT_IN_V2 = (*BACKEND_ONLY_KEYS, X_REQUIRED_WHEN)

ConfigSection = Literal[
    "audio",
    "melbanks",
    "melbank_collection",
    "wled_preferences",
    "virtuals",
    "core",
]
# LedFx's own settings that clients make a form of. For melbank_collection and
# virtuals it is the form of one entry; core is the whole config.
CONFIG_SECTIONS: Mapping[ConfigSection, type[BaseModel]] = {
    "audio": AudioConfig,
    "melbanks": MelbanksConfig,
    "melbank_collection": MelbankConfig,
    "wled_preferences": WledPreferences,
    "virtuals": VirtualConfig,
    "core": LedFxConfig,
}


def registered(plugin: type[RegistryObject]) -> dict[str, type[RegistryObject]]:
    """Every registered type of plugin (Device, Effect or Integration), by id.

    Core startup registers them; anything else calls load_plugin_registries
    first. Sorted: registry order follows import order, which differs in a
    running server."""
    return dict(sorted(plugin.registry().items()))


def _source_values(
    name: str,
) -> tuple[Sequence[object] | dict[object, str], list[str] | None]:
    source = get_enum_source(name)
    if source is None:
        _LOGGER.warning("Enum source %r is not registered", name)
        return [], None
    return source.options(), (source.names() if source.names else None)


def _without_keys(node: object, keys: Sequence[str]) -> object:
    """node with every key in keys removed, at any depth."""
    if isinstance(node, dict):
        return {k: _without_keys(v, keys) for k, v in node.items() if k not in keys}
    if isinstance(node, list):
        return [_without_keys(v, keys) for v in node]
    return node


class MarksMadeTitles(GenerateJsonSchema):
    """For v2's own models, whose titles pydantic makes. LedFxModel marks its own."""

    @override
    def get_title_from_name(self, name: str) -> str:
        return MadeTitle(super().get_title_from_name(name))


def _in_words(name: str, setting: object) -> object:
    """setting with a plain title and with labels for its choices, if it has none."""
    if not isinstance(setting, dict):
        return setting
    words: dict[str, object] = {}
    if isinstance(setting.get("title"), MadeTitle):
        words["title"] = plain_title(name)
    if X_LABELS not in setting and (labels := labels_for(name, setting.get("enum"))):
        words[X_LABELS] = labels
    return {**setting, **words}


def _with_v2_keywords(node: object) -> object:
    """node with the keywords under X_V2 in their place, and with words for
    each setting that has none of its own, at any depth."""
    if isinstance(node, dict):
        own = {k: _with_v2_keywords(v) for k, v in node.items() if k != X_V2}
        settings = own.get("properties")
        if isinstance(settings, dict):
            own["properties"] = {k: _in_words(k, v) for k, v in settings.items()}
        said = _obj(node.get(X_V2))
        if "default" not in own:  # as in a PATCH, where a setting left out stays
            said = {k: v for k, v in said.items() if k != "default"}
        return {**own, **said}
    if isinstance(node, list):
        return [_with_v2_keywords(v) for v in node]
    return node


def strip_backend_keys(node: object) -> object:
    """A document of v2 with every key removed that it doesn't show, at any depth."""
    return _without_keys(_with_v2_keywords(node), _NOT_IN_V2)


def _with_conditions(node: object) -> object:
    """node with each RequiredWhen in it said in JSON Schema's own words: an if/then
    beside the settings, or one for each in allOf."""
    if isinstance(node, list):
        return [_with_conditions(value) for value in node]
    if not isinstance(node, dict):
        return node
    out = {key: _with_conditions(value) for key, value in node.items()}
    settings = _obj(node.get("properties"))
    conditions = [
        _condition(name, settings)
        for name, setting in settings.items()
        if X_REQUIRED_WHEN in _obj(setting)
    ]
    if len(conditions) == 1:
        return {**out, **conditions[0]}
    return {**out, "allOf": conditions} if conditions else out


def _condition(name: str, settings: Mapping[str, object]) -> dict[str, object]:
    """if the settings that make name required have their values, then name needs
    one. A setting that is left out has its default."""
    setting = _obj(settings[name])
    values = _obj(setting[X_REQUIRED_WHEN])
    when: dict[str, object] = {
        "properties": {other: {"const": value} for other, value in values.items()}
    }
    must_be_sent = [
        other
        for other, value in values.items()
        if _obj(settings[other]).get("default") != value
    ]
    if must_be_sent:
        when["required"] = must_be_sent
    [kind] = [
        branch["type"]
        for branch in map(_obj, _items(setting.get("anyOf")) or [setting])
        if branch.get("type") != "null"
    ]
    # null and "" are no value.
    filled = {"type": kind, "minLength": 1} if kind == "string" else {"type": kind}
    return {
        "if": when,
        "then": {"required": [name], "properties": {name: filled}},
    }


@cache
def _generated_schema(model: type[BaseModel]) -> JsonSchemaValue:
    """model.model_json_schema(), generated once: pydantic leaves thousands of
    objects in reference cycles each time, and collecting them stops every
    light. A choice that changes while LedFx runs is only named in it
    (X_ENUM_SOURCE, X_LEGACY_SOURCE). Callers must not change the result.

    Through a TypeAdapter, which leaves the model as it is: model_json_schema
    builds a model that is built on first use (defer_build), and while the
    loop builds the same model, the two builds can delete each other's. The
    schema then comes from the base class, with settings missing."""
    return TypeAdapter(model).json_schema()


def generate_schemas(models: Iterable[type[BaseModel]]) -> None:
    """Generate each model's schema now, so that a request finds it ready. For
    a thread at the start: on the loop, the first GET /api/schema held LedFx
    up for about 0.15 s. A model whose schema fails is logged and left to
    the request, which reports it as before."""
    for model in models:
        try:
            _generated_schema(model)
        except Exception:  # one broken form must not stop LedFx
            _LOGGER.exception("Could not generate the schema of %s", model.__qualname__)


@cache
def export_schema(
    model: type[BaseModel], *, api: Literal["v1", "v2"] = "v1"
) -> JsonSchemaValue:
    """model.model_json_schema() as draft 2020-12, minus the legacy-only markers
    and the settings and keywords that only the other api shows.

    Shape only: no runtime lookups, so the dump and the live response match, and
    each model is exported once. Callers must not change the result.
    Fields holding a live instance carry x-ledfx-enum-source, and the frontend
    reads their options from that instance's endpoint.
    """
    return _exported(_generated_schema(model), api)


def export_changing_schema(
    model: type[BaseModel], own_names: Mapping[str, str]
) -> JsonSchemaValue:
    """export_schema for v2, of a model that is not there for good (a saved
    effect's): nothing is kept, or every change of the effect would stay in
    memory. Its settings have the names that a client gave them, so none is left
    out for being v1's. own_names: what a setting is called where it comes from, which
    its words may be made of."""
    schema = TypeAdapter(model).json_schema()
    settings = schema["properties"]
    for name, own_name in own_names.items():
        settings[name] = _in_words(own_name, settings[name])
    return _without(_NOT_IN_V2, _with_conditions(_with_v2_keywords(schema)))


def _exported(schema: object, api: Literal["v1", "v2"]) -> JsonSchemaValue:
    if api == "v1":
        hidden = (*BACKEND_ONLY_KEYS, *V2_ONLY_SETTINGS)
    else:
        hidden = (*_NOT_IN_V2, *V1_ONLY_SETTINGS)
        schema = _with_conditions(_with_v2_keywords(schema))
    return _without(hidden, schema)


def _without(hidden: Sequence[str], schema: object) -> JsonSchemaValue:
    return {"$schema": DRAFT, **_obj(_without_keys(schema, hidden))}


# ---- legacy (pre-overhaul convertToJsonSchema) shape --------------------------
_LEGACY_TYPES = {
    "integer": "integer",
    "number": "number",
    "string": "string",
    "boolean": "boolean",
}


def _legacy_source(name: str) -> dict[str, object]:
    options, names = _source_values(name)
    if name == "fps":
        return {"type": "int", "enum": options}
    if name == "audio_devices":
        return {"type": "string", "enum": options}
    out: dict[str, object] = {"type": "string", "enum": options}
    if names is not None:
        out["names"] = names
    return out


def _deref(prop: dict[str, object], defs: Mapping[str, object]) -> dict[str, object]:
    if "$ref" in prop:
        target = _obj(defs[str(prop["$ref"]).rsplit("/", 1)[-1]])
        prop = {**target, **{k: v for k, v in prop.items() if k != "$ref"}}
    if "anyOf" in prop:
        branches = [
            _obj(b) for b in _items(prop["anyOf"]) if _obj(b).get("type") != "null"
        ]
        if len(branches) != 1:
            raise ValueError("unions of several types need an X_LEGACY type override")
        branch = branches[0]
        prop = {**{k: v for k, v in prop.items() if k != "anyOf"}, **branch}
        return _deref(prop, defs)
    return prop


def _legacy_value(
    prop: dict[str, object], defs: Mapping[str, object]
) -> dict[str, object]:
    prop = _deref(prop, defs)
    out: dict[str, object] = {}
    source = prop.get(X_LEGACY_SOURCE)
    if source is not None:
        out.update(_legacy_source(str(source)))
    elif prop.get("format") in ("color", "gradient"):
        out.update({"type": "color", "gradient": prop["format"] == "gradient"})
    elif "enum" in prop or "const" in prop:
        out.update({"type": "string", "enum": prop.get("enum", [prop.get("const")])})
    elif "properties" in prop:
        return _legacy_object(prop, defs)
    elif prop.get("type") == "array":
        items = _obj(prop.get("items"))
        out["type"] = "list" if items else "array"
        if items:
            out["validators"] = [_legacy_value(items, defs)]
    elif prop.get("type") == "object":
        out["type"] = "dict"
    elif str(prop.get("type")) in _LEGACY_TYPES:
        out["type"] = _LEGACY_TYPES[str(prop.get("type"))]
    if prop.get("format") == "ipv4":
        out["format"] = "ipv4"
    for src, dst in (
        ("minimum", "minimum"),
        ("maximum", "maximum"),
        ("exclusiveMinimum", "minimum"),
        ("exclusiveMaximum", "maximum"),
        ("minLength", "minLength"),
        ("maxLength", "maxLength"),
    ):
        if src in prop:
            out[dst] = prop[src]
    return out


def _legacy_object(
    schema: Mapping[str, object],
    defs: Mapping[str, object],
    order: Sequence[str] | None = None,
    extra_properties: Mapping[str, dict[str, object]] | None = None,
    model: type[BaseModel] | None = None,
) -> dict[str, object]:
    properties: dict[str, object] = {}
    required: list[str] = []
    pydantic_required = set(_items(schema.get("required")))
    for name, raw_prop in _obj(schema.get("properties")).items():
        raw = _obj(raw_prop)
        overrides = dict(_obj(raw.get(X_LEGACY)))
        if overrides.pop("omit", False):
            continue  # field did not exist in the pre-overhaul schema
        if "type" in overrides:
            prop: dict[str, object] = {"type": overrides.pop("type")}
        else:
            try:
                prop = _legacy_value(raw, defs)
            except ValueError as exc:
                raise ValueError(f"{schema.get('title')}.{name}: {exc}") from exc
        prop["title"] = raw.get("title", generate_title(name))
        if "description" in raw:
            prop["description"] = raw["description"]
        if not raw.get(X_OMIT_DEFAULT):
            if "default" in raw:
                prop["default"] = raw["default"]
            elif model is not None and name not in pydantic_required:
                # default_factory fields: pydantic's schema omits the value
                info = model.model_fields.get(name)
                if info is not None and not info.is_required():
                    prop["default"] = info.get_default(call_default_factory=True)
        prop.update(overrides)
        if raw.get(X_REQUIRED) or name in pydantic_required:
            required.append(name)
        properties[name] = prop
    for name, prop in (extra_properties or {}).items():
        properties[name] = prop
    if order is not None:
        ranked = {name: i for i, name in enumerate(order)}
        properties = dict(
            sorted(properties.items(), key=lambda kv: ranked.get(kv[0], len(ranked)))
        )
        required.sort(key=lambda name: ranked.get(name, len(ranked)))
    out: dict[str, object] = {"properties": properties}
    if required:
        out["required"] = required
    return out


def legacy_schema(
    model: type[BaseModel],
    order: Sequence[str] | None = None,
    extra_properties: Mapping[str, dict[str, object]] | None = None,
) -> JsonSchemaValue:
    """The pre-overhaul /api/schema shape for model (see convertToJsonSchema)."""
    schema = _generated_schema(model)
    return _legacy_object(
        schema, schema.get("$defs", {}), order, extra_properties, model
    )
