"""Settings schemas: what a client needs to make a form for a plugin or for a
section of LedFx's own config.

The schemas are v1's (ledfx/configuration/schema.py exports them for both), but
for the audio input, which v2 chooses by its id, for the settings that only v1
has, for a setting that v2 needs and v1 leaves empty (MQTT's topic), for the limits
that v2 adds to numbers, and for those that v1 has no schema of (the audio servers
and now playing). They describe the stored settings, which may hold keys no schema
names; v2 requests refuse such keys.
"""

import logging
from collections.abc import Callable, Container, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from typing import Annotated, Literal, Required, Self

from annotated_types import Ge, Le
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    PydanticUserError,
    TypeAdapter,
    ValidationError,
    with_config,
)
from typing_extensions import Format, TypeAliasType, TypedDict, get_annotations

import ledfx.sendspin
from ledfx.api.v2.models.config import (
    CHANGEABLE,
    SilenceSceneSettings,
    silence_scene_view,
)
from ledfx.api.v2.models.discovery import (
    INTEGRATION_SEARCHES,
    IntegrationSearch,
)
from ledfx.api.v2.models.hubs import HueBridgeSettings, OpenRGBServerSettings
from ledfx.api.v2.models.jobs import discoverable_types
from ledfx.api.v2.models.now_playing import (
    NowPlayingAlbumArtUpdate,
    NowPlayingGradientUpdate,
    NowPlayingSettings,
    NowPlayingTrackTextUpdate,
)
from ledfx.api.v2.models.plugins import (
    PluginKind,
    plugin_variant,
    secrets_of,
    settings_of_hub,
)
from ledfx.api.v2.models.sendspin_servers import (
    SendspinServerCreate,
    SendspinServerUpdate,
)
from ledfx.api.v2.models.snapcast_servers import (
    SnapcastServerCreate,
    SnapcastServerUpdate,
)
from ledfx.configuration.fields import InForms, in_forms
from ledfx.configuration.models import (
    RESTART_FIELDS,
    HubType,
    LedFxConfig,
    NowPlayingConfig,
    SilenceSceneConfig,
)
from ledfx.configuration.plugin import PluginConfig
from ledfx.configuration.schema import (
    CONFIG_SECTIONS,
    V1_ONLY_SETTINGS,
    ConfigSection,
    export_changing_schema,
    export_schema,
    registered,
)
from ledfx.devices import SETTINGS_IN_ORDER, Device
from ledfx.effect_builder.saved_type import SavedEffect
from ledfx.effects import Effect, EffectRegistry, is_usable_as_layer
from ledfx.errors import NotFound
from ledfx.hubs import HUB_KINDS
from ledfx.integrations import Integration
from ledfx.now_playing_references import (
    ALBUM_ART_EFFECT_TYPE,
    TRACK_TEXT_EFFECT_TYPE,
    NowPlayingPart,
)
from ledfx.utils import BaseRegistry, RegistryObject

_LOGGER = logging.getLogger(__name__)

SchemaKind = Literal[
    PluginKind, "effect_part", "hub", "audio_server", "now_playing", "config"
]

# An effect stores in "advanced" whether the UI showed its advanced settings.
_UI_STATE_KEYS = ("advanced",)

_Scalar = bool | int | float | str | None
# A list holds no list directly: no default needs it, and a type that is a list of
# itself makes openapi-typescript's output fail to compile (test_spec_lint.py).
Json = TypeAliasType(
    "Json", "_Scalar | dict[str, Json] | list[_Scalar | dict[str, Json]]"
)

