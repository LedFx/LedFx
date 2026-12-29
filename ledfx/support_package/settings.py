"""LedFx's settings for a support package.

A setting is shown if its type says that it can't be private: a switch, a number, one
of several choices, a color. A name or an address gets its word. All other texts are
left out, so a setting that is added later is left out too until its type says more.
"""

import re
import types
from collections.abc import Collection, Iterable, Iterator, Mapping
from typing import Annotated, Literal, NewType, Union, get_args, get_origin

from pydantic import BaseModel
from pydantic.fields import FieldInfo
from pydantic.json_schema import SkipJsonSchema

from ledfx.color import (
    LEDFX_COLOR_IDS,
    LEDFX_COLORS,
    LEDFX_GRADIENT_IDS,
    LEDFX_GRADIENTS,
)
from ledfx.configuration.fields import OneOf, secret_fields
from ledfx.configuration.models import (
    DeviceEntry,
    EffectPart,
    HubLogin,
    IntegrationEntry,
    LedFxConfig,
    Preset,
    SceneVirtual,
)
from ledfx.devices import Device
from ledfx.effects import Effect
from ledfx.integrations import Integration
from ledfx.support_package.cleaning import Cleaner
from ledfx.support_package.private_values import ADDRESSES, LEFT_OUT

SECRET = "[a password or key]"
# LedFx's own settings that say too much of a person, or nothing about a fault.
_NOT_SHOWN = frozenset({"instance_id", "song_moments", "ignored_found"})
_OF_UNKNOWN_TYPE = "[settings of a type that LedFx doesn't know]"

_BUILTIN = (
    frozenset(LEDFX_COLORS)
    | frozenset(LEDFX_COLOR_IDS.values())
    | frozenset(LEDFX_GRADIENTS)
    | frozenset(LEDFX_GRADIENT_IDS.values())
)
_COLOR = r"(?:#[0-9A-Fa-f]{3,8}|rgba?\([\d., %]{1,40}\))"
_PLAIN_COLOR = re.compile(_COLOR)
_GRADIENT = re.compile(
    rf"(?:linear|radial)-gradient\((?:\d{{1,3}}deg\s*,\s*)?"
    rf"{_COLOR}(?:\s+[\d.]+%)?(?:\s*,\s*{_COLOR}(?:\s+[\d.]+%)?)*\)"
)
_SERIAL_PORT = re.compile(r"COM\d{1,3}|/dev/tty(?:USB|ACM|AMA|S)\d{1,3}|/dev/serial\d")

# The settings that hold the type of an effect or a device, or a word that LedFx chose.
# Any other text is the user's own, also if LedFx has such a word.
_HOLDS_A_TYPE = frozenset(
    {"action", "effects", "last_effect", "tempo_method", "type", "user_presets"}
)
_HOLDS_A_COLOR_OR_PORT = re.compile(r"color|gradient|_band$|^value$|^com_port$")

_REGISTRIES = (Device, Effect, Integration)


def types_of_plugins() -> frozenset[str]:
    return frozenset(
        type_id for registry in _REGISTRIES for type_id in registry.registry()
    )


def secret_settings() -> frozenset[str]:
    """The names of all settings that are marked as a password or a key."""
    names = set(secret_fields(HubLogin))
    for registry in _REGISTRIES:
        for plugin in registry.registry().values():
            names |= secret_fields(plugin.config_model())
    return frozenset(names)


def names_of_plugins() -> frozenset[str]:
    """What LedFx calls its devices, effects and integrations, such as "Rain"."""
    return frozenset(
        str(getattr(plugin, "NAME", type_id))
        for registry in _REGISTRIES
        for type_id, plugin in registry.registry().items()
    )


def names_and_choices() -> frozenset[str]:
    """The names of LedFx's settings, and what one can choose there."""
    found: set[str] = set(types_of_plugins())
    models: list[type[BaseModel]] = [LedFxConfig]
    for registry in _REGISTRIES:
        models += [plugin.config_model() for plugin in registry.registry().values()]
    seen: set[type[BaseModel]] = set()
    while models:
        model = models.pop()
        if model in seen:
            continue
        seen.add(model)
        for name, field in model.model_fields.items():
            found.add(name)
            found |= choices_of(field)
            models += models_in(field.annotation)
    return frozenset(found)


def _inside(annotation: object) -> tuple[object, ...]:
    if isinstance(annotation, NewType):
        return (annotation.__supertype__,)
    return get_args(annotation)


def models_in(annotation: object) -> Iterator[type[BaseModel]]:
    """The models in a type, such as Scene in dict[str, Scene]."""
    if isinstance(annotation, type) and get_origin(annotation) is None:
        if issubclass(annotation, BaseModel):
            yield annotation
        return
    if get_origin(annotation) is not Literal:
        for part in _inside(annotation):
            yield from models_in(part)


def _choices_in(annotation: object) -> Iterator[object]:
    if get_origin(annotation) is Literal:
        yield from get_args(annotation)
    elif get_origin(annotation) is Annotated:
        kind, *metadata = get_args(annotation)
        yield from _choices_in(kind)
        yield from _choices_among(metadata)
    else:
        for part in _inside(annotation):
            yield from _choices_in(part)


def _choices_among(metadata: Iterable[object]) -> Iterator[object]:
    for item in metadata:
        if isinstance(item, OneOf):
            yield from item.values()


def choices_of(field: FieldInfo) -> frozenset[str]:
    """What the type of a setting allows, and its default."""
    choices = [*_choices_in(field.annotation), *_choices_among(field.metadata)]
    return frozenset(
        choice for choice in (*choices, field.default) if isinstance(choice, str)
    )


