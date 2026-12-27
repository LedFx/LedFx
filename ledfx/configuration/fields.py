"""Shared pydantic field types for LedFx configuration models.

Annotated rule: put Field()/annotated_types constraints BEFORE any
BeforeValidator, or pydantic emits raw ge/le instead of minimum/maximum.
"""

import ipaddress
import logging
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Annotated, NewType
from weakref import WeakKeyDictionary

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    Field,
    GetJsonSchemaHandler,
    ValidationInfo,
)
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import PydanticCustomError, PydanticUseDefault, core_schema

from ledfx import utils as _utils
from ledfx.color import (
    LEDFX_GRADIENT_IDS,
    GradientWithoutColors,
    coerce_color,
    not_a_gradient,
    validate_gradient,
)
from ledfx.errors import UnknownId, told_in
from ledfx.fsutil import escape_half_an_emoji
from ledfx.ids import IdKind, is_id
from ledfx.messages import BadValue, Message, Sentence, Told
from ledfx.utilities.security_utils import url_for_log

_LOGGER = logging.getLogger(__name__)

X_ENUM_SOURCE = "x-ledfx-enum-source"
X_ENUM_TYPES = "x-ledfx-enum-types"
X_PICTURE = "x-ledfx-picture"  # the value names a picture
X_REQUIRED = "x-ledfx-required"  # legacy: key listed as required although defaulted
X_OMIT_DEFAULT = "x-ledfx-omit-default"  # legacy: optional key without a default
X_LEGACY = "x-ledfx-legacy"  # legacy: overrides for the legacy property
X_READONLY = "readOnly"  # JSON Schema 2020-12: shown in the UI, not editable
X_WRITEONLY = "writeOnly"  # JSON Schema 2020-12: a secret; v2 takes it, never shows it
X_RESTART = "x-ledfx-restart"  # changing this core field requires a restart
X_LEGACY_SOURCE = "x-ledfx-legacy-source"  # legacy: list this EnumSource's options
X_REQUIRED_WHEN = "x-ledfx-required-when"  # the settings that make this one required
# a setting that names a virtual: the icon of one that is made for it
X_MADE_FOR_IT_ICON = "x-ledfx-made-for-it-icon"
X_LEADS = "x-ledfx-leads"  # a switch: the others only matter while it is on
X_PERCENT_OF = "x-ledfx-percent-of"  # shown as a percentage: the value that is 100%
X_LABELS = "x-ledfx-labels"  # what people call the values of a choice
X_CHOICE_HELP = "x-ledfx-choice-help"  # a line of help for the values that need one
X_V2 = "x-ledfx-v2"  # keywords that v2's schemas have beside or in place of v1's
BACKEND_ONLY_KEYS = (
    X_REQUIRED,
    X_OMIT_DEFAULT,
    X_LEGACY,
    X_RESTART,
    X_LEGACY_SOURCE,
    X_V2,
)