# The JSON Schema keywords LedFx's models export. The keys are JSON Schema's own
# names, so these can't be classes. A keyword that is missing here is refused when
# it is exported, not left out of the answer; add it. A plugin from elsewhere that
# has one goes without a form (_plugin_schemas).
SchemaNode = TypedDict(
    "SchemaNode",
    {
        "title": str,
        "description": str,
        "type": Literal[
            "object", "array", "string", "integer", "number", "boolean", "null"
        ],
        "format": Annotated[
            str, Field(description="How to edit a string: color, gradient or ipv4.")
        ],
        "default": Json,
        "const": Json,
        "enum": list[Json],
        "examples": list[Json],
        "minimum": int | float,
        "maximum": int | float,
        "pattern": str,
        "minItems": int,
        "maxItems": int,
        "minLength": int,
        "maxLength": int,
        "readOnly": bool,
        "writeOnly": Annotated[
            bool,
            Field(
                description="A secret, such as a password: v2 takes it, and never "
                "shows it."
            ),
        ],
        "x-ledfx-enum-source": Annotated[
            str,
            Field(
                description="The value is the id of one of these: audio_devices, "
                "com_ports, devices, playlists, presets, scenes or virtuals. "
                "presets: those of the effect_id beside the schema."
            ),
        ],
        "x-ledfx-enum-types": Annotated[
            list[str],
            Field(
                description="Beside x-ledfx-enum-source: only an item of one of these "
                "types fits."
            ),
        ],
        "x-ledfx-picture": Annotated[
            bool,
            Field(
                description="The value names a picture, as the src of /images does. "
                "Empty: none."
            ),
        ],
        "x-ledfx-varies": Annotated[
            Literal["never", "time", "pixel"],
            Field(
                description="Only in GET /effect-node-types. never: a plain number. time: "
                "it can also follow the sound or be a formula, one number for the "
                "whole light. pixel: a formula can also differ from pixel to pixel."
            ),
        ],
        "x-ledfx-percent-of": Annotated[
            int | float,
            Field(
                description="Show the number as a percentage: this value is 100%. "
                "The value itself, and minimum, maximum and default, are not in percent."
            ),
        ],
        "x-ledfx-labels": Annotated[
            dict[str, str],
            Field(description="What people call the values of a choice, by value."),
        ],
        "x-ledfx-choice-help": Annotated[
            dict[str, str],
            Field(
                description="A line of help for the values of a choice that need one, "
                "by value."
            ),
        ],
        "x-ledfx-leads": Annotated[
            bool,
            Field(
                description="The other settings only matter while this switch is on."
            ),
        ],
        "$ref": str,
        "anyOf": "list[SchemaNode]",
        "oneOf": "list[SchemaNode]",
        "discriminator": Annotated[
            "Discriminator",
            Field(description="Which of oneOf it is, as in OpenAPI."),
        ],
        "items": "SchemaNode",
        "propertyNames": "SchemaNode",
        "additionalProperties": "bool | SchemaNode",
        "properties": "dict[str, SchemaNode]",
        "required": list[str],
        "allOf": "list[SchemaNode]",
        "if": "SchemaNode",
        "then": "SchemaNode",
    },
    total=False,
)


class Discriminator(TypedDict):
    propertyName: str
    mapping: dict[str, str]


ObjectSchema = TypedDict(
    "ObjectSchema",
    {
        "$schema": Required[str],
        "title": Required[str],
        "description": str,
        "type": Required[Literal["object"]],
        "properties": Required[
            Annotated[
                dict[str, SchemaNode],
                Field(description="The settings, in the order a form shows them."),
            ]
        ],
        "required": list[str],
        "allOf": list[SchemaNode],
        "if": Annotated[
            SchemaNode,
            Field(
                description="Settings and their values. While they have them, then "
                "holds too: it names the settings that need a value. allOf has one "
                "such pair for each, when there are several."
            ),
        ],
        "then": SchemaNode,
        "additionalProperties": bool,
        "$defs": dict[str, SchemaNode],
    },
    total=False,
)
for _keywords in (SchemaNode, ObjectSchema, Discriminator):
    with_config(ConfigDict(extra="forbid"))(_keywords)
_OBJECT_SCHEMA = TypeAdapter(ObjectSchema)


def schema_of(model: type[BaseModel]) -> ObjectSchema:
    return _OBJECT_SCHEMA.validate_python(export_schema(model, api="v2"))