def _part_of(annotation: object, containers: Collection[object]) -> object:
    """X of list[X], or of dict[str, X]. None if the type has no such thing."""
    if get_origin(annotation) in containers:
        inside = [part for part in get_args(annotation) if part is not Ellipsis]
        return inside[-1] if inside else None
    if get_origin(annotation) in (Union, types.UnionType, Annotated) or isinstance(
        annotation, NewType
    ):
        for part in _inside(annotation):
            found = _part_of(part, containers)
            if found is not None:
                return found
    return None


def is_public_text(text: str) -> bool:
    """Whether text is a color, or something that LedFx offers to everybody."""
    return (
        text in _BUILTIN
        or _PLAIN_COLOR.fullmatch(text) is not None
        or _GRADIENT.fullmatch(text) is not None
        or _SERIAL_PORT.fullmatch(text) is not None
    )


class SettingsShown:
    """Says of each setting what everybody may see."""

    def __init__(self, cleaner: Cleaner) -> None:
        self._cleaner = cleaner

    def config(self, raw: Mapping[str, object]) -> dict[str, object]:
        """The whole config, of the version that this LedFx has."""
        shown = self._model(raw, LedFxConfig)
        for setting in _NOT_SHOWN & shown.keys():
            shown[setting] = self._count(raw[setting])
        return shown

    def _model(
        self,
        raw: Mapping[str, object],
        model: type[BaseModel],
        type_id: object = None,
    ) -> dict[str, object]:
        """What raw has of the settings in model. type_id: the effect type of what is
        in it, where only what is around it says so."""
        shown: dict[str, object] = {}
        secrets = secret_fields(model)
        unknown = 0
        for name, value in raw.items():
            field = model.model_fields.get(name)
            if field is None:
                unknown += 1
            elif name in secrets:
                shown[self._cleaner.own_text(name)] = SECRET if value else value
            elif name == "config" and issubclass(
                model,
                (EffectPart, SceneVirtual, Preset, DeviceEntry, IntegrationEntry),
            ):
                kind = raw.get("type") if type_id is None else type_id
                shown[self._cleaner.own_text(name)] = self._plugin(model, kind, value)
            elif name == "user_presets" and isinstance(value, dict):
                shown[self._cleaner.own_text(name)] = {
                    self._text(kind, name): self._presets(kind, presets)
                    for kind, presets in value.items()
                }
            else:
                shown[self._cleaner.own_text(name)] = self._field(name, value, field)
        if unknown:
            shown[LEFT_OUT] = unknown
        return shown

    def _presets(self, type_id: str, presets: object) -> object:
        if not isinstance(presets, dict):
            return LEFT_OUT
        return {
            self._text(preset_id, "id"): self._model(preset, Preset, type_id)
            if isinstance(preset, dict)
            else LEFT_OUT
            for preset_id, preset in presets.items()
        }

    def _plugin(
        self, entry: type[BaseModel], type_id: object, settings: object
    ) -> object:
        """The settings of a device, an integration or an effect."""
        if settings is None or settings == {}:
            return settings
        registry = (
            Device
            if issubclass(entry, DeviceEntry)
            else Integration
            if issubclass(entry, IntegrationEntry)
            else Effect
        ).registry()
        plugin = registry.get(type_id) if isinstance(type_id, str) else None
        if plugin is None or not isinstance(settings, dict):
            # Nothing says which of its settings is a password.
            return _OF_UNKNOWN_TYPE
        return self._model(settings, plugin.config_model())

    def _field(self, name: str, value: object, field: FieldInfo) -> object:
        if any(type(item) is SkipJsonSchema for item in field.metadata):
            # What LedFx learned from a device, such as where in the room its parts are.
            return self._count(value)
        return self._value(name, value, field.annotation, choices_of(field))

    def _value(
        self, name: str, value: object, kind: object, choices: Collection[str]
    ) -> object:
        if value is None or isinstance(value, bool | int | float):
            return value
        if isinstance(value, str):
            if value in choices and name not in ADDRESSES:
                return self._cleaner.own_text(value)
            return self._text(value, name)
        if isinstance(value, dict):
            of_values = _part_of(kind, (dict, Mapping))
            if of_values not in (None, object):
                return {
                    self._text(str(key), name): self._value(
                        name, one, of_values, choices
                    )
                    for key, one in value.items()
                }
            model = next(models_in(kind), None)
            return self._count(value) if model is None else self._model(value, model)
        if isinstance(value, (list, tuple)):
            of_items = _part_of(kind, (list, tuple))
            # A segment of a light is a list of its device, two ends and a switch.
            if of_items is object and name != "segments":
                return self._count(value)
            return [self._value(name, one, of_items, choices) for one in value]
        return LEFT_OUT

    def _text(self, text: str, setting: str) -> str:
        if not text:
            return text
        # First what a setting is made for: a light called "rain" or "red" would show by
        # its word standing there.
        if setting in _HOLDS_A_TYPE and self._cleaner.is_own_word(text):
            return self._cleaner.own_text(text)
        if _HOLDS_A_COLOR_OR_PORT.search(setting) and is_public_text(text):
            return self._cleaner.own_text(text)
        word = self._cleaner.name(text)
        if word != LEFT_OUT:
            return word
        if setting in ADDRESSES:
            # Alone: an address with a login or a path is one that nobody can read here.
            return self._cleaner.value(text)
        return LEFT_OUT

    @staticmethod
    def _count(value: object) -> object:
        """How much there is of something that isn't shown."""
        if isinstance(value, (dict, list, tuple)):
            return f"{LEFT_OUT} {len(value)}" if value else value
        return LEFT_OUT if isinstance(value, str) and value else value