@dataclass(frozen=True)
class JsonExtra:
    """Annotated metadata: merge keys into the field's JSON Schema."""

    extra: dict[str, object] = field(hash=False)

    def __get_pydantic_json_schema__(
        self, schema: core_schema.CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        json_schema = handler(schema)
        json_schema.update(self.extra)
        return json_schema


REQUIRED_WHEN_ERROR = "required_when"


@dataclass(frozen=True)
class RequiredWhen:
    """Annotated metadata: the field needs a value while setting is value, as in
    ``ip_address: Annotated[str | None, RequiredWhen("transmission", "unicast",
    "Enter the address")]``. None and "" are no value, and message is the refusal.
    v1_text: what v1 and the log say, where v1 has said it in another way. The JSON
    Schema says it to forms: v2's with if and then, v1's with x-ledfx-required-when.

    The model declares setting before the field, and validates defaults
    (LedFxModel does), or a field that is left out goes unnoticed."""

    setting: str
    value: bool | int | str
    message: Told
    v1_text: str | None = None

    def _check(self, own_value: object, info: ValidationInfo) -> object:
        # info.data lacks a setting that is refused itself.
        if own_value in (None, "") and info.data.get(self.setting) == self.value:
            error = BadValue(self.message, v1_text=self.v1_text)
            raise PydanticCustomError(
                REQUIRED_WHEN_ERROR,
                "{told}",
                # v2 reads the sentence with its key from error, as it does for a
                # ValueError. v1 shows told.
                {"told": str(error), "error": error},
            )
        return own_value

    def __get_pydantic_core_schema__(
        self, source: object, handler: Callable[[object], core_schema.CoreSchema]
    ) -> core_schema.CoreSchema:
        return core_schema.with_info_after_validator_function(
            self._check, handler(source)
        )

    def __get_pydantic_json_schema__(
        self, schema: core_schema.CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        return {**handler(schema), X_REQUIRED_WHEN: {self.setting: self.value}}


@dataclass(frozen=True, kw_only=True)
class InForms:
    """Annotated metadata: how a client that makes a form shows the setting, as in
    ``diag: Annotated[bool, InForms(advanced=True)]``. Only v2's schemas say it;
    v1's stay as they are.

    title and help: its name and text, in place of the field's title and
    description. labels: what people call the values of a choice, by value.
    choice_help: a line about a value that needs one, by value. It stands under the
    label: under 80 characters, and without the label's words.
    advanced: show it on request only. hidden: don't show it.
    leads: the other settings only matter while this one is on.
    percent_of: for a share of a whole, or a strength from nothing to full. People see
    and type it as a percentage of this value. The setting itself stays as it is.
    made_for_it_icon: for one that names a virtual. A client can offer to make one
    without LEDs for it, on a dummy device of its own. With this icon, and called
    "<light>-<setting>", LedFx knows it as a helper (Virtual.blender_helper)."""

    title: str | None = None
    help: str | None = None
    labels: Mapping[str, str] | None = field(default=None, hash=False)
    choice_help: Mapping[str, str] | None = field(default=None, hash=False)
    advanced: bool = False
    hidden: bool = False
    leads: bool = False
    percent_of: float | None = None
    made_for_it_icon: str | None = None

    def __get_pydantic_json_schema__(
        self, schema: core_schema.CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        said: JsonSchemaValue = {}
        if self.title is not None:
            said["title"] = self.title
        if self.help is not None:
            said["description"] = self.help
        if self.labels is not None:
            said[X_LABELS] = dict(self.labels)
        if self.choice_help is not None:
            said[X_CHOICE_HELP] = dict(self.choice_help)
        if self.leads:
            said[X_LEADS] = True
        if self.percent_of is not None:
            said[X_PERCENT_OF] = self.percent_of
        if self.made_for_it_icon is not None:
            said[X_MADE_FOR_IT_ICON] = self.made_for_it_icon
        json_schema = handler(schema)
        if not said:
            return json_schema
        # What the type itself says of v2 stays, as a host's minLength.
        return {**json_schema, X_V2: {**json_schema.get(X_V2, {}), **said}}


ADVANCED = InForms(advanced=True)
HIDDEN = InForms(hidden=True)


def in_forms(model: type[BaseModel]) -> dict[str, InForms]:
    """The fields of model that say how forms show them, by name."""
    return {
        name: item
        for name, field in model.model_fields.items()
        for item in field.metadata
        if isinstance(item, InForms)
    }


@dataclass(frozen=True)
class OutputSetting:
    """Annotated metadata: a device config field its output is opened
    from, as in ``port: Annotated[int, OutputSetting()]``. A change to one
    reopens the device's output (Device.update_config)."""


def output_setting_fields(model: type[BaseModel]) -> set[str]:
    """The names of model's fields marked OutputSetting."""
    return {
        name
        for name, field in model.model_fields.items()
        if any(isinstance(item, OutputSetting) for item in field.metadata)
    }


@dataclass(frozen=True)
class Secret:
    """Annotated metadata: a setting that lets its holder in somewhere (a
    password, a token), as in ``password: Annotated[str, Secret()]``. The v2
    API never shows it, and its JSON Schema says writeOnly."""

    def __get_pydantic_json_schema__(
        self, schema: core_schema.CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        return {**handler(schema), X_WRITEONLY: True}


def secret_fields(model: type[BaseModel]) -> set[str]:
    """The names of model's fields marked Secret."""
    return {
        name
        for name, field in model.model_fields.items()
        if any(isinstance(item, Secret) for item in field.metadata)
    }


def fields_from_source(model: type[BaseModel], source_name: str) -> set[str]:
    """The names of model's fields that hold one id from the source called
    source_name (FromSource)."""
    return {
        name
        for name, field in model.model_fields.items()
        if any(
            isinstance(item, FromSource) and item.name == source_name
            for item in field.metadata
        )
    }


@dataclass(frozen=True)
class OneOf:
    """Annotated metadata: value must be one of options (re-read on every use)."""

    options: Iterable[object] | Callable[[], Iterable[object]] = field(hash=False)

    def values(self) -> list[object]:
        source = self.options() if callable(self.options) else self.options
        return list(source)

    def __get_pydantic_core_schema__(
        self, source: object, handler: Callable[[object], core_schema.CoreSchema]
    ) -> core_schema.CoreSchema:
        def check(value: object) -> object:
            allowed = self.values()
            if value not in allowed:
                raise PydanticCustomError(
                    "one_of", "value must be one of {allowed}", {"allowed": allowed}
                )
            return value

        return core_schema.no_info_after_validator_function(check, handler(source))

    def __get_pydantic_json_schema__(
        self, schema: core_schema.CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        # What pydantic emits for Literal[*options]: enum, or const for one option.
        return handler(core_schema.literal_schema(self.values()))


@dataclass(frozen=True)
class Coercion:
    """coerce()'s validator. A class, not a closure, so the v2 variants
    (ledfx.api.v2.models.plugins) can tell a type coercion from a check."""

    target: Callable[[object], object]

    def __call__(self, value: object) -> object:
        try:
            return self.target(value)
        except (TypeError, ValueError, OverflowError) as err:
            raise BadValue(told_in(err)) from err


def coerce(target: Callable[[object], object]) -> BeforeValidator:
    """vol.Coerce(target): call target; TypeError/ValueError become invalid.

    OverflowError too (int(inf), float(10**400)), so it is a validation error.
    """
    return BeforeValidator(Coercion(target))


@dataclass(frozen=True)
class EnumSource:
    """Runtime-dependent choices, read by validation and the legacy /api/schema."""

    options: Callable[[], Sequence[object] | dict[object, str]]
    names: Callable[[], list[str]] | None = None  # legacy /api/schema only
    validate: Callable[[object], object] | None = None
    # The type of the item with an id that validate has let through.
    type_of: Callable[[str], str] | None = None


_ENUM_SOURCES: dict[str, EnumSource] = {}


def register_enum_source(name: str, source: EnumSource) -> None:
    _ENUM_SOURCES[name] = source


def get_enum_source(name: str) -> EnumSource | None:
    return _ENUM_SOURCES.get(name)


@dataclass(frozen=True)
class LiveIds:
    """The validate hook of a source whose values reference items by id
    (virtuals, scenes, playlists, devices): a value is "" (no reference)
    or the id of an item that exists now. ids lists those ids. A class,
    not a closure, so the hook says what it checks."""

    kind: str
    ids: Callable[[], Collection[str]]

    def __call__(self, value: object) -> object:
        if value == "" or value in self.ids():
            return value
        raise UnknownId(self.kind, value)


RUNTIME_CONTEXT = {"runtime": True}


@dataclass(frozen=True)
class FromSource:
    """Annotated metadata: the value is one of the live instances named name.

    JSON Schema: the base type plus x-ledfx-enum-source; the frontend reads the
    options from that instance's own endpoint, so the schema never depends on
    the running system. Validation runs only the source's validate hook, and only
    for runtime use: loading config.json must not query hardware or reject a
    stored value that is absent now (an unplugged port, a removed sound card);
    API writes pass context=RUNTIME_CONTEXT (see validate_dict(..., runtime=True));
    an update adds "fields" (the keys it changes) so stored values stay unchecked.
    The hook sees the value after type validation ("4" arrives as 4).
    legacy=True: the legacy /api/schema lists the source's options, as it did.
    former_unset: what the field held for "none" before its default became "".
    A client may have kept it, so a write may still send it.
    types: only items of these types fit.
    """

    name: str
    legacy: bool = False
    former_unset: str | None = None
    types: tuple[str, ...] = ()

    def __get_pydantic_core_schema__(
        self, source: object, handler: Callable[[object], core_schema.CoreSchema]
    ) -> core_schema.CoreSchema:
        return core_schema.with_info_after_validator_function(
            self.check, handler(source)
        )

    def check(self, value: object, info: ValidationInfo) -> object:
        source = _ENUM_SOURCES.get(self.name)
        if source is None or source.validate is None:
            return value
        context = info.context or {}
        if not context.get("runtime"):
            return value
        # An update checks only the keys it changes, not stored ones. "fields"
        # holds top-level keys only: a sourced field nested inside another model
        # would need a path-aware rule.
        if info.field_name not in context.get("fields", (info.field_name,)):
            return value
        if self.former_unset is not None and value == self.former_unset:
            return value
        value = source.validate(value)
        if self.types and value != "" and source.type_of is not None:
            type_id = source.type_of(str(value))
            if type_id not in self.types:
                raise BadValue(
                    Message(
                        "type_does_not_fit",
                        "Only these types fit here: {types}. This one is of the type "
                        "{type}.",
                        types=", ".join(self.types),
                        type=type_id,
                    )
                )
        return value

    def __get_pydantic_json_schema__(
        self, schema: core_schema.CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        json_schema = {**handler(schema), X_ENUM_SOURCE: self.name}
        if self.legacy:
            json_schema[X_LEGACY_SOURCE] = self.name
        if self.types:
            json_schema[X_ENUM_TYPES] = list(self.types)
        return json_schema


# Validation context for a client that knows no palette ids (API v1).
PLAIN_COLORS_ONLY = {"plain_colors_only": True}


@dataclass(frozen=True)
class PaletteSetting:
    """The validator of a setting that holds a color or a gradient: a plain
    value, or the id of a palette entry (ledfx.palette).

    As with FromSource, only an API write must name an entry that exists. A
    stored id whose entry is gone loads, and the setting's default is drawn.

    A gradient with no colors counts as not set, wherever it comes from: the
    setting has its default then."""

    id_kind: IdKind
    source_name: str
    checked_value: Callable[[object], str]

    def __call__(self, value: object, info: ValidationInfo) -> object:
        context = info.context or {}
        if self.is_reference(value) and not context.get("plain_colors_only"):
            return FromSource(self.source_name).check(value, info)
        try:
            return self.checked_value(value)
        except GradientWithoutColors as err:
            # Stored settings are read again and again.
            _LOGGER.debug(
                "The setting %s has its default gradient: the one given has no colors",
                info.field_name,
            )
            raise PydanticUseDefault from err
        except (TypeError, ValueError, OverflowError) as err:
            raise BadValue(told_in(err)) from err

    def is_reference(self, value: object) -> bool:
        return isinstance(value, str) and is_id(self.id_kind, value)


def gradient_setting(value: object) -> str:
    """A gradient as a setting stores it: as it is, or the id of the built-in
    one that value names."""
    if not isinstance(value, str):
        raise not_a_gradient(value)
    return LEDFX_GRADIENT_IDS.get(value) or validate_gradient(value)


# Weak: a saved effect gets a new model with each change.
_PALETTE_SETTINGS: WeakKeyDictionary[type[BaseModel], dict[str, PaletteSetting]] = (
    WeakKeyDictionary()
)


def palette_settings(model: type[BaseModel]) -> dict[str, PaletteSetting]:
    """The fields of model that hold a color or a gradient, by name."""
    settings = _PALETTE_SETTINGS.get(model)
    if settings is None:
        settings = _PALETTE_SETTINGS[model] = {
            name: item.func
            for name, field in model.model_fields.items()
            for item in field.metadata
            if isinstance(item, BeforeValidator | AfterValidator)
            and isinstance(item.func, PaletteSetting)
        }
    return settings


def fps_validator(value: object) -> int:
    """Clamp an integer fps up to the nearest rate the clock can deliver."""
    if not isinstance(value, int):
        # A BeforeValidator: pydantic turns only ValueError into a ValidationError.
        raise BadValue(Message("frame_rate_not_a_number", "fps must be an integer"))
    return next(
        (f for f in _utils.AVAILABLE_FPS if f >= value),
        list(_utils.AVAILABLE_FPS.keys())[-1],
    )


IP_ADDRESS_NOT_VALID = Sentence(
    "ip_address_not_valid", "'{address}' is not a valid IP address"
)


def validate_ipv4(value: str) -> str:
    try:
        return str(ipaddress.IPv4Address(value))
    except ipaddress.AddressValueError as err:
        raise BadValue(
            IP_ADDRESS_NOT_VALID(address=url_for_log(value)),
            v1_text=f"Invalid IPv4 address: {escape_half_an_emoji(value)}",
        ) from err


register_enum_source("fps", EnumSource(options=lambda: list(_utils.AVAILABLE_FPS)))

CoercedInt = Annotated[int, coerce(int)]
CoercedFloat = Annotated[float, coerce(float)]
# A saved color or gradient: never a reference to another one.
ColorValue = Annotated[str, coerce(coerce_color)]
GradientValue = Annotated[str, coerce(validate_gradient)]
# A setting that takes one, or the id of a saved or built-in one.
Color = Annotated[
    str,
    BeforeValidator(PaletteSetting(IdKind.COLOR, "colors", coerce_color)),
    JsonExtra({"format": "color"}),
]
Gradient = Annotated[
    str,
    BeforeValidator(PaletteSetting(IdKind.GRADIENT, "gradients", gradient_setting)),
    JsonExtra({"format": "gradient"}),
]
IPv4 = Annotated[str, AfterValidator(validate_ipv4), JsonExtra({"format": "ipv4"})]
# As ledfx.images finds it: in the user's assets, "builtin://…" or a URL
PictureSrc = Annotated[str, Field(json_schema_extra={X_PICTURE: True})]


def picture_settings(model: type[BaseModel]) -> list[str]:
    """The names of the fields of model that hold a PictureSrc."""
    return [
        name
        for name, field in model.model_fields.items()
        if isinstance(field.json_schema_extra, dict)
        and field.json_schema_extra.get(X_PICTURE)
    ]


# A platform constant, not an instance: any int is accepted and clamped up, so
# the rates are examples (slider marks), not an enum.
Fps = Annotated[
    int,
    BeforeValidator(fps_validator),
    Field(examples=list(_utils.AVAILABLE_FPS)),
    JsonExtra({X_LEGACY_SOURCE: "fps"}),
]
AudioDeviceIndex = Annotated[int | None, FromSource("audio_devices", legacy=True)]

# Typed ids: a NewType per kind, so a type checker keeps a scene id out of a
# virtual id's place. At runtime each is a plain str: stored configs and v1
# see no change. No constraints here; the v2 API adds them at its boundary
# (ledfx.api.v2.models.ids).
VirtualId = NewType("VirtualId", str)
SceneId = NewType("SceneId", str)
PlaylistId = NewType("PlaylistId", str)
DeviceId = NewType("DeviceId", str)
VirtualIdSetting = Annotated[VirtualId, FromSource("virtuals")]
SceneIdSetting = Annotated[SceneId, FromSource("scenes")]
PlaylistIdSetting = Annotated[PlaylistId, FromSource("playlists")]
DeviceIdSetting = Annotated[DeviceId, FromSource("devices")]
# No scenes, playlists or devices until a core starts: LedFxCore registers
# its managers' enum_source() in place of these (the "virtuals" one is in
# ledfx.virtuals).
register_enum_source("scenes", EnumSource(options=list))
register_enum_source("playlists", EnumSource(options=list))
register_enum_source("devices", EnumSource(options=list))
# No palette until a core starts, which registers its own.
register_enum_source("colors", EnumSource(options=list))
register_enum_source("gradients", EnumSource(options=list))
JobId = NewType("JobId", str)  # a uuid4 string