def _schema_of_settings(
    kind: PluginKind,
    type_id: str,
    model: type[PluginConfig],
    to_fill_in: Container[str] = (),
) -> ObjectSchema:
    """The schema of a plugin's settings, without those that a hub has. Its numbers
    have the limits that a request is checked with. One whose default v2 refuses in a
    request is required, and has no default, and so is one in to_fill_in."""
    schema = schema_of(model)
    for name in settings_of_hub(kind, type_id):
        schema["properties"].pop(name, None)
    checked = plugin_variant(kind, type_id, model).model_fields
    for name, setting in schema["properties"].items():
        if name in checked:
            _limit_number(setting, checked[name].metadata)
    required = [
        name
        for name, setting in checked.items()
        if setting.is_required() or name in to_fill_in
    ]
    for name in required:
        schema["properties"][name].pop("default", None)
    schema.pop("required", None)
    if required:
        schema["required"] = required
    return schema


def _limit_number(setting: SchemaNode, checks: Sequence[object]) -> None:
    """Give setting the limits in checks. As pydantic does, the last one counts."""
    number = next(
        (each for each in setting.get("anyOf", ()) if each.get("type") != "null"),
        setting,
    )
    for check in checks:
        if isinstance(check, Ge) and isinstance(check.ge, int | float):
            number["minimum"] = check.ge
        elif isinstance(check, Le) and isinstance(check.le, int | float):
            number["maximum"] = check.le


def _core_schema() -> ObjectSchema:
    """The schema of LedFxConfig, with silence_scene as PATCH /config takes it: it
    is stored in another shape."""
    stored = export_schema(LedFxConfig, api="v2")
    form = export_schema(SilenceSceneSettings, api="v2")
    name = SilenceSceneSettings.__name__
    definitions = {
        **stored["$defs"],
        **form["$defs"],
        name: {k: v for k, v in form.items() if k not in ("$schema", "$defs")},
    }
    del definitions[SilenceSceneConfig.__name__]
    setting = {
        **stored["properties"]["silence_scene"],
        "$ref": f"#/$defs/{name}",
        "default": silence_scene_view(SilenceSceneConfig()),
    }
    properties = {**stored["properties"], "silence_scene": setting}
    return _OBJECT_SCHEMA.validate_python(
        {**stored, "properties": properties, "$defs": definitions}
    )


@dataclass(frozen=True)
class DialWords:
    """Where the words of a saved effect's dial come from: the setting of a node or of
    the effect that it shows, and for the title a person, who may have given it a
    label."""

    of_type: str  # "node_waves", "effect_smoke2d"
    setting: str
    has_label: bool


@dataclass(frozen=True)
class Origin:
    """Who wrote the texts of a schema. Only LedFx's own are ever translated, so
    nothing that a person or an extension wrote."""

    is_ledfx: bool = True  # the type itself, with what it says of itself
    of_extension: frozenset[str] = frozenset()  # settings that one declares
    dials: Mapping[str, DialWords] = field(default_factory=dict[str, DialWords])

    @classmethod
    def of(cls, plugin: type[RegistryObject], model: type[BaseModel]) -> "Origin":
        """An extension's type can have settings of LedFx's too, by inheriting."""
        return cls(
            is_ledfx=_is_ledfx(plugin),
            of_extension=frozenset(
                name
                for name in model.model_fields
                if not _is_ledfx(_declares(name, model))
            ),
        )


def _is_ledfx(cls: type) -> bool:
    return cls.__module__.partition(".")[0] == "ledfx"


def _declares(name: str, model: type[BaseModel]) -> type:
    """The class whose field name of model is: the nearest that annotates it."""
    return next(
        cls
        for cls in model.__mro__
        if name in get_annotations(cls, format=Format.FORWARDREF)
    )


class _SettingsSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    json_schema: ObjectSchema = Field(
        alias="schema", description="The settings, as JSON Schema (draft 2020-12)."
    )
    _origin: Origin = PrivateAttr(default_factory=Origin)

    @property
    def origin(self) -> Origin:
        return self._origin

    def from_origin(self, origin: Origin) -> Self:
        # Pydantic lets a frozen model change what is private.
        self._origin = origin
        return self


_SecretSettings = Annotated[
    list[str],
    Field(
        description="Settings that hold a password or token. Answers leave them "
        "out, and name in secrets_set those that have a value. One that the schema "
        "doesn't have is one LedFx gets from the device."
    ),
]


_AdvancedSettings = Annotated[
    list[str], Field(description="Settings to show only on request.")
]
_HiddenSettings = Annotated[list[str], Field(description="Settings not to show.")]
_SearchWords = Annotated[
    list[str],
    Field(
        description="Other words that people may search for, in English. None of "
        "them is in the name or the summary, so search those too."
    ),
]


def _in_v2_forms(model: type[BaseModel]) -> dict[str, InForms]:
    """How forms show the settings of model, by name, without those that its
    schema leaves out in v2."""
    return {
        name: shown
        for name, shown in in_forms(model).items()
        if name not in V1_ONLY_SETTINGS
    }


def _advanced(model: type[BaseModel]) -> list[str]:
    return [name for name, shown in _in_v2_forms(model).items() if shown.advanced]


def _hidden(model: type[BaseModel]) -> list[str]:
    return [name for name, shown in _in_v2_forms(model).items() if shown.hidden]


def _in_a_devices_order(names: Iterable[str]) -> list[str]:
    """Those that several types of device have come first, in one order for all."""
    places = {name: place for place, name in enumerate(SETTINGS_IN_ORDER)}
    return sorted(names, key=lambda name: places.get(name, len(places)))


def category_in_english(category: str) -> str:
    """What people call a group of effects. The group itself keeps the name that v1
    has too, as clients group by it."""
    return "Your effects" if category == SavedEffect.CATEGORY else category


class PartSchema(BaseModel):
    """What an effect can run itself in one place, such as the mask of a Blender."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str = Field(
        description="Its name in the parts of an effect, and in PUT "
        "/virtuals/{virtual_id}/effect/parts/{part}"
    )
    title: str = Field(description="What people call it")
    description: str = Field(description="What it does in the effect, for people")

    @classmethod
    def of(cls, key: str, form: InForms) -> Self:
        assert form.title is not None and form.help is not None  # PARTS says both
        return cls(key=key, title=form.title, description=form.help)


class EffectSchema(_SettingsSchema):
    kind: Literal["effect"]
    type: str
    name: str
    summary: str | None = Field(
        description="What it shows, and what in the music it follows, in one "
        "sentence. Null for a saved effect, and for a type of an extension that "
        "doesn't say."
    )
    search_words: _SearchWords
    category: str = Field(
        description="The group it is in, in English, whatever language was asked for: "
        "group by this"
    )
    category_name: str = Field(description="What people call that group")
    uses_melbank_range: bool = Field(
        description="Whether the virtual's frequency_min and frequency_max matter."
    )
    uses_rows: bool = Field(
        description="Whether the effect draws on the virtual's rows, so is made for "
        "a matrix."
    )
    parts: list[PartSchema] = Field(
        description="What the effect can run itself, in the order to show them. Empty for "
        "most effects."
    )
    usable_as_part: bool = Field(
        description="Whether another effect can run it itself, as one of its parts."
    )
    usable_as_layer: bool = Field(
        description="Whether an effect that people build can show it: a node of the type "
        "effect."
    )
    advanced: list[str] = Field(
        description="Settings to show only on request. Ignore a name the effect "
        "doesn't have."
    )
    hidden: list[str] = Field(
        description="Settings not to show, even when advanced names them too. "
        "Ignore a name the effect doesn't have."
    )

    @classmethod
    def of(cls, type_id: str, effect: type[Effect]) -> "EffectSchema":
        model = effect.config_model()
        schema = _schema_of_settings("effect", type_id, model)
        return cls._with(type_id, effect, schema).from_origin(Origin.of(effect, model))

    @classmethod
    def of_saved(cls, type_id: str, effect: type[SavedEffect]) -> "EffectSchema":
        nodes = {node.id: node for node in effect.DESCRIPTION.nodes}
        dials: dict[str, DialWords] = {}
        of_extension: set[str] = set()
        for dial in effect.DESCRIPTION.dials:
            node, has_label = nodes[dial.node], bool(dial.label)
            of_type, setting = f"node_{node.type}", dial.param
            if node.effect is not None and dial.setting is not None:
                of_type, setting = f"effect_{node.effect.type}", dial.setting
                if not _is_ledfx(_declares(setting, type(node.effect.settings))):
                    of_extension.add(dial.id)
            dials[dial.id] = DialWords(of_type, setting, has_label=has_label)
        own_names = {dial: words.setting for dial, words in dials.items()}
        exported = export_changing_schema(effect.config_model(), own_names)
        schema = _OBJECT_SCHEMA.validate_python(exported)
        origin = Origin(dials=dials, of_extension=frozenset(of_extension))
        return cls._with(type_id, effect, schema).from_origin(origin)

    @classmethod
    def _with(
        cls, type_id: str, effect: type[Effect], schema: ObjectSchema
    ) -> "EffectSchema":
        return cls(
            kind="effect",
            type=type_id,
            name=effect.NAME,
            summary=effect.SUMMARY,
            search_words=list(effect.SEARCH_WORDS),
            category=effect.CATEGORY,
            category_name=category_in_english(effect.CATEGORY),
            uses_melbank_range=effect.USES_MELBANK_RANGE,
            uses_rows=effect.USES_ROWS,
            parts=[PartSchema.of(name, form) for name, form in effect.PARTS.items()],
            usable_as_part=not effect.PARTS,
            usable_as_layer=is_usable_as_layer(effect)
            and not issubclass(effect, SavedEffect),
            advanced=[*effect.ADVANCED_KEYS, *_advanced(effect.config_model())],
            hidden=_hidden_in(effect),
            schema=schema,
        )


def _hidden_in(effect: type[Effect]) -> list[str]:
    names = (*(effect.HIDDEN_KEYS or ()), *_hidden(effect.config_model()))
    return list(dict.fromkeys((*names, *_UI_STATE_KEYS)))


class EffectPartSchema(_SettingsSchema):
    """An effect that no virtual can run: only another effect can, as one of its parts
    (PUT /virtuals/{virtual_id}/effect/parts/{part}). It takes any effect with
    usable_as_part there too."""

    kind: Literal["effect_part"]
    type: str
    name: str
    summary: str | None = Field(description="What it shows, in one sentence")
    search_words: _SearchWords
    advanced: _AdvancedSettings
    hidden: _HiddenSettings

    @classmethod
    def of(cls, type_id: str, effect: type[Effect]) -> "EffectPartSchema":
        model = effect.config_model()
        return cls(
            kind="effect_part",
            type=type_id,
            name=effect.NAME,
            summary=effect.SUMMARY,
            search_words=list(effect.SEARCH_WORDS),
            advanced=_advanced(model),
            hidden=_hidden_in(effect),
            schema=_schema_of_settings("effect", type_id, model),
        ).from_origin(Origin.of(effect, model))


class DeviceSchema(_SettingsSchema):
    kind: Literal["device"]
    type: str
    name: str
    summary: str | None = Field(
        description="What it is for, in one sentence. Null for a type of an extension "
        "that doesn't say."
    )
    advanced: _AdvancedSettings
    hidden: _HiddenSettings
    secret: _SecretSettings
    discoverable: bool = Field(
        description="Whether a search built into LedFx finds these devices, with "
        "POST /discovery/{type}. The search of an extension doesn't count."
    )
    found_by_itself: bool = Field(
        description="Whether LedFx looks for these devices by itself, or for the "
        "hub they are behind. GET /found-devices lists them"
    )
    has_to_be_on: str | None = Field(
        description="What people have to turn on before LedFx can find it, for "
        "them to read. Null when there is nothing"
    )
    ask_when_adding: list[str] = Field(
        description="Settings to ask for when adding a device: they only count "
        "then, or the device doesn't tell them. The config of a device that a "
        "search found leaves them out. One that is in the schema's required has to "
        "be filled in: POST /devices refuses a device without it."
    )
    hub_type: HubType | None = Field(
        description="The type of the bridge or server that these devices are "
        "behind, which POST /devices then needs as hub_id. GET /hubs/{hub_id}/available-devices "
        "lists what can be added. Null for a device that LedFx reaches by itself."
    )

    @classmethod
    def of(cls, type_id: str, device: type[Device]) -> "DeviceSchema":
        model = device.config_model()
        of_hub = settings_of_hub("device", type_id)
        advanced = _in_a_devices_order(
            name for name in _advanced(model) if name not in of_hub
        )
        schema = _schema_of_settings("device", type_id, model, device.NOT_TOLD)
        settings = schema["properties"]
        at_once = _in_a_devices_order(name for name in settings if name not in advanced)
        schema["properties"] = {name: settings[name] for name in (*at_once, *advanced)}
        return cls(
            kind="device",
            type=type_id,
            name=device.NAME or type_id,
            summary=device.SUMMARY,
            advanced=advanced,
            hidden=[name for name in _hidden(model) if name not in of_hub],
            secret=secrets_of("device", type_id, model),
            discoverable=type_id in discoverable_types(),
            found_by_itself=device.FINDER is not None,
            has_to_be_on=None if device.FINDER is None else device.FINDER.has_to_be_on,
            ask_when_adding=[*device.ONLY_COUNT_WHEN_ADDED, *device.NOT_TOLD],
            hub_type=_HUB_TYPES.get(type_id),
            schema=schema,
        ).from_origin(Origin.of(device, model))


class IntegrationSchema(_SettingsSchema):
    kind: Literal["integration"]
    type: str
    name: str = Field(description="What people call it")
    summary: str = Field(description="What people get from it, in one sentence")
    can_add: bool = Field(
        description="Whether to offer people to add one, also when there is one "
        "already. LedFx adds one of any type, but one of a type with false does "
        "nothing until a client does its part. The summary then gives the reason."
    )
    beta: bool
    discoverable_with: IntegrationSearch | None = Field(
        description="The search that finds what it connects to, such as an MQTT "
        "broker: POST /discovery/{discoverable_with}. Null when there is none."
    )
    advanced: _AdvancedSettings
    hidden: _HiddenSettings
    secret: _SecretSettings

    @classmethod
    def of(cls, type_id: str, integration: type[Integration]) -> "IntegrationSchema":
        model = integration.config_model()
        return cls(
            kind="integration",
            type=type_id,
            name=integration.TITLE,
            summary=integration.SUMMARY,
            can_add=integration.WORKS_BY_ITSELF,
            beta=integration.beta,
            discoverable_with=INTEGRATION_SEARCHES.get(type_id),
            advanced=_advanced(model),
            hidden=_hidden(model),
            secret=secrets_of("integration", type_id, model),
            schema=_schema_of_settings("integration", type_id, model),
        ).from_origin(Origin.of(integration, model))


class HubSchema(_SettingsSchema):
    """What people enter for a bridge or a server that devices are behind."""

    kind: Literal["hub"]
    type: HubType
    name: str = Field(description="What people call it")
    word: str = Field(description="What to call one in a sentence: bridge or server")
    summary: str = Field(description="What people get from it, in one sentence")
    nothing_behind: str = Field(
        description="What to say when it has no devices to add, for people"
    )
    can_add: bool = Field(
        description="Whether POST /hubs takes one. False for one that LedFx has to "
        "be paired with."
    )
    advanced: _AdvancedSettings
    changeable: list[str] = Field(description="Settings that PATCH /hubs takes")

    @classmethod
    def of(cls, type_id: HubType) -> "HubSchema":
        kind = HUB_KINDS[type_id]
        settings = _HUB_SETTINGS[type_id]
        return cls(
            kind="hub",
            type=type_id,
            name=kind.name,
            word=kind.word,
            summary=kind.summary,
            nothing_behind=kind.nothing_behind,
            can_add=type_id == "openrgb",
            advanced=["port"] if "port" in settings.model_fields else [],
            changeable=list(settings.model_fields),
            schema=schema_of(settings),
        )


_HUB_SETTINGS: Mapping[HubType, type[BaseModel]] = {
    "hue": HueBridgeSettings,
    "openrgb": OpenRGBServerSettings,
}
# By the type of the device, which is that of its hub.
_HUB_TYPES: Mapping[str, HubType] = {type_id: type_id for type_id in _HUB_SETTINGS}


class AudioServerSchema(_SettingsSchema):
    """What it takes to add a server that LedFx can take its audio from."""

    kind: Literal["audio_server"]
    type: Literal["sendspin", "snapcast"]
    name: str
    summary: str = Field(description="What people get from it, in one sentence")
    advanced: _AdvancedSettings
    changeable: list[str] = Field(
        description="Settings that PATCH takes. The others stay as they were when "
        "the server was added."
    )
    secret_parts: list[str] = Field(
        description="Settings with an address that may have a secret in it. v2 "
        "answers leave out a login, a query and a fragment, and name in secrets_set "
        "the settings that have one. Sent back as shown, they keep it."
    )


class NowPlayingSchema(_SettingsSchema):
    """The settings of one part of now playing, as PATCH /now-playing takes them
    in config.{type}: any of them."""

    kind: Literal["now_playing"]
    type: NowPlayingPart
    name: str
    effect_id: str | None = Field(
        description="The effect that LedFx starts to show it, or null when the "
        "running effects show it."
    )
    uses_rows: bool = Field(
        description="Whether it draws on the virtual's rows, so is made for a matrix."
    )
    advanced: _AdvancedSettings

    @classmethod
    def of(
        cls,
        part: NowPlayingPart,
        name: str,
        model: type[BaseModel],
        defaults: BaseModel,
        effect_type: str | None,
    ) -> "NowPlayingSchema":
        """model has the limits and texts of a request, and no defaults."""
        schema = schema_of(model)
        schema.pop("required", None)
        for setting, default in defaults.model_dump(mode="json").items():
            schema["properties"][setting]["default"] = default
        effect = None if effect_type is None else registered(Effect)[effect_type]
        return cls(
            kind="now_playing",
            type=part,
            name=name,
            effect_id=effect_type,
            uses_rows=effect is not None and effect.USES_ROWS,
            advanced=_advanced(model),
            schema=schema,
        )


class ConfigSchema(_SettingsSchema):
    kind: Literal["config"]
    type: ConfigSection
    advanced: _AdvancedSettings
    hidden: _HiddenSettings
    changeable: list[str] = Field(description="Settings that PATCH /config takes.")
    restart: list[str] = Field(
        description="Settings that need a restart of LedFx to take effect."
    )

    @classmethod
    def of(cls, section: ConfigSection, model: type[BaseModel]) -> "ConfigSchema":
        restart: list[str] = []
        if section == "core":
            restart = sorted(RESTART_FIELDS)
        elif section in RESTART_FIELDS:  # core has it as one setting
            restart = list(model.model_fields)
        return cls(
            kind="config",
            type=section,
            advanced=_advanced(model),
            hidden=_hidden(model),
            changeable=sorted(CHANGEABLE[section]),
            restart=restart,
            schema=_core_schema() if section == "core" else schema_of(model),
        )


SettingsSchema = Annotated[
    EffectSchema
    | EffectPartSchema
    | DeviceSchema
    | IntegrationSchema
    | HubSchema
    | AudioServerSchema
    | NowPlayingSchema
    | ConfigSchema,
    Field(discriminator="kind"),
]


def _audio_server_schemas() -> list[SettingsSchema]:
    """One for each type of server that this LedFx can use."""
    schemas: list[SettingsSchema] = []
    if ledfx.sendspin.SENDSPIN_AVAILABLE:
        schemas.append(
            AudioServerSchema(
                kind="audio_server",
                type="sendspin",
                name="Sendspin",
                summary="Plays what Music Assistant or another Sendspin server plays.",
                advanced=["client_name"],
                changeable=list(SendspinServerUpdate.model_fields),
                secret_parts=["server_url"],
                schema=schema_of(SendspinServerCreate),
            )
        )
    schemas.append(
        AudioServerSchema(
            kind="audio_server",
            type="snapcast",
            name="Snapcast",
            summary="Plays what a Snapserver plays in several rooms at once.",
            advanced=["port", "client_name"],
            changeable=list(SnapcastServerUpdate.model_fields),
            secret_parts=[],
            schema=schema_of(SnapcastServerCreate),
        )
    )
    return schemas


def _now_playing_schemas() -> list[SettingsSchema]:
    defaults = NowPlayingSettings.of(NowPlayingConfig())
    return [
        NowPlayingSchema.of(
            "gradient", "Gradient", NowPlayingGradientUpdate, defaults.gradient, None
        ),
        NowPlayingSchema.of(
            "track_text",
            "Track text",
            NowPlayingTrackTextUpdate,
            defaults.track_text,
            TRACK_TEXT_EFFECT_TYPE,
        ),
        NowPlayingSchema.of(
            "album_art",
            "Album art",
            NowPlayingAlbumArtUpdate,
            defaults.album_art,
            ALBUM_ART_EFFECT_TYPE,
        ),
    ]


@cache  # so that each type is told once, not at every request
def _tell_left_out(plugin: type[BaseRegistry], type_id: str, reason: str) -> None:
    _LOGGER.warning(
        "No settings form for the %s type %s: %s",
        plugin.__name__.lower(),
        type_id,
        reason,
    )


def _effects(*, only_as_part: bool) -> dict[str, type[Effect]]:
    return {
        type_id: effect
        for type_id, effect in registered(Effect).items()
        if effect.ONLY_AS_PART == only_as_part
    }


def _plugin_schemas(
    plugin: type[RegistryObject],
    types: Mapping[str, type[RegistryObject]],
    schema_of: Callable[[str, type[RegistryObject]], SettingsSchema],
) -> list[SettingsSchema]:
    """The schemas of these types of plugin, without those whose own schema can't be made or
    has a keyword that SchemaNode lacks: one such type must not cost a client every
    form."""
    schemas: list[SettingsSchema] = []
    for type_id, registered_type in types.items():
        try:
            schemas.append(schema_of(type_id, registered_type))
        except ValidationError as err:
            reasons = [
                f"{'.'.join(map(str, error['loc']))}: {error['msg']}"
                for error in err.errors()
            ]
            _tell_left_out(plugin, type_id, "; ".join(reasons))
        except PydanticUserError as err:
            _tell_left_out(plugin, type_id, " ".join(err.message.split()))
    return schemas


def schemas_of(kind: SchemaKind, effects: EffectRegistry) -> list[SettingsSchema]:
    """The schemas of one kind, sorted by type (config: in v1's order). The
    saved effects come after the built-in ones, in stored order."""
    match kind:
        case "effect":
            return [
                *_plugin_schemas(Effect, _effects(only_as_part=False), EffectSchema.of),
                *(
                    EffectSchema.of_saved(type_id, effect)
                    for type_id, effect in effects.saved_types().items()
                ),
            ]
        case "effect_part":
            parts = _effects(only_as_part=True)
            return _plugin_schemas(Effect, parts, EffectPartSchema.of)
        case "device":
            return _plugin_schemas(Device, registered(Device), DeviceSchema.of)
        case "integration":
            integrations = registered(Integration)
            return _plugin_schemas(Integration, integrations, IntegrationSchema.of)
        case "hub":
            return [HubSchema.of(type_id) for type_id in _HUB_SETTINGS]
        case "audio_server":
            return _audio_server_schemas()
        case "now_playing":
            return _now_playing_schemas()
        case "config":
            return [ConfigSchema.of(s, m) for s, m in CONFIG_SECTIONS.items()]


def all_schemas(effects: EffectRegistry) -> list[SettingsSchema]:
    return [
        *schemas_of("effect", effects),
        *schemas_of("device", effects),
        *schemas_of("integration", effects),
        *schemas_of("effect_part", effects),
        *schemas_of("hub", effects),
        *schemas_of("audio_server", effects),
        *schemas_of("now_playing", effects),
        *schemas_of("config", effects),
    ]


def get_schema_or_raise(
    kind: SchemaKind, type_id: str, effects: EffectRegistry
) -> SettingsSchema:
    if kind == "effect" and (saved := effects.saved_type(type_id)) is not None:
        return EffectSchema.of_saved(type_id, saved)
    for schema in schemas_of(kind, effects):
        if schema.type == type_id:
            return schema
    raise NotFound("Schema", f"{kind}/{type_id}")
